"""Robô de passagens: busca preços no Google Flights todo dia e manda um e-mail com as melhores opções.

O que ele faz (preço por pessoa, econômica, na moeda do config):
  1. Ida e volta origem⇄destino em todas as semanas da janela de datas (1 origem principal todo dia
     + 2 origens em rodízio).
  2. Nas datas mais baratas do dia: "volta por outra cidade" (open-jaw), de dois jeitos:
     - multidestino (1 bilhete: origem→destino, outra cidade→origem);
     - separado (2 bilhetes só de ida);
     somando um voo low-cost destino→outra cidade 2 dias antes da volta (stopover de 2 dias).
  3. Grava tudo em dados/historico.csv, compara com os dias anteriores e manda o e-mail (Brevo).

Uso:
  python passagens.py --teste      # busca curta, não grava histórico, não manda e-mail
  python passagens.py --sem-email  # busca completa, sem e-mail (o e-mail fica salvo em saida/)
  python passagens.py              # busca completa + e-mail (no máximo 1 por dia)
  python passagens.py --forcar     # manda de novo mesmo se já mandou hoje
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import html
import json
import os
import random
import re
import sys
import time
import traceback
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import yaml
from fast_flights import FlightQuery, Passengers, create_query, get_flights

AQUI = Path(__file__).resolve().parent
DADOS = AQUI / "dados"
SAIDA = AQUI / "saida"
HIST = DADOS / "historico.csv"
ULTIMO = DADOS / "ultimo_envio.txt"
LOG = SAIDA / "log.txt"

# Nomes de cidades para o e-mail (dá para acrescentar outros em "nomes:" no config.yaml).
NOMES = {
    "SAO": "São Paulo", "RIO": "Rio", "POA": "Porto Alegre", "BSB": "Brasília", "CNF": "Belo Horizonte",
    "CWB": "Curitiba", "REC": "Recife", "FOR": "Fortaleza", "SSA": "Salvador", "FLN": "Florianópolis",
    "TYO": "Tóquio", "OSA": "Osaka", "HKG": "Hong Kong", "SEL": "Seul", "TPE": "Taipei", "BKK": "Bangkok",
    "SIN": "Singapura", "LIS": "Lisboa", "MAD": "Madri", "PAR": "Paris", "ROM": "Roma", "LON": "Londres",
}

# No multidestino o Google demora demais com código de cidade (vários aeroportos): usa o aeroporto principal.
AEROPORTO_MD = {"SAO": "GRU", "RIO": "GIG", "BHZ": "CNF", "OSA": "KIX", "SEL": "ICN", "TYO": "HND",
                "PAR": "CDG", "LON": "LHR", "ROM": "FCO", "MIL": "MXP"}

# Programas de stopover que o e-mail lembra quando a opção barata conecta nesses aeroportos.
STOPOVER = {
    "IST": ("Turkish", "hotel grátis em Istambul para conexão de 20 h ou mais (programa Stopover in Istanbul)",
            "https://www.turkishairlines.com/en-int/flights/stopover/"),
    "DOH": ("Qatar", "pacote de hotel em Doha a partir de US$ 14/noite, até 4 noites, comprado junto com a passagem",
            "https://www.qatarairways.com/en/offers/qatar-stopover.html"),
    "LIS": ("TAP", "parada de alguns dias em Lisboa ou no Porto sem custo extra de passagem (programa Portugal Stopover; "
                   "conferir o limite de noites, que varia entre fontes)",
            "https://www.flytap.com/en-ee/stopover"),
}

CAMPOS = ["data", "tipo", "origem", "saida", "ida", "volta", "longo", "lowcost", "total", "cias", "conexoes", "url"]
MAX_FALHAS_MD = 2   # depois de 2 multidestinos seguidos sem resposta, para de tentar no dia


# ---------------------------------------------------------------- utilidades

def log(msg: str) -> None:
    linha = f"{dt.datetime.now():%Y-%m-%d %H:%M:%S} {msg}"
    try:
        print(linha, flush=True)
    except Exception:
        pass
    SAIDA.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def carregar_env() -> None:
    env = AQUI / ".env"
    if not env.exists():
        return
    for linha in env.read_text(encoding="utf-8").splitlines():
        linha = linha.strip()
        if linha and not linha.startswith("#") and "=" in linha:
            k, v = linha.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


MOEDA = {"sigla": "BRL", "simbolo": "R$"}


def dinheiro(v: int | float | None) -> str:
    if v is None:
        return "-"
    return f"{MOEDA['simbolo']} " + f"{int(round(v)):,}".replace(",", ".")


def dm(d: dt.date) -> str:
    return d.strftime("%d/%m")


def nome(c: str) -> str:
    return NOMES.get(c, c)


def ap(c: str) -> str:
    return AEROPORTO_MD.get(c, c)


def pausa() -> None:
    time.sleep(random.uniform(1.0, 2.5))   # educação com o Google: nada de rajada


# ---------------------------------------------------------------- buscas

@dataclass
class Resultado:
    preco: int
    cias: str
    conexoes: str          # aeroportos de conexão do trecho de ida, ex. "DOH" ou "CDG"
    rota: str = ""


def _query(legs, trip, passageiros):
    return create_query(
        flights=[FlightQuery(date=d.isoformat(), from_airport=a, to_airport=b) for a, b, d in legs],
        trip=trip, currency=MOEDA["sigla"], language="pt-BR", passengers=Passengers(adults=passageiros),
    )


def url_google(legs, trip, passageiros=1) -> str:
    return _query(legs, trip, passageiros).url()


def url_kayak(legs, trip) -> str:
    if trip == "round-trip":
        (a, b, d1), (_, _, d2) = legs
        return f"https://www.kayak.com.br/flights/{a}-{b}/{d1}/{d2}?sort=price_a"
    partes = "/".join(f"{a}-{b}/{d}" for a, b, d in legs)
    return f"https://www.kayak.com.br/flights/{partes}?sort=price_a"


class Navegador:
    """Chrome sem janela (Playwright), aberto só quando precisa."""

    def __init__(self):
        self._pw = self._browser = self._page = None

    def pagina(self):
        if self._page is None:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            try:
                self._browser = self._pw.chromium.launch(channel="chrome", headless=True)
            except Exception:
                try:
                    self._browser = self._pw.chromium.launch(channel="msedge", headless=True)
                except Exception:
                    self._browser = self._pw.chromium.launch(headless=True)   # precisa de "playwright install chromium"
            self._page = self._browser.new_page(locale="pt-BR")
        return self._page

    def fechar(self):
        try:
            if self._browser:
                self._browser.close()
            if self._pw:
                self._pw.stop()
        except Exception:
            pass


NAV = Navegador()


def _parse_item(txt: str) -> Resultado | None:
    """Lê um item da lista de voos do Google Flights (texto em português)."""
    m = re.search(r"(?:R\$|US\$|€)\s*([\d.]+)", txt)
    if not m:
        return None
    preco = int(m.group(1).replace(".", ""))
    linhas = [l.strip() for l in txt.split("\n") if l.strip()]
    cias, conex, rota = "", "", ""
    for i, l in enumerate(linhas):
        if re.fullmatch(r"\d+ ?h( \d+ min)?", l) and i > 0 and not cias:
            cias = linhas[i - 1]
        if re.fullmatch(r"[A-Z]{3}\W[A-Z]{3}", l) and not rota:
            rota = re.sub(r"\W", "-", l)
        if re.fullmatch(r"\d+ paradas?", l) and i + 1 < len(linhas):
            conex = ",".join(re.findall(r"\b[A-Z]{3}\b", linhas[i + 1]))
    return Resultado(preco, cias, conex, rota)


def busca_navegador(legs, trip, passageiros) -> Resultado | None:
    url = url_google(legs, trip, passageiros)
    textos, motivo, t0 = None, "tempo esgotado", time.time()
    seletor = "els=>els.map(e=>e.innerText).filter(t=>/R\\$|US\\$|€/.test(t))"
    try:
        pg = NAV.pagina()
        pg.goto(url, wait_until="domcontentloaded", timeout=45000)
        while time.time() - t0 < 75:
            time.sleep(1.5)
            achou = pg.eval_on_selector_all("li", seletor)
            if achou:
                time.sleep(2.0)       # deixa terminar de carregar a lista
                textos = pg.eval_on_selector_all("li", seletor) or achou
                break
            corpo = pg.evaluate("document.body ? document.body.innerText : ''")
            if "Algo deu errado" in corpo or "Nenhum resultado encontrado" in corpo:
                motivo = "Google respondeu 'Algo deu errado'/'Nenhum resultado'"
                break
    except Exception as e:
        motivo = type(e).__name__
    if not textos:
        log(f"  navegador sem resultado em {time.time() - t0:.0f}s ({motivo}): {legs}")
        return None
    res = [r for r in (_parse_item(t) for t in textos) if r]
    return min(res, key=lambda r: r.preco) if res else None


def busca_rapida(legs, trip, passageiros) -> Resultado | None:
    r = get_flights(_query(legs, trip, passageiros))
    if not r:
        return None
    f = min(r, key=lambda x: x.price)
    conex = ",".join(s.to_airport.code for s in f.flights[:-1])
    rota = " > ".join(f"{s.from_airport.code}-{s.to_airport.code}" for s in f.flights)
    return Resultado(int(f.price), ", ".join(dict.fromkeys(f.airlines)), conex, rota)


def busca(legs, trip, passageiros=1) -> Resultado | None:
    """Ida e volta / só ida: tenta o leitor rápido; multidestino ou erro: navegador."""
    pausa()
    if trip != "multi-city":
        try:
            r = busca_rapida(legs, trip, passageiros)
            if r:
                return r
        except Exception as e:
            log(f"  leitor rápido falhou ({type(e).__name__}), tentando navegador: {legs}")
    return busca_navegador(legs, trip, passageiros)


# ---------------------------------------------------------------- montagem das opções

@dataclass
class Opcao:
    tipo: str              # "Ida e volta" | "Multidestino" | "Separado"
    origem: str
    saida: str
    ida: dt.date
    volta: dt.date
    longo: int
    lowcost: int | None
    cias: str
    conexoes: str
    url: str
    links: dict = field(default_factory=dict)

    @property
    def total(self) -> int:
        return self.longo + (self.lowcost or 0)

    def linha_csv(self, hoje: dt.date) -> dict:
        return {"data": hoje.isoformat(), "tipo": self.tipo, "origem": self.origem, "saida": self.saida,
                "ida": self.ida.isoformat(), "volta": self.volta.isoformat(), "longo": self.longo,
                "lowcost": self.lowcost if self.lowcost is not None else "", "total": self.total,
                "cias": self.cias, "conexoes": self.conexoes, "url": self.url}


def datas_de_ida(cfg, hoje: dt.date) -> list[dt.date]:
    j = cfg["janela"]
    ini = max(j["inicio"], hoje + dt.timedelta(days=1))
    limite = min(j["fim"], hoje + dt.timedelta(days=j["dias_venda"] - (j["dias_viagem"] - 1)))
    alvo = (1, 2, 3)[hoje.toordinal() % 3]        # gira entre terça, quarta e quinta a cada dia
    d = ini + dt.timedelta(days=(alvo - ini.weekday()) % 7)
    datas = []
    while d <= limite:
        datas.append(d)
        d += dt.timedelta(days=7)
    return datas


def origens_do_dia(cfg, hoje: dt.date) -> list[str]:
    rod = cfg.get("origens_rodizio") or []
    if not rod:
        return [cfg["origem_principal"]]
    i = hoje.toordinal() % len(rod)
    extras = [rod[i]] if len(rod) == 1 else [rod[i], rod[(i + 1) % len(rod)]]
    return [cfg["origem_principal"], *extras]


def varrer(cfg, hoje: dt.date, teste: bool = False) -> tuple[list[Opcao], dict]:
    pax = cfg.get("passageiros", 1)
    dias = cfg["janela"]["dias_viagem"] - 1
    dest = cfg["destino"]
    datas = datas_de_ida(cfg, hoje)
    origens = origens_do_dia(cfg, hoje)
    saidas = cfg.get("saidas") or {}
    usar_md = cfg.get("multidestino", True)
    if teste:
        datas, origens, saidas = datas[::5][:3], origens[:1], dict(list(saidas.items())[:2])
    if not datas:
        log("Nenhuma data de ida à venda dentro da janela (as companhias vendem ~330 dias à frente).")
    log(f"Datas de ida ({len(datas)}): {', '.join(dm(d) for d in datas)} | origens: {', '.join(origens)}")

    opcoes: list[Opcao] = []
    falhas = 0
    falhas_md_seguidas = 0

    # 1) ida e volta em todas as semanas
    for o in origens:
        for d in datas:
            v = d + dt.timedelta(days=dias)
            legs = [(o, dest, d), (dest, o, v)]
            r = busca(legs, "round-trip", pax)
            if not r:
                falhas += 1
                continue
            opcoes.append(Opcao("Ida e volta", o, dest, d, v, r.preco, None, r.cias, r.conexoes,
                                url_google(legs, "round-trip", pax),
                                {"Kayak": url_kayak(legs, "round-trip")}))
            log(f"  IV {o} {dm(d)}-{dm(v)}: {dinheiro(r.preco)} {r.cias} via {r.conexoes}")

    # 2) nas datas mais baratas: volta por outra cidade (multidestino e bilhetes separados)
    melhor_por_data: dict[dt.date, Opcao] = {}
    for op in opcoes:
        if op.ida not in melhor_por_data or op.total < melhor_por_data[op.ida].total:
            melhor_por_data[op.ida] = op
    top = sorted(melhor_por_data.values(), key=lambda x: x.total)[: cfg.get("top_datas", 2)] if saidas else []
    lowcosts: dict[tuple, Resultado | None] = {}

    for base in top:
        o, d, v = base.origem, base.ida, base.volta
        ida_so = busca([(o, dest, d)], "one-way", pax)
        if ida_so:
            log(f"  só ida {o}→{dest} {dm(d)}: {dinheiro(ida_so.preco)} {ida_so.cias}")
        for x, info in saidas.items():
            lc = None
            dlc = v - dt.timedelta(days=2)
            if info.get("lowcost"):
                chave = (x, dlc)
                if chave not in lowcosts:
                    lowcosts[chave] = busca([(dest, x, dlc)], "one-way", pax)
                    r = lowcosts[chave]
                    log(f"  low-cost {dest}→{x} {dm(dlc)}: {dinheiro(r.preco) if r else 'sem preço'}"
                        f" {r.cias if r else ''}")
                lc = lowcosts[chave]
                if lc is None:
                    continue
            preco_lc = lc.preco if lc else None
            links_lc = {f"Low-cost {dest}→{x}": url_google([(dest, x, dlc)], "one-way", pax)} if lc else {}

            if usar_md and falhas_md_seguidas < MAX_FALHAS_MD:
                legs_mc = [(ap(o), dest, d), (ap(x), ap(o), v)]
                mc = busca(legs_mc, "multi-city", pax)
                if mc:
                    falhas_md_seguidas = 0
                    opcoes.append(Opcao("Multidestino", o, x, d, v, mc.preco, preco_lc, mc.cias, mc.conexoes,
                                        url_google(legs_mc, "multi-city", pax),
                                        {"Kayak": url_kayak(legs_mc, "multi-city"), **links_lc}))
                    log(f"  MD {o}→{dest} / {x}→{o} {dm(d)}-{dm(v)}: {dinheiro(mc.preco)} + low-cost {dinheiro(preco_lc)}")
                else:
                    falhas += 1
                    falhas_md_seguidas += 1
                    if falhas_md_seguidas == MAX_FALHAS_MD:
                        log("  multidestino falhou 2 vezes seguidas: pulando o resto hoje")

            volta_so = busca([(x, o, v)], "one-way", pax)
            if ida_so and volta_so:
                opcoes.append(Opcao(
                    "Separado", o, x, d, v, ida_so.preco + volta_so.preco, preco_lc,
                    f"ida {ida_so.cias} / volta {volta_so.cias}", ida_so.conexoes,
                    url_google([(o, dest, d)], "one-way", pax),
                    {"Só ida (Google)": url_google([(o, dest, d)], "one-way", pax),
                     f"Só volta {x}→{o} (Google)": url_google([(x, o, v)], "one-way", pax), **links_lc}))
                log(f"  SEP {o}→{dest} + {x}→{o}: {dinheiro(ida_so.preco)} + {dinheiro(volta_so.preco)} + {dinheiro(preco_lc)}")

    info = {"datas": datas, "origens": origens, "falhas": falhas, "top": top,
            "md_pulado": usar_md and falhas_md_seguidas >= MAX_FALHAS_MD}
    return opcoes, info


# ---------------------------------------------------------------- histórico

def ler_historico() -> list[dict]:
    if not HIST.exists():
        return []
    with open(HIST, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def gravar_historico(opcoes: list[Opcao], hoje: dt.date) -> None:
    DADOS.mkdir(parents=True, exist_ok=True)
    novo = not HIST.exists()
    with open(HIST, "a", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=CAMPOS)
        if novo:
            w.writeheader()
        for op in opcoes:
            w.writerow(op.linha_csv(hoje))


def resumo_historico(hist: list[dict], hoje: dt.date) -> dict:
    """Melhor total dos 3 últimos dias de coleta (o ciclo do dia da semana) e recorde."""
    por_dia: dict[str, int] = {}
    por_dia_tipo: dict[tuple, int] = {}
    for h in hist:
        if h["data"] >= hoje.isoformat():
            continue
        t = int(h["total"])
        por_dia[h["data"]] = min(t, por_dia.get(h["data"], 10**9))
        k = (h["data"], h["tipo"])
        por_dia_tipo[k] = min(t, por_dia_tipo.get(k, 10**9))
    ultimos = sorted(por_dia)[-3:]
    recorde = min(hist, key=lambda h: int(h["total"])) if hist else None
    ref_tipo: dict[str, int] = {}
    for (d, t), v in por_dia_tipo.items():
        if d in ultimos:
            ref_tipo[t] = min(v, ref_tipo.get(t, 10**9))
    return {"desde": ultimos[0] if ultimos else None,
            "ref_total": min(por_dia[d] for d in ultimos) if ultimos else None,
            "ref_tipo": ref_tipo, "recorde": recorde, "dias": len(por_dia)}


# ---------------------------------------------------------------- e-mail

def classe(total: int, metas: dict) -> tuple[str, str]:
    if total <= metas["excelente"]:
        return "EXCELENTE: comprar rápido", "#0a7d32"
    if total <= metas["bom"]:
        return "BOM", "#2e7d32"
    if total <= metas["normal"]:
        return "NORMAL", "#a66b00"
    return "CARO: esperar", "#b3261e"


def descreve(op: Opcao, cfg: dict) -> str:
    o, s, dest = nome(op.origem), nome(op.saida), nome(cfg["destino"])
    if op.tipo == "Ida e volta":
        return f"{o} ⇄ {dest}"
    info = (cfg.get("saidas") or {}).get(op.saida, {})
    extra = f" (low-cost {dest}→{s}, 2 dias lá)" if info.get("lowcost") else ""
    sufixo = " — 1 bilhete" if op.tipo == "Multidestino" else " — 2 bilhetes só ida"
    return f"{o} → {dest} … {s} → {o}{extra}{sufixo}"


def montar_email(opcoes: list[Opcao], info: dict, hist: dict, cfg: dict, hoje: dt.date) -> tuple[str, str]:
    metas = cfg["metas"]
    ordenadas = sorted(opcoes, key=lambda x: x.total)
    melhor = ordenadas[0]
    rot, cor = classe(melhor.total, metas)
    viagem = cfg.get("nome_viagem", "Viagem")

    delta_txt, delta_assunto = "", ""
    if hist["ref_total"]:
        dlt = melhor.total - hist["ref_total"]
        if dlt:
            seta = "▼" if dlt < 0 else "▲"
            delta_txt = (f"{seta} {dinheiro(abs(dlt))} em relação ao melhor preço das buscas desde "
                         f"{hist['desde'][8:10]}/{hist['desde'][5:7]}")
            delta_assunto = f" {seta}{dinheiro(abs(dlt))}"
        else:
            delta_txt = "igual ao melhor preço das últimas buscas"
    rec = hist["recorde"]
    if rec and int(rec["total"]) < melhor.total:
        rec_txt = (f"Menor preço já visto pelo robô: {dinheiro(int(rec['total']))} em {rec['data'][8:10]}/{rec['data'][5:7]} "
                   f"({rec['tipo']}, {rec['origem']}, ida {rec['ida'][8:10]}/{rec['ida'][5:7]}).")
    else:
        rec_txt = "É o menor preço que o robô já viu." if hist["dias"] else "Primeira busca do robô: base para comparar."

    assunto = (f"{viagem}: {dinheiro(melhor.total)}{delta_assunto} · {melhor.tipo.lower()} "
               f"{melhor.origem}→{cfg['destino']} {dm(melhor.ida)} a {dm(melhor.volta)} · {rot.split(':')[0]}")

    def links(op: Opcao) -> str:
        ls = [f'<a href="{html.escape(op.url)}">Google Flights</a>']
        ls += [f'<a href="{html.escape(u)}">{html.escape(n)}</a>' for n, u in op.links.items()]
        return " · ".join(ls)

    vistos, top6 = set(), []
    for op in ordenadas:
        k = (op.tipo, op.origem, op.saida, op.ida)
        if k not in vistos:
            vistos.add(k)
            top6.append(op)
        if len(top6) == 6:
            break

    td = 'style="padding:6px 8px;border-bottom:1px solid #e5e5e5;vertical-align:top"'
    th = 'style="padding:6px 8px;border-bottom:2px solid #333;text-align:left;font-size:12px;color:#555"'
    linhas = []
    for i, op in enumerate(top6, 1):
        lc = (f"<br><span style='color:#777;font-size:12px'>{dinheiro(op.longo)} + low-cost "
              f"{dinheiro(op.lowcost)} (sem mala)</span>") if op.lowcost else ""
        linhas.append(
            f"<tr><td {td}>{i}</td><td {td}><b>{html.escape(descreve(op, cfg))}</b><br>"
            f"<span style='font-size:12px;color:#555'>{html.escape(op.cias)}"
            f"{' · conexão ' + op.conexoes if op.conexoes else ''}</span></td>"
            f"<td {td}>{dm(op.ida)} a {dm(op.volta)}</td>"
            f"<td {td}><b>{dinheiro(op.total)}</b>{lc}</td><td {td} style='font-size:12px'>{links(op)}</td></tr>")

    estr = []
    for tipo in ("Ida e volta", "Multidestino", "Separado"):
        cand = [o for o in opcoes if o.tipo == tipo]
        if not cand:
            continue
        b = min(cand, key=lambda x: x.total)
        ant = hist["ref_tipo"].get(tipo)
        var = ""
        if ant:
            d_ = b.total - ant
            var = "=" if not d_ else (f"▼ {dinheiro(-d_)}" if d_ < 0 else f"▲ {dinheiro(d_)}")
        estr.append(f"<tr><td {td}>{tipo}</td><td {td}>{html.escape(descreve(b, cfg))}<br>"
                    f"<span style='font-size:12px;color:#555'>{dm(b.ida)} a {dm(b.volta)}</span></td>"
                    f"<td {td}><b>{dinheiro(b.total)}</b></td><td {td}>{var}</td></tr>")

    por_saida = []
    for x in (cfg.get("saidas") or {}):
        cand = [o for o in opcoes if o.saida == x]
        if cand:
            b = min(cand, key=lambda o: o.total)
            por_saida.append((b.total, f"<tr><td {td}>{nome(x)}</td><td {td}>{b.tipo}</td>"
                                        f"<td {td}>{dm(b.ida)}</td><td {td}><b>{dinheiro(b.total)}</b></td></tr>"))
    por_saida = [h for _, h in sorted(por_saida)]

    semanas: dict[dt.date, list[Opcao]] = {}
    for o in opcoes:
        if o.tipo == "Ida e volta":
            semanas.setdefault(o.ida, []).append(o)
    sem_linhas = []
    for d in sorted(semanas):
        b = min(semanas[d], key=lambda x: x.total)
        princ = next((x.total for x in semanas[d] if x.origem == cfg["origem_principal"]), None)
        sem_linhas.append(f"<tr><td {td}>{dm(d)} a {dm(d + dt.timedelta(days=cfg['janela']['dias_viagem'] - 1))}</td>"
                          f"<td {td}>{dinheiro(princ)}</td><td {td} style='color:{classe(b.total, metas)[1]}'>"
                          f"<b>{dinheiro(b.total)}</b> ({b.origem})</td></tr>")

    notas_stop, hubs = [], set()
    for op in ordenadas[:20]:
        for hub in (op.conexoes or "").split(","):
            if hub in STOPOVER and hub not in hubs:
                hubs.add(hub)
                cia, regra, url = STOPOVER[hub]
                notas_stop.append(f"<li><b>{hub}</b> aparece nas opções baratas ({cia}): {regra}. "
                                  f"<a href='{url}'>Regras</a>. A parada só sai com preço normal no site da {cia}.</li>")

    aviso_md = ("<p style='font-size:12px;color:#b3261e'>Multidestino pulado hoje: o Google não respondeu "
                "(ver Limites no README).</p>") if info.get("md_pulado") else ""
    extra = cfg.get("link_extra")
    corpo = f"""<div style="font-family:Segoe UI,Arial,sans-serif;max-width:760px;color:#222">
