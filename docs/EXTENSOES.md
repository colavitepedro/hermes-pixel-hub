# Estender

## Outro runtime

Implemente em `office_events.py`:

```python
def live_activity(profiles):
    return [{
        'profile': 'meu-agente',
        'state': 'working',       # ou 'idle'
        'activity': 'terminal',   # categoria fechada
        'channel': 'telegram',
        'since': 1760000000,      # epoch segundos
        'age': 12,                # segundos desde o último sinal
        'seq': '1760000000-terminal',  # muda a cada ação nova
    }]

def trace(profile, limit=12):
    return [{'at': 1760000000, 'kind': 'call', 'tool': 'shell', 'text': 'npm test'}]
```

## Ganchos por chamada

`integration/` traz um plugin opcional que emite um evento por ferramenta por socket Unix, com identificadores opacos. Serve para quem precisa de granularidade menor que o intervalo de leitura; exige ativar o plugin no runtime e reiniciar o processo observado.

## Novas categorias

1. Acrescente a chave em `ACTIVITY_HINTS` (`office_events.py`).
2. Acrescente o rótulo em `ACTIVITY_LABEL` e o ícone em `PROP_SVG` (`office.html`).
