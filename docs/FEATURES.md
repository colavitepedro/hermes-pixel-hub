# Funcionalidades

## Mapa

- Personagens com caminhada em oito direções, obstáculos reais e ordenação por profundidade.
- Quem está trabalhando vai ao posto, para e assume a pose com o ícone da categoria.
- Arrastar move o posto (salvo no navegador); **Restaurar** volta ao original.
- Zoom por botões ou roda do mouse; arrastar o chão move a câmera; duplo clique recentraliza.

## Atividade

- Faixa "Agora" com quem está em ação, canal e tempo.
- Ciclos agrupados por execução, com trilho despacho → início → conclusão/falha.
- **Rever** repete a cena do despacho; **Achar** destaca o personagem; **Traço** abre o registro.
- Busca por texto e filtro por agente; **Limpar** esconde o que já foi visto sem apagar do servidor.

## Ficha do personagem

| aba | conteúdo |
| --- | --- |
| Estado | papel, canal, último sinal, posição e ações recentes |
| Eventos | histórico do personagem |
| Traço | chamadas e retornos de ferramenta, com **Copiar** e **Reproduzir** |
| Uso | janela de chamadas, tokens, cache, sessões e quebra por modelo |

## Análise

- **Linha do tempo** por ferramenta, com eixo de horário e tabela de latência (p50, p95, máximo).
- **Sessões** abertas, tempo de vida e ociosidade.
- **Delegações** observadas entre perfis, com duração e estado.
- **Comparar** os perfis por chamadas, tokens, ferramentas, falhas e volume, com exportação CSV.
- **Aprovações**: fila com aprovar/rejeitar; o agente consulta a API quando o gancho existir.
- **Diário** em Markdown, com download.

## Operação

- **Webhook opcional**: uma verificação por minuto procura falhas novas e envia `{tipo, perfil, ferramenta, texto, quando}` para a URL configurada; repetições do mesmo instante não são reenviadas.
- **Aprovações pela CLI**: `python3 office_events.py aprovacoes listar|pedir|aprovar|rejeitar` para o agente consultar sem navegador.

- Selo de falhas das últimas 24 h no cabeçalho, atualizado a cada minuto.
- Selo "agora / atualizado há Ns" mostrando se a leitura está viva.
- PWA instalável no celular, com casca em cache e aviso quando o servidor não responde.
- Horários sempre em `America/Sao_Paulo`.

## O que o painel não faz

- Não executa nada: é somente leitura sobre bancos de sessão e uma tabela própria de eventos.
- Não mostra o texto da conversa nem o raciocínio do modelo; mostra ferramenta, resumo de argumento e retorno.
- Não estima custo sem tabela de preço configurada.
- Não aprova nada sozinho: a fila só registra a decisão que você toma.
## Reset persistente de apresentação

`POST /office/reset-presentation` com `{}` retorna `{presentation_reset: {ts, at}, usage_preserved: true}`. O servidor ignora timestamps do cliente, grava um corte global monotônico em `office.sqlite3` e expõe a marca em `GET /office/state`. Somente histórico estritamente posterior é visível. Não apaga bancos de origem nem consumo; `/office/usage` e contadores de consumo de `/office/compare` permanecem disponíveis. O corte inclui detalhes de despacho por ID e sinais do adaptador de atividade. As limpezas reversíveis `/office/clear`, `/office/restore`, `/office/clear-failures`, `/office/restore-failures` são independentes e nunca restauram histórico anterior à apresentação.

`GET /office/models?profile=atlas` fornece os padrões configurados do perfil. `POST /office/dispatch` aceita `agent`, `prompt` e opcionalmente `model`, `provider`; executa o runtime local. `GET /office/dispatch?n=12` lista tarefas visíveis; `?id=<run>` consulta saída (404 se anterior ao corte). `GET /office/failures?profile=atlas&hours=24&limit=200` retorna falhas detalhadas e contagem por ferramenta. Todos são restritos ao servidor loopback: não há autenticação para exposição pública.
