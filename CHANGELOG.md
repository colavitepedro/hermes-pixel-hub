# Mudanças

## 0.5.0

- Webhook opcional para falhas novas, com deduplicação por instante.
- CLI de aprovações (`listar`, `pedir`, `aprovar`, `rejeitar`) para o agente consultar sem navegador.
- Rotina de limpeza documentada: sandboxes de teste em `cache/scratch` são descartáveis.

## 0.4.0

- PWA: manifest, service worker com casca em cache, ícones e aviso de servidor fora do ar.
- Busca no histórico e filtro por agente.
- Tabela de latência por ferramenta (p50, p95, máximo) na linha do tempo.
- Exportação CSV do comparativo; download do diário em Markdown.
- Selo de falhas das últimas 24 h no cabeçalho.
- Rotas `/office/config`, `/office/compare.csv`, `/office/approvals`.
- Correção: CSP bloqueava a instalação do service worker.

## 0.3.0

- Painel de análise: linha do tempo, sessões, delegações, comparativo, aprovações e diário.
- Zoom e câmera no mapa; reprodução do traço.
- UX mobile: barra inferior, ícones de 44 px, ficha em tela cheia.

## 0.2.0

- Arrastar personagens, limpar histórico, pausar cena, aba Traço e aba Uso.
- Horários fixos em America/Sao_Paulo.

## 0.1.0

- Mapa pixel-art com atividade ao vivo vinda do banco de sessões.
