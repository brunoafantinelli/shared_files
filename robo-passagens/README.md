# Robô de passagens

Todo dia de manhã, este robô pesquisa passagens no Google Flights e manda um e-mail com as opções mais baratas e o link para comprar.
Ele foi feito para uma viagem Brasil → Japão no 2º semestre de 2027: chegada em Tóquio e volta, se compensar, por outra cidade da Ásia.
Mas qualquer rota funciona: basta trocar as cidades e as datas no `config.yaml`.

Roda no seu computador, de graça. Não precisa de servidor nem de cartão de crédito.

> **Usando o Claude Code?** Abra esta pasta no Claude Code e diga: *"Leia o INSTRUCOES_CLAUDE.md e monte o robô para mim"*.
> Ele faz a instalação, os testes e o agendamento, e só pede o que depende de você (e-mail, conta na Brevo, rota).

---

## O que chega no e-mail

- **Assunto** com o melhor preço do dia, a variação em relação aos dias anteriores e uma etiqueta: excelente, bom, normal ou caro.
- **As 6 opções mais baratas** do dia, com datas, companhia, conexão e links do Google Flights e do Kayak.
- **O melhor preço de cada jeito de comprar**, com a comparação com os 3 dias anteriores:
  - ida e volta;
  - multidestino (vai por uma cidade e volta por outra, no mesmo bilhete);
  - separado (dois bilhetes só de ida).
- **Volta por outra cidade:** o total de cada cidade de saída, já somando o voo low-cost até ela. Isso dá uma parada (stopover) de 2 dias.
- **Ida e volta por semana:** o preço de cada semana da janela de datas.
- **Lembrete de stopover:** quando a opção barata faz conexão em Istambul (Turkish), Doha (Qatar) ou Lisboa (TAP), o e-mail lembra que essas companhias têm programa de parada, com o link das regras.

Exemplo de leitura real (Brasil → Tóquio, novembro de 2026, por pessoa):

| Opção | Preço |
| --- | --- |
| Ida e volta São Paulo⇄Tóquio, setembro de 2027 (LATAM + JAL via Paris) | R$ 7.062 |
| Multidestino São Paulo→Tóquio, Taipei→São Paulo + low-cost Tóquio→Taipei | R$ 8.236 + R$ 841 |
| Dois bilhetes só de ida (volta por Hong Kong) + low-cost | a partir de R$ 11.004 |
| Low-cost Tóquio→Seul / Taipei / Hong Kong / Bangkok | R$ 651 / 841 / 1.101 / 1.252 |

Nessa rota, a ida e volta simples ganhou com folga. Comprar a volta separada só valeria numa promoção muito forte. O robô faz essa conta todo dia, porque isso muda.

---

## Como funciona

1. **Ida e volta em todas as semanas da janela de datas.** Ele busca:
   - uma origem principal, todo dia;
   - mais 2 origens em rodízio (cada uma volta a cada poucos dias).

   O dia da semana da ida gira entre terça, quarta e quinta. Só entram datas que já estão à venda, porque as companhias vendem até uns 330 dias à frente.
2. **Nas 2 datas mais baratas do dia, a volta por outra cidade.** Para cada cidade de saída, ele busca:
   - o multidestino;
   - os dois bilhetes só de ida;
   - o voo low-cost do destino até a cidade, 2 dias antes da volta.
3. **Histórico e e-mail.** Grava tudo em `dados/historico.csv`, compara com os dias anteriores e com o menor preço já visto, salva o e-mail em `saida/AAAA-MM-DD.html` e envia pela Brevo.

