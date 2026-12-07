# Pixel Hub

Painel local que mostra agentes de IA como personagens num mapa animado: quem está trabalhando, em quê, e o rastro de ferramentas de cada um. Python puro, sem dependência, escutando só em `127.0.0.1`, sem alterar o sistema observado.

![fluxo](docs/fluxo.svg)

## O que ele faz

- **Mapa vivo** — personagens com caminhada em oito direções, obstáculos reais e ordenação por profundidade. Quem trabalha vai ao posto, para e assume a pose com o ícone da categoria.
- **Arrastar e enquadrar** — arraste um personagem para mudar o posto (salvo no navegador), use `+`/`−` ou Ctrl + roda para aproximar e arraste o chão para mover a câmera. Duplo clique recentraliza.
- **Atividade** — faixa "Agora" com canal e tempo, ciclos agrupados por execução com trilho despacho → início → fim, busca por texto, filtro por agente, **Rever**, **Achar** e **Traço**.
- **Ficha do personagem** — quatro abas: Estado, Eventos, Traço (com **Copiar** e **Reproduzir**) e Uso (chamadas, tokens, cache, sessões e quebra por modelo).
- **Análise** — linha do tempo por ferramenta com latência p50/p95, sessões abertas, delegações, comparativo entre agentes com CSV, fila de aprovações e diário em Markdown.
- **Operação** — selo de falhas das últimas 24 h, selo "atualizado há Ns", envio de tarefas, tela cheia e atalhos (`F`, `T`, `Esc`).
- **Celular** — barra inferior Mapa · Atividade · Análise, alvos de toque de 44 px, ficha em tela cheia, instalável como PWA.

Detalhes de cada peça em [docs/FEATURES.md](docs/FEATURES.md).

## Requisitos

