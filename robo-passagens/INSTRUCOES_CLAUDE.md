# Instruções para o Claude: montar o robô de passagens

Você (Claude Code) vai deixar este robô funcionando no computador do usuário: instalado, configurado para a viagem dele, testado e agendado para mandar um e-mail toda manhã.
O código já está pronto e testado (`passagens.py`). O seu trabalho é instalar, configurar, testar e agendar, sem reescrever o robô.
Leia o `README.md` inteiro antes de começar. A seção "Limites e lições" explica escolhas do código que parecem estranhas.

## Regras
- **Converse com o usuário na língua dele** e explique cada passo em linguagem simples. Execute você mesmo o que puder.
- **Chaves:** nunca peça a chave da Brevo no chat. Crie o `.env` a partir do `.env.exemplo` e peça para o usuário colar a chave direto no arquivo. Nunca publique nem faça commit de `.env`, `config.yaml`, `dados/` ou `saida/` (já estão no `.gitignore`).
- **Poucas buscas por dia, no máximo:**
  - 1 rodada `--teste`;
  - 1 ou 2 rodadas completas.

  Rajadas de buscas fazem o Google bloquear o multidestino nesse computador por dias. Na hora de depurar, teste uma busca só, nunca a rodada inteira em loop.
- **Não troque a fonte de dados** por API paga sem o usuário pedir.

## Passo 1. Entender a viagem (pergunte em UMA mensagem)
Pergunte o que faltar:
1. **Destino:** a cidade de chegada.
2. **Datas:** o período em que a viagem pode começar e a duração em dias.
3. **Origem:** a cidade principal de onde sai e outras cidades aceitáveis.
4. **Volta por outra cidade:** se aceita voltar por outra cidade para baratear, quais cidades e se elas ficam a um voo low-cost (`lowcost: true`) ou a uma viagem por terra (`lowcost: false`).
5. **E-mail:** quem recebe o e-mail e a que horas.
6. **Viajantes:** quantos (o padrão é 1, preço por pessoa).

Não pergunte o que dá para deduzir. Os códigos IATA, por exemplo, você descobre sozinho: prefira código de cidade, como SAO, RIO, TYO, PAR ou LON.

## Passo 2. Instalar
1. Confirme que existe Python 3.10 ou mais novo: `python --version` (no Mac/Linux, `python3`).
2. Na pasta do robô, crie o ambiente e instale as dependências:
   - `python -m venv .venv`
   - `.venv\Scripts\python -m pip install -r requirements.txt` (no Mac/Linux, `.venv/bin/python`).
3. O robô usa o Chrome instalado. Se não houver Chrome nem Edge, instale o navegador do Playwright: `.venv\Scripts\python -m playwright install chromium`.

## Passo 3. Configurar
1. Copie `config.exemplo.yaml` para `config.yaml` e preencha com as respostas do passo 1:
   - `nome_viagem`, `janela`, `origem_principal`, `origens_rodizio`, `destino`, `saidas`, `email.para`.
   - **Moeda:** `moeda.sigla` vem em BRL. Se o usuário quiser outra, mude também `moeda.simbolo`. O leitor de preço do multidestino entende R$, US$ e €.
   - **Datas:** `janela.dias_venda` fica em 330, porque as companhias vendem cerca de 330 dias à frente. Datas mais distantes entram sozinhas quando abrirem.
2. **Metas de preço (`metas`):** pesquise na web promoções recentes da rota, como blogs de passagens ou médias do Kayak e do Google, e proponha as faixas ao usuário:
   - excelente: abaixo das melhores promoções;
   - bom: no nível delas;
   - normal: o preço comum;
   - acima de normal: caro.

   Cite as fontes. Se não achar dados, use o preço da primeira rodada como referência e avise que é provisório.
3. Se alguma cidade não estiver no dicionário `NOMES` do código, acrescente em `nomes:` no config, para o e-mail mostrar o nome por extenso.

## Passo 4. E-mail (Brevo)
Guie o usuário pelos passos 3.1 a 3.5 do README:
1. Criar a conta na Brevo.
2. Cadastrar e confirmar o remetente.
3. Gerar a chave da API.
4. Colar a chave no `.env`.
5. Se der erro de IP não autorizado, desligar o bloqueio de IP.

Teste o envio sem buscar nada. Rode um comando Python curto que importa `passagens`, chama `carregar_env()` e chama `enviar_email("Teste do robô", "<p>ok</p>", cfg)`, com o `cfg` lido do `config.yaml`. Espere HTTP 201. Os erros comuns são:
- **401:** chave errada.
- **400:** remetente não confirmado na Brevo.
- **403:** bloqueio de IP ligado.

## Passo 5. Testar a busca
1. Rode `.venv\Scripts\python passagens.py --teste`. Leva uns 4 minutos e não manda e-mail.
2. Leia `saida/log.txt`:
   - as linhas `IV` (ida e volta) precisam ter preço;
   - `leitor rápido falhou ... tentando navegador` é normal, porque o robô cai para o Chrome;
   - `navegador sem resultado ... Algo deu errado` no multidestino é a limitação conhecida (ver README).
3. Abra `saida/AAAA-MM-DD_teste.html` e confira com o usuário se o e-mail faz sentido. Se puder ver imagens, tire um print da página com o Playwright e olhe.
4. Rode a primeira busca completa com e-mail: `passagens.py --forcar`, em segundo plano, porque leva de 10 a 20 minutos. Confirme no log a linha `E-mail enviado (HTTP 201)` e pergunte se o e-mail chegou. Se não chegou, peça para olhar o spam.

## Passo 6. Agendar
- **Windows:** `powershell -ExecutionPolicy Bypass -File agendar_windows.ps1 -Hora 7:00`. Depois confira:
  - em `Get-ScheduledTask -TaskName "Robo de passagens"`, que a tarefa existe;
  - nas Actions da tarefa, que o caminho do `pythonw.exe` existe. Caminho com acento ou espaço funciona.
- **Mac / Linux:** acrescente a linha de `cron` do README com o caminho absoluto. No Mac, o Terminal pode precisar de permissão de Acesso Total ao Disco para o cron ler pastas do usuário.
- Explique ao usuário:
  - o computador precisa estar ligado ou em suspensão no horário; desligado, o robô roda quando ligar;
  - sai no máximo 1 e-mail por dia.

## Passo 7. Fechar
Diga ao usuário, em poucas linhas:
- o que foi feito;
- o melhor preço da primeira rodada;
- onde mudar a configuração (`config.yaml`);
- onde ver o log (`saida/log.txt`);
- como desligar: `Unregister-ScheduledTask -TaskName "Robo de passagens" -Confirm:$false`, ou apagar a linha do cron.

## Se algo quebrar depois
- **E-mail "robô sem preços":** o Google mudou a página ou bloqueou.
  1. Rode uma busca de ida e volta isolada com a `fast-flights` para ver o erro.
  2. Atualize a biblioteca: `pip install -U fast-flights`.
- **Multidestino falhando muito:** é a limitação conhecida, e costuma melhorar sozinha depois de alguns dias com poucas buscas.
  - Deixe `multidestino: true`: o robô desiste depois de 2 falhas.
  - Ou ponha `multidestino: false` para ganhar uns minutos. O "separado" continua cobrindo a volta por outra cidade.
- **Leitura do preço no navegador quebrou** (a lista vem vazia): ajuste `_parse_item` e `busca_navegador`, que leem o texto dos itens `<li>` da lista do Google Flights em português.
  1. Abra a URL do log com o Playwright.
  2. Salve o `innerText` dos `<li>`.
  3. Ajuste as expressões regulares ao formato novo.