Peças usadas:
- [`fast-flights`](https://pypi.org/project/fast-flights/): lê o Google Flights direto, cerca de 2 s por busca. Usada na ida e volta e no só ida.
- [Playwright](https://playwright.dev/python/): abre o Google Flights num Chrome sem janela. Usado no multidestino e quando a `fast-flights` falha.
- [Brevo](https://www.brevo.com/): envia o e-mail pela API. O plano grátis manda 300 e-mails por dia.
- Agendador de Tarefas do Windows, ou `cron` no Mac e no Linux.

A busca completa leva de 10 a 20 minutos, com uma pausa de 1 a 2,5 s entre as buscas.

---

## Passo a passo (manual)

### 1. Pré-requisitos
- Python 3.10 ou mais novo ([python.org](https://www.python.org/downloads/)). No Windows, marque *"Add Python to PATH"* na instalação.
- Google Chrome instalado. Sem ele, veja o passo 2.

### 2. Instalar
No terminal, dentro desta pasta:

```powershell
# Windows (PowerShell)
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```
```bash
# Mac / Linux
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```
Sem o Chrome, instale o navegador do Playwright: `.venv\Scripts\python -m playwright install chromium`.

### 3. Criar a conta de e-mail (Brevo, grátis)
1. Crie a conta em [brevo.com](https://www.brevo.com/).
2. Em **Senders, Domains & Dedicated IPs → Senders**, cadastre e confirme o e-mail que vai aparecer como remetente.
3. Em **SMTP & API → API Keys**, gere uma chave.
4. Copie `.env.exemplo` para `.env` e preencha `BREVO_API_KEY` e `EMAIL_REMETENTE`.
5. Se a Brevo bloquear o envio por "IP não autorizado", desligue esse bloqueio em **Security → Authorized IPs**. A sua internet de casa muda de IP.

### 4. Configurar a viagem
Copie `config.exemplo.yaml` para `config.yaml` e ajuste:
- `janela`: datas de ida e duração da viagem;
- `origem_principal`, `origens_rodizio` e `destino`: [códigos IATA](https://www.iata.org/en/publications/directories/code-search/). Prefira código de cidade, como SAO, RIO ou TYO, para pegar todos os aeroportos;
- `saidas`: cidades por onde voltar, ou `{}` para usar só ida e volta;
- `metas`: as faixas de preço da sua rota. Pesquise promoções recentes em blogs de passagens para calibrar;
- `email.para`: quem recebe.

### 5. Testar
```powershell
.venv\Scripts\python passagens.py --teste       # busca curta (~4 min), não manda e-mail
```
Abra o arquivo `saida/AAAA-MM-DD_teste.html` no navegador para ver como o e-mail fica. Depois rode uma vez de verdade:
```powershell
.venv\Scripts\python passagens.py --forcar      # busca completa + e-mail
```

### 6. Agendar todo dia
- **Windows:** rode `powershell -ExecutionPolicy Bypass -File agendar_windows.ps1`. Isso cria a tarefa "Robo de passagens" às 7h. Com o computador desligado nesse horário, ela roda quando você ligar.
- **Mac / Linux:** rode `crontab -e` e acrescente a linha abaixo, trocando o caminho:
  ```
  0 7 * * * cd /caminho/robo-passagens && .venv/bin/python passagens.py >> saida/cron.log 2>&1
  ```

O robô manda no máximo 1 e-mail por dia. Se rodar de novo no mesmo dia, ele não faz nada (use `--forcar` para repetir).

---

## Limites e lições (leia antes de confiar)

- **Multidestino é a parte frágil.**
  - No primeiro dia funcionou: 5 a 30 s por busca.
  - Depois de um dia de testes com centenas de buscas, o Google passou a responder *"Algo deu errado"* para o multidestino nesse computador, com ou sem janela.
  - O bloqueio durou 4 dias seguidos. No 5º dia, o multidestino voltou a responder em parte das buscas.
  - Ida e volta e só ida continuaram funcionando normalmente.
  - Por isso o robô desiste do multidestino depois de 2 falhas seguidas, e o e-mail avisa.
  - O "separado" (dois só de ida) continua dando uma ideia do preço de voltar por outra cidade.
  - Para não estragar o seu multidestino, **não rode o robô dezenas de vezes no mesmo dia**.
- **No modo "ida e volta", o Google ignora a cidade de volta.** Para cotar volta por outra cidade, só o multidestino de verdade.
- **Código de cidade no multidestino é lento demais.** SAO, OSA e SEL travam a página. O robô troca pelo aeroporto principal (GRU, KIX, ICN) só nessa busca.
- **Stopover em conexão** (Doha, Istambul, Lisboa) não dá para cotar pelo Google: o multidestino com parada no hub saiu entre R$ 26 mil e R$ 47 mil. Esse tipo de parada só sai com preço normal no site da companhia. Por isso o robô só avisa quando ela aparece.
- **É o preço do Google Flights.** Confirme no site antes de pagar. Os low-cost aparecem sem mala despachada.
- **Uso pessoal.** O robô lê páginas públicas do Google com pausas e poucas dezenas de buscas por dia, mas isso não é uma API oficial. A página pode mudar e quebrar o robô. Nesse caso o e-mail do dia avisa "robô sem preços", e o arquivo `saida/log.txt` mostra o erro.
- **O computador precisa estar ligado.** Com o notebook fechado ou desligado às 7h, o e-mail chega quando você ligar.

## Comandos

| Comando | O que faz |
| --- | --- |
| `python passagens.py --teste` | busca curta, não grava histórico, não manda e-mail |
| `python passagens.py --sem-email` | busca completa, e-mail só salvo em `saida/` |
| `python passagens.py` | busca completa + e-mail (1 por dia) |
| `python passagens.py --forcar` | manda de novo hoje |

## Arquivos

| Arquivo | Para quê |
| --- | --- |
| `passagens.py` | o robô |
| `config.exemplo.yaml` | modelo de configuração (copiar para `config.yaml`) |
| `.env.exemplo` | modelo das chaves (copiar para `.env`) |
| `agendar_windows.ps1` | cria a tarefa diária no Windows |
| `INSTRUCOES_CLAUDE.md` | roteiro para o Claude Code montar tudo |
| `dados/`, `saida/` | histórico, e-mails salvos e log (criados ao rodar, fora do git) |
