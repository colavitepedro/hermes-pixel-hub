# Arquitetura

## Fluxo

1. **Coleta** — `office_events.live_activity()` abre cada banco de sessão em modo leitura e pega a última linha com atividade. Guarda canal, instante e a descrição gravada pelo runtime.
2. **Redução** — `classify()` converte a descrição numa categoria fechada. `seq` muda a cada novo sinal, o que permite contar ações distintas sem guardar o texto.
3. **Resumo** — `snapshot()` junta perfis e eventos de despacho num único JSON.
4. **Transporte** — `server.py` expõe `/office/state` e `/office/trace`, com validação de `Host`.
5. **Apresentação** — `office.html` desenha terreno em canvas, posiciona personagens em DOM (ordenados por Y) e anima as mudanças.

## Estados do personagem

| origem | estado | efeito visual |
|---|---|---|
| sem sinal recente | `idle` | passeia pela zona, fala de vez em quando |
| sinal de sessão | categoria (`reading`, `writing`, `terminal`, `browsing`, `delegating`, `working`) | vai ao posto, para, halo + ícone da categoria |
| evento de despacho | `dispatch`/`start`/`finish`/`error` | caminha até quem chamou, balão "Recebi!", volta |

## Movimento

- Grade de 8 px (`TILE`), 50×35 células.
- Obstáculos: retângulos, círculos e a elipse do lago, mais a borda.
- A* com oito direções e bloqueio de corte de quina.
- `SAFE` limita a área de circulação para o sprite não encostar na borda do quadro.

## Decisões

- **DOM para personagens, canvas para o cenário**: o cenário é estático e barato de desenhar uma vez; os personagens precisam de foco, `aria-label` e clique.
- **Ordenação por Y**: `z-index = 2 + round(y)` mantém a profundidade correta sem ordenar a cada quadro.
- **Sem dependências**: qualquer máquina com Python roda; nada de Node, CDN ou fonte externa.
- **Falha silenciosa**: se o banco não abrir, o perfil simplesmente não aparece — o painel nunca cai por causa do observado.