<p style="font-size:13px;color:#666;margin:0">Robô de passagens · {hoje:%d/%m/%Y} · por pessoa, econômica, Google Flights</p>
<h2 style="margin:8px 0 4px">{dinheiro(melhor.total)} <span style="font-size:15px;color:{cor}">{rot}</span></h2>
<p style="margin:0 0 4px"><b>{html.escape(descreve(melhor, cfg))}</b>, {dm(melhor.ida)} a {dm(melhor.volta)}/{melhor.volta.year} ·
{html.escape(melhor.cias)}{' · conexão ' + melhor.conexoes if melhor.conexoes else ''}</p>
<p style="margin:0 0 4px">{delta_txt}{'. ' if delta_txt else ''}{rec_txt}</p>
<p style="margin:0 0 16px"><b>Onde comprar:</b> {links(melhor)}. No Google Flights, escolha o voo e veja
"Opções de reserva"; prefira o site da própria companhia (remarcação mais fácil).</p>

<h3 style="margin:16px 0 6px">As 6 mais baratas de hoje</h3>
<table style="border-collapse:collapse;font-size:14px;width:100%">
<tr><th {th}>#</th><th {th}>Roteiro</th><th {th}>Datas</th><th {th}>Total</th><th {th}>Links</th></tr>
{''.join(linhas)}</table>