- Python 3.10+ (somente biblioteca padrão).
- Um runtime que mantenha um banco SQLite de sessões. O adaptador padrão lê o formato do Hermes Agent; outro runtime exige substituir três funções (veja [Adaptadores](#adaptadores)).

## Rodar

```sh
python3 server.py                 # http://127.0.0.1:9121/office
python3 server.py --port 9200     # outra porta
```

Em máquina remota:

```sh
ssh -N -L 9121:127.0.0.1:9121 usuario@host
```

Depois abra `http://127.0.0.1:9121/office` no navegador do aparelho. O servidor recusa `Host` desconhecido e não tem autenticação própria: mantenha em loopback e nunca publique a porta.

## Configurar

**Personagens** — `AGENTS` no topo do `<script>` de `office.html`: `slug`, `name`, `role`, `home`, `zone`, `tint`.

**Perfis observados** — em `office_events.py`: `AGENTS` (slugs), `EDGES` (quem despacha para quem) e `PROFILES` (onde ficam os bancos de sessão).

**Painel** — copie `config.example.json` para `config.json`:

```json
{"title": "Equipe", "window_hours": 6, "webhook": "", "retention_days": 30}
```

**Preço** — copie `pricing.example.json` para `pricing.json` com `{modelo: {"in": 0.15, "out": 0.60}}` em dólar por milhão de tokens. Sem o arquivo o painel mostra tokens e chamadas e diz que não há preço: nunca estima com tabela inventada.

**Webhook** — com `webhook` preenchido em `config.json`, o servidor verifica falhas novas a cada minuto e envia um POST com `{tipo, perfil, ferramenta, texto, quando}`. Sem URL válida, nada é enviado.

**Fila de aprovações por CLI** — o agente consulta e responde sem passar pelo navegador:

```sh
python3 office_events.py aprovacoes listar
python3 office_events.py aprovacoes pedir atlas "Publicar o relatório?"
python3 office_events.py aprovacoes aprovar 7
```

**Arte** — `office-sprites/<slug>-motion.png`, atlas **6 colunas × 4 linhas**, células de 64×64:

| linha | direção | | coluna | quadro |
|---|---|---|---|---|
| 0 | para baixo | | 0–1 | repouso |
| 1 | para a esquerda | | 2–4 | passada |
| 2 | para a direita | | 5 | trabalho |
| 3 | para cima | | | |

Sem atlas, o personagem vira um disco com a inicial na cor do perfil.

## Como funciona

```
banco de sessões ──► live_activity()  ─┐
                   └► trace / usage    ─┼─► snapshot() ─► /office/state ─► canvas + DOM
eventos de despacho ─► SQLite local  ──┘
```

1. `office_events.py` lê em modo somente leitura o último sinal de cada sessão: canal, instante e o rótulo de atividade gravado pelo runtime.
2. O rótulo vira uma categoria fechada (`reading`, `writing`, `terminal`, `browsing`, `delegating`, `working`). Argumentos, caminhos e conteúdo não saem dessa etapa.
3. `server.py` junta isso aos despachos registrados e serve JSON; `office.html` desenha o mapa em canvas, posiciona os personagens em DOM e anima o que mudou.

### Adaptadores

Para outro runtime, reimplemente em `office_events.py`:

- `live_activity(profiles)` → `profile`, `state`, `activity`, `channel`, `since`, `age`, `seq`
- `trace(profile, limit)` → `at`, `kind` (`call`/`result`/`answer`), `tool`, `text`
- `usage(profile, hours)` → `calls`, `tokensIn`, `tokensOut`, `cacheRead`, `models`
- `snapshot()` → `{agents, events, live}`

O resto do painel não muda.

## API

Rotas, formatos e exemplos em [docs/API.md](docs/API.md). Os bancos observados são somente leitura. Aprovações, limpezas, reset e despachos escrevem apenas no estado do painel; despachos executam o Hermes explicitamente.

## PWA

`manifest.webmanifest`, `sw.js` e `icons/` deixam o painel instalável no celular. A casca fica em cache e, se o servidor não responder, a página avisa em vez de mostrar o erro do navegador. Para forçar atualização nos clientes, aumente o sufixo em `SHELL`.

## Fuso horário

Todo horário é **America/Sao_Paulo**, independente do fuso do navegador ou do servidor: o cliente formata com `timeZone` fixo e o servidor usa `zoneinfo` no recorte do dia.

## Privacidade

- Leitura somente (`?mode=ro`), sem escrever no banco observado.
- Resumos truncados em ~110 caracteres, com credenciais mascaradas (`sk-…`, `ghp_…`, `Bearer …`, `token=…`).
- Resumos de ferramentas são truncados e mascarados; detalhes de falhas e saída das tarefas enviadas pelo painel podem conter informações sensíveis.
- Sem telemetria, CDN ou fonte externa na interface. Webhooks configurados e tarefas enviadas ao runtime podem usar rede.

## Testes

```sh
python3 -m unittest -v
```

Cobrem eventos e HTTP, correlação por execução, recusa de `Host` estranho, sanitização do rastro, percentis de latência e padrões de configuração. Não chamam modelo.

## Limites conhecidos

- Mostra o rótulo da ação e o resumo do argumento, não o texto completo da conversa nem o raciocínio do modelo.
- A duração das faixas da linha do tempo é o intervalo entre registros, não o tempo real de execução.
- Ações com menos de ~1,5 s podem passar entre duas leituras.
- Uma sessão por perfil: execuções simultâneas no mesmo perfil aparecem como a mais recente.
- A fila de aprovações é do painel; o agente consulta pela CLI ou pela API, quando você ligar essa chamada no fluxo dele.
- Sem autenticação; a fronteira de confiança é o túnel SSH.

## Estrutura

```
server.py                 HTTP local (estado, traço, uso, análise, PWA)
office_events.py          leitura de sessões, eventos, análise e CLI
office.html               mapa, animação e interface
sw.js / manifest / icons  camada PWA
pricing.example.json      tabela de preço opcional
config.example.json       configuração opcional
integration/              adaptador opcional por ganchos do runtime
docs/                     arquitetura, API, funcionalidades e deploy
```

Licença MIT.
## Apresentação limpa

Uma instalação nova não inclui bancos, eventos, tarefas, configuração pessoal ou sprites. Os oito perfis são exemplos genéricos; personalize as listas em `office_events.py`, `server.py` e `office.html` em conjunto. O estado do painel fica em `~/.local/state/hermes-pixel-hub/`.

Para ocultar o histórico observado antes de uma apresentação, com o servidor local em execução:

```sh
curl -X POST -H 'Content-Type: application/json' -d '{}' http://127.0.0.1:9121/office/reset-presentation
```

O corte é gravado no SQLite do painel pelo relógio do servidor, sobrevive à reabertura e reinício, e não é desfeito por Mostrar de novo. Eventos, traços, falhas, sessões, delegações, aprovações, diário e tarefas anteriores ficam ocultos, inclusive consulta de tarefa por ID. Atividade posterior volta a aparecer, inclusive na mesma sessão. Consumo e fontes originais permanecem intactos; o reset não transforma uso desconhecido em zero. Não execute em uma instalação alheia sem autorização.

### Enviar tarefa

Use **Tarefa** ou **Mandar tarefa** na ficha do agente. Requer Hermes instalado e os perfis configurados; `HERMES_BIN` pode selecionar seu executável. O seletor usa o modelo/provedor padrão do `config.yaml`; alternativas explícitas podem ser configuradas em `SUGESTOES`, sem catálogo ou plano pessoal embutido. Uma tarefa viva por agente; tarefas anteriores ocultas pelo reset continuam bloqueando envio duplicado. Logs ficam no estado privado do painel, nunca no repositório.
