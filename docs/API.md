# API local

Tudo em `127.0.0.1:<porta>`, sem autenticação própria: a fronteira é o túnel SSH. O servidor recusa `Host` que não seja o próprio endereço.

| rota | método | resposta |
| --- | --- | --- |
| `/office` | GET | página do painel |
| `/office/state` | GET | `{agents, events, live, activity}` |
| `/office/trace?profile=&n=` | GET | últimas chamadas de ferramenta do perfil |
| `/office/usage?profile=&hours=` | GET | chamadas, tokens e custo (quando há preço) |
| `/office/insight?profile=&what=&hours=` | GET | `what=timeline` (faixas + latência), `failures`, `sessions` |
| `/office/compare?hours=` | GET | `{rows, tree, approvals}`: comparativo, delegações e fila |
| `/office/compare.csv?hours=` | GET | comparativo em CSV |
| `/office/digest?day=` | GET | diário em Markdown (dia no fuso de Brasília) |
| `/office/approvals` | GET/POST | `{items}`; POST `{agent, task, question}` cria, `{id, decision}` decide |
| `/office/config` | GET | configuração efetiva |
| `/manifest.webmanifest`, `/sw.js`, `/icons/*` | GET | PWA |

## Exemplos

```sh
curl -s 'localhost:9121/office/insight?profile=atlas&what=timeline&hours=6' | jq '.latency[:3]'
curl -s 'localhost:9121/office/compare.csv?hours=24' > comparativo.csv
curl -s -X POST localhost:9121/office/approvals \
  -H 'Content-Type: application/json' \
  -d '{"agent":"atlas","task":"relatório","question":"Publicar o relatório?"}'
```

## CLI

```sh
python3 office_events.py aprovacoes listar
python3 office_events.py aprovacoes pedir atlas "Publicar o relatório?"
python3 office_events.py aprovacoes aprovar 7
```

## Formato

`/office/state`:

```json
{
  "agents": ["atlas", "orion"],
  "events": [{"id": 1, "run": "abc", "kind": "dispatch", "from": "atlas", "agent": "orion", "task": "…", "ts": 1760000000}],
  "live": [{"profile": "atlas", "state": "working", "activity": "terminal", "channel": "telegram", "age": 12, "seq": "…"}]
}
```

`/office/insight?what=timeline`:

```json
{"spans": [{"at": 1760000000, "end": 1760000004, "kind": "tool", "tool": "terminal", "text": "command: npm test"}],
 "latency": [{"tool": "terminal", "calls": 12, "p50": 2.3, "p95": 9.8, "max": 40.1}]}
```

A duração de cada faixa é o intervalo entre a chamada e o próximo registro: é uma aproximação honesta, não o tempo real de execução da ferramenta.
## Reset persistente de apresentação

`POST /office/reset-presentation` com `{}` retorna `{presentation_reset: {ts, at}, usage_preserved: true}`. O servidor ignora timestamps do cliente, grava um corte global monotônico em `office.sqlite3` e expõe a marca em `GET /office/state`. Somente histórico estritamente posterior é visível. Não apaga bancos de origem nem consumo; `/office/usage` e contadores de consumo de `/office/compare` permanecem disponíveis. O corte inclui detalhes de despacho por ID e sinais do adaptador de atividade. As limpezas reversíveis `/office/clear`, `/office/restore`, `/office/clear-failures`, `/office/restore-failures` são independentes e nunca restauram histórico anterior à apresentação.

`GET /office/models?profile=atlas` fornece os padrões configurados do perfil. `POST /office/dispatch` aceita `agent`, `prompt` e opcionalmente `model`, `provider`; executa o runtime local. `GET /office/dispatch?n=12` lista tarefas visíveis; `?id=<run>` consulta saída (404 se anterior ao corte). `GET /office/failures?profile=atlas&hours=24&limit=200` retorna falhas detalhadas e contagem por ferramenta. Todos são restritos ao servidor loopback: não há autenticação para exposição pública.