<h3 style="margin:20px 0 6px">Melhor de cada jeito de comprar</h3>
<table style="border-collapse:collapse;font-size:14px;width:100%">
<tr><th {th}>Estrutura</th><th {th}>Roteiro</th><th {th}>Total</th><th {th}>vs. 3 dias antes</th></tr>
{''.join(estr)}</table>
{aviso_md}
<h3 style="margin:20px 0 6px">Volta por outra cidade (stopover de 2 dias)</h3>
<table style="border-collapse:collapse;font-size:14px">
<tr><th {th}>Cidade</th><th {th}>Melhor jeito</th><th {th}>Ida</th><th {th}>Total</th></tr>
{''.join(por_saida) or f'<tr><td {td}>sem resultado hoje</td></tr>'}</table>
<p style="font-size:12px;color:#666">O total soma o voo low-cost até a cidade (sem mala despachada). Cidades marcadas
sem low-cost: trecho por terra, à parte. Só nas {len(info['top'])} datas mais baratas do dia.</p>
{'<h3 style="margin:20px 0 6px">Stopover na conexão</h3><ul>' + ''.join(notas_stop) + '</ul>' if notas_stop else ''}
<h3 style="margin:20px 0 6px">Ida e volta por semana</h3>
<table style="border-collapse:collapse;font-size:14px">
<tr><th {th}>Ida a volta</th><th {th}>{cfg['origem_principal']}</th><th {th}>Melhor origem hoje</th></tr>
{''.join(sem_linhas)}</table>
<p style="font-size:12px;color:#666">Origens de hoje: {', '.join(info['origens'])}. O dia da semana da ida gira entre
terça, quarta e quinta. Metas: excelente até {dinheiro(metas['excelente'])}, bom até {dinheiro(metas['bom'])},
normal até {dinheiro(metas['normal'])}. {f"Buscas sem resultado: {info['falhas']}." if info['falhas'] else ''}</p>
<p style="font-size:12px;color:#666">{f'<a href="{html.escape(extra)}">Mais informações</a>. ' if extra else ''}Preços
mudam várias vezes por dia; confirme antes de pagar.</p>
</div>"""
    return assunto, corpo


def enviar_email(assunto: str, corpo_html: str, cfg: dict) -> None:
    chave = os.environ.get("BREVO_API_KEY")
    remetente = os.environ.get("EMAIL_REMETENTE")
    if not chave or not remetente:
        raise RuntimeError("Falta BREVO_API_KEY ou EMAIL_REMETENTE no arquivo .env")
    dados = {
        "sender": {"email": remetente, "name": cfg["email"].get("nome_remetente", "Robô de passagens")},
        "to": [{"email": e} for e in cfg["email"]["para"]],
        "subject": assunto,
        "htmlContent": corpo_html,
    }
    req = urllib.request.Request(
        "https://api.brevo.com/v3/smtp/email", data=json.dumps(dados).encode("utf-8"), method="POST",
        headers={"api-key": chave, "content-type": "application/json", "accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        log(f"E-mail enviado (HTTP {r.status}): {assunto}")


# ---------------------------------------------------------------- principal

def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    ap_ = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap_.add_argument("--teste", action="store_true", help="busca curta, não grava histórico nem manda e-mail")
    ap_.add_argument("--sem-email", action="store_true", help="não manda e-mail")
    ap_.add_argument("--forcar", action="store_true", help="manda mesmo se já mandou hoje")
    a = ap_.parse_args()

    carregar_env()
    arq_cfg = AQUI / "config.yaml"
    if not arq_cfg.exists():
        print("Falta o config.yaml: copie config.exemplo.yaml para config.yaml e preencha.")
        return 2
    cfg = yaml.safe_load(arq_cfg.read_text(encoding="utf-8"))
    NOMES.update(cfg.get("nomes") or {})
    AEROPORTO_MD.update(cfg.get("aeroporto_multidestino") or {})
    MOEDA.update(cfg.get("moeda") or {})
    hoje = dt.date.today()

    if not (a.teste or a.sem_email or a.forcar) and ULTIMO.exists() and ULTIMO.read_text().strip() == hoje.isoformat():
        log("E-mail de hoje já foi enviado; nada a fazer (use --forcar para repetir).")
        return 0

    log(f"=== Início {'(teste)' if a.teste else ''}")
    t0 = time.time()
    try:
        opcoes, info = varrer(cfg, hoje, teste=a.teste)
    except Exception:
        log("ERRO na busca:\n" + traceback.format_exc())
        opcoes, info = [], {}
    finally:
        NAV.fechar()
    log(f"Busca terminou em {(time.time() - t0) / 60:.1f} min, {len(opcoes)} opções.")

    if not opcoes:
        msg = "O robô não conseguiu nenhum preço hoje (o Google pode ter bloqueado ou mudado a página). Ver saida/log.txt."
        log(msg)
        if not (a.teste or a.sem_email):
            enviar_email(f"{cfg.get('nome_viagem', 'Viagem')}: robô sem preços hoje ({hoje:%d/%m})", f"<p>{msg}</p>", cfg)
            DADOS.mkdir(parents=True, exist_ok=True)
            ULTIMO.write_text(hoje.isoformat())
        return 1

    hist_antes = ler_historico()
    if not a.teste:
        gravar_historico(opcoes, hoje)
    assunto, corpo = montar_email(opcoes, info, resumo_historico(hist_antes, hoje), cfg, hoje)
    SAIDA.mkdir(parents=True, exist_ok=True)
    arq = SAIDA / f"{hoje.isoformat()}{'_teste' if a.teste else ''}.html"
    arq.write_text(f"<!doctype html><meta charset='utf-8'><title>{html.escape(assunto)}</title>{corpo}", encoding="utf-8")
    log(f"Assunto: {assunto}")
    log(f"E-mail salvo em {arq}")

    if not (a.teste or a.sem_email):
        enviar_email(assunto, corpo, cfg)
        DADOS.mkdir(parents=True, exist_ok=True)
        ULTIMO.write_text(hoje.isoformat())
    return 0


if __name__ == "__main__":
    sys.exit(main())
