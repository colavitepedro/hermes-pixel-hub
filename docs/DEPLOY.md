# Publicar

## Serviço

```ini
# ~/.config/systemd/user/pixel-hub.service
[Unit]
Description=Painel de agentes
After=default.target

[Service]
Type=simple
WorkingDirectory=%h/hermes-pixel-hub
ExecStart=/usr/bin/python3 server.py --port 9121
Restart=always
RestartSec=3
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=default.target
```

```sh
systemctl --user daemon-reload
systemctl --user enable --now pixel-hub
systemctl --user status pixel-hub
```

O servidor escuta em `127.0.0.1` e valida o cabeçalho `Host` contra a própria porta.

## Acesso pelo celular

```sh
ssh -N -L 9121:127.0.0.1:9121 usuario@host
```

Abra `http://127.0.0.1:9121/office` no aparelho. Como o endereço é loopback, o navegador trata como contexto seguro e o app fica instalável ("Adicionar à tela de início"). O service worker guarda a casca: se o túnel cair, o painel mostra o aviso em vez do erro do navegador.

## Atualizar

```sh
git pull && systemctl --user restart pixel-hub
```

O `sw.js` mantém o cache entre versões. Para forçar atualização nos clientes, aumente o sufixo em `SHELL` (`painel-shell-v2`).

## Configuração

- `config.example.json` → `config.json`: título, janela padrão, webhook, retenção.
- `pricing.example.json` → `pricing.json`: preço em dólar por milhão de tokens, por modelo.

Sem esses arquivos o painel usa os padrões e informa que não há preço configurado, em vez de estimar.

## Checklist antes de publicar mudanças

1. `python3 -m unittest -v` verde.
2. `node --check` no bloco de script extraído da página.
3. Abrir a página, clicar em um personagem, abrir a aba Traço e o painel de Análise.
4. Conferir que `/office/state` responde 200 e que o selo "atualizado há" conta.
