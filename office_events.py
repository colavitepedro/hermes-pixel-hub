"""Eventos do despacho observado, atividade ao vivo das sessões e CLI de acompanhamento."""
import argparse
import math
import json
import re
from contextlib import closing
from datetime import datetime
import os
from pathlib import Path
import sqlite3
import time
import subprocess
from zoneinfo import ZoneInfo
import time
import uuid

PROFILES = Path.home() / '.hermes/profiles'
AGENTS = ('atlas','orion','rio','cedro','safira','lumen','turing','iris')
EDGES = {'atlas': {'orion','lumen','turing','iris'},
         'orion': {'rio','cedro','safira'}}
KINDS = ('dispatch','start','finish','error')
PATH = Path.home()/'.local/state/hermes-pixel-hub/office.sqlite3'

def presentation_reset():
    """Persistent presentation boundary; read-only and independent of ordinary clears."""
    try:
        with closing(sqlite3.connect(PATH.as_uri() + '?mode=ro', uri=True, timeout=.6)) as db:
            row = db.execute("SELECT v FROM settings WHERE k='presentation_reset'").fetchone()
        return json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError):
        return None


def presentation_cutoff():
    return float((presentation_reset() or {}).get('ts', 0))


def reset_presentation():
    """Hide earlier presentation history, never delete source records or usage."""
    with closing(_settings_db()) as db, db:
        db.execute('BEGIN IMMEDIATE')
        now = time.time()
        old = db.execute("SELECT v FROM settings WHERE k='presentation_reset'").fetchone()
        ts = max(now, float(json.loads(old[0])['ts']) if old else 0)
        mark = {'ts': ts, 'at': now}
        db.execute("DELETE FROM settings WHERE k IN ('cleared','cleared_failures')")
        db.execute("INSERT INTO settings(k,v) VALUES('presentation_reset',?) "
                   'ON CONFLICT(k) DO UPDATE SET v=excluded.v', (json.dumps(mark),))
    return {'presentation_reset': mark, 'usage_preserved': True}


def presentation_activity(reader):
    """Adapt the local socket reader's monotonic timestamps without modifying it."""
    if reader is None:
        return None
    data = reader.snapshot()
    cutoff = presentation_cutoff()
    if not cutoff:
        return data
    # Reader schema v1 omits timestamps publicly; its rows track every packet's
    # monotonic receipt time. Keep only genuinely new signals after the boundary.
    boundary = time.monotonic() - (time.time() - cutoff)
    with reader._lock:
        visible = {key for key, row in reader._rows.items() if row.updated > boundary}
    return {**data, 'sessions': [s for s in data['sessions']
                               if (s['profile'], s['session']) in visible]}


# Segundos sem atividade de sessão para considerar o perfil ocioso.
LIVE_WINDOW = 150

# Rótulos que o Hermes grava no banco de sessão. Nada de argumentos, caminhos ou conteúdo.
ACTIVITY_HINTS = (
    ('terminal', 'terminal'), ('execute_code', 'terminal'), ('code', 'terminal'),
    ('read_file', 'reading'), ('search_files', 'reading'), ('ocr', 'reading'),
    ('write_file', 'writing'), ('patch', 'writing'),
    ('web_search', 'browsing'), ('web_extract', 'browsing'), ('browser', 'browsing'),
    ('delegate_task', 'delegating'), ('subagent', 'delegating'),
    ('vision_analyze', 'tool'), ('image', 'tool'),
)


def classify(description, source):
    """Categoria grosseira a partir do texto de atividade; nunca devolve o texto original."""
    text = (description or '').lower()
    for needle, activity in ACTIVITY_HINTS:
        if needle in text:
            return activity
    if 'starting new turn' in text or 'stream' in text or 'api call' in text:
        return 'working'
    if source == 'subagent':
        return 'delegating'
    return 'working'


def live_activity(profiles=AGENTS):
    """Atividade deduzida do último registro de sessão de cada perfil. Somente leitura."""
    now = time.time()
    rows = []
    for slug in profiles:
        path = PROFILES / slug / 'state.db'
        try:
            with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.4)) as db:
                row = db.execute(
                    'SELECT COALESCE(NULLIF(last_activity_at,0),started_at), source, '
                    'last_activity_description FROM sessions '
                    'WHERE message_count > 0 AND hidden = 0 '
                    'ORDER BY COALESCE(NULLIF(last_activity_at,0),started_at) DESC LIMIT 1'
                ).fetchone()
        except sqlite3.Error:
            continue
        if not row or not isinstance(row[0], (int, float)) or row[0] <= presentation_cutoff():
            continue
        age = now - row[0]
        if age < 0 or age > 30 * 86400:
            continue
        activity = classify(row[2], row[1])
        rows.append({
            'profile': slug,
            'state': 'working' if age <= LIVE_WINDOW else 'idle',
            'activity': activity,
            'channel': row[1] or 'desconhecido',
            'since': row[0],
            'age': int(age),
            # muda a cada novo sinal do Hermes, então o painel consegue contar cada ação
            'seq': f'{int(row[0] * 1000)}-{activity}',
        })
    return rows


SECRET = re.compile(r'(sk-[A-Za-z0-9_-]{8,}|gh[pousr]_[A-Za-z0-9]{8,}|xox[abp]-[A-Za-z0-9-]{8,}|'
                    r'Bearer\s+[A-Za-z0-9._-]{8,}|(?i:token|senha|password|secret)[^\s,}]{0,4}[=:]\s*[^\s,}]{6,})')


def redact(text, limit=110):
    """Resume um argumento de ferramenta e remove credenciais aparentes."""
    text = ' '.join(str(text or '').split())
    text = SECRET.sub('[segredo]', text)
    text = re.sub(r'''(?i)(?:api[_-]?key|access[_-]?token|authorization|password|senha|secret|token)[\"']*\s*[=:]\s*[\"']?[^\s,}\"'&]+''', '[segredo]', text)
    return text if len(text) <= limit else text[:limit - 1] + '…'


def tool_summary(name, arguments):
    """Frase curta do que a ferramenta faz, sem despejar o payload inteiro."""
    try:
        args = json.loads(arguments) if isinstance(arguments, str) else (arguments or {})
    except (ValueError, TypeError):
        return redact(arguments, 70)
    if not isinstance(args, dict):
        return redact(args)
    for key in ('command', 'query', 'file_path', 'path', 'url', 'prompt', 'name'):
        value = args.get(key)
        if isinstance(value, str) and value.strip():
            return f'{key}: {redact(value)}'
    keys = ', '.join(list(args)[:4])
    return redact(keys, 70) if keys else 'sem argumentos'


def result_summary(content):
    """Primeira linha útil de um resultado de ferramenta, sem despejar o JSON bruto."""
    raw = str(content or '')
    try:
        data = json.loads(raw)
    except ValueError:
        return redact(raw, 90)
    if isinstance(data, dict):
        if data.get('error'):
            return 'erro: ' + redact(data['error'], 80)
        for key in ('output', 'message', 'text', 'content', 'result'):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                line = next((ln for ln in value.splitlines() if len(ln.strip()) > 8), next((ln for ln in value.splitlines() if ln.strip()), ''))
                return redact(line, 90)
        return redact(', '.join(list(data)[:5]), 70)
    return redact(raw, 90)


def usage(profile, hours=24):
    """Consumo do perfil na janela: chamadas, tokens e custo quando o runtime souber preço."""
    path = PROFILES / profile / 'state.db'
    cutoff = time.time() - hours * 3600
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.6)) as db:
            rows = db.execute(
                'SELECT model, billing_provider, api_call_count, input_tokens, output_tokens, '
                'cache_read_tokens, COALESCE(actual_cost_usd, estimated_cost_usd) '
                'FROM session_model_usage WHERE last_seen >= ?', (cutoff,)).fetchall()
            sess = db.execute('SELECT COUNT(*), COALESCE(SUM(tool_call_count),0), COALESCE(SUM(message_count),0) '
                              'FROM sessions WHERE COALESCE(NULLIF(last_activity_at,0),started_at) >= ?',
                              (cutoff,)).fetchone()
    except (sqlite3.Error, ValueError):
        return {'models': [], 'calls': 0, 'tokensIn': 0, 'tokensOut': 0, 'cacheRead': 0,
                'cost': 0.0, 'costKnown': False, 'sessions': 0, 'tools': 0, 'messages': 0}
    models = {}
    for model, provider, calls, tin, tout, cache, cost in rows:
        key = (model or '?', provider or '?')
        m = models.setdefault(key, {'model': key[0], 'provider': key[1], 'calls': 0,
                                    'tokensIn': 0, 'tokensOut': 0, 'cacheRead': 0, 'cost': 0.0})
        m['calls'] += int(calls or 0)
        m['tokensIn'] += int(tin or 0)
        m['tokensOut'] += int(tout or 0)
        m['cacheRead'] += int(cache or 0)
        m['cost'] += float(cost or 0)
    ordered = sorted(models.values(), key=lambda m: m['tokensIn'] + m['tokensOut'], reverse=True)
    total = {'calls': 0, 'tokensIn': 0, 'tokensOut': 0, 'cacheRead': 0, 'cost': 0.0}
    for m in ordered:
        for k in total:
            total[k] += m[k]
    return {'models': ordered, **total, 'costKnown': bool(rows) and all(row[6] is not None for row in rows),
            'sessions': int(sess[0] or 0), 'tools': int(sess[1] or 0), 'messages': int(sess[2] or 0)}




# ------------------------------------------------------------------ análise ----

PRICING_FILE = Path(__file__).with_name('pricing.json')


def pricing():
    """Tabela opcional modelo -> {in, out} em dólar por milhão de tokens."""
    try:
        return json.loads(PRICING_FILE.read_text())
    except (OSError, ValueError):
        return {}


def _db(profile, timeout=.6):
    return sqlite3.connect((PROFILES / profile / 'state.db').as_uri() + '?mode=ro', uri=True, timeout=timeout)


def timeline(profile, hours=24, limit=400):
    """Faixas de atividade: chamada de ferramenta, resposta, mensagem do usuário e falha."""
    cutoff = max(time.time() - hours * 3600, presentation_cutoff())
    try:
        with closing(_db(profile)) as db:
            rows = db.execute(
                'SELECT role, tool_name, tool_calls, content, timestamp, finish_reason FROM messages '
                'WHERE timestamp > ? AND session_id IN (SELECT id FROM sessions WHERE hidden = 0) '
                'ORDER BY timestamp DESC, id DESC LIMIT ?', (cutoff, limit)).fetchall()
    except (sqlite3.Error, ValueError):
        return []
    rows.reverse()
    spans = []
    for i, (role, tool_name, calls, content, ts, finish) in enumerate(rows):
        at = float(ts or 0)
        nxt = float(rows[i + 1][4] or 0) if i + 1 < len(rows) else at
        dur = max(0.4, min(180.0, nxt - at)) if nxt >= at else 0.4
        if role == 'assistant':
            try:
                parsed = json.loads(calls) if calls else []
            except ValueError:
                parsed = []
            if isinstance(parsed, list) and parsed:
                for call in parsed:
                    if not isinstance(call, dict):
                        continue
                    fn = call.get('function') or {}
                    if not isinstance(fn, dict):
                        continue
                    name = fn.get('name') or call.get('name') or 'ferramenta'
                    spans.append({'at': at, 'end': at + dur, 'kind': 'tool', 'tool': name,
                                  'text': tool_summary(name, fn.get('arguments'))})
                continue
            if (content or '').strip():
                spans.append({'at': at, 'end': at + dur, 'kind': 'answer', 'tool': '',
                              'text': redact(str(content).split('\n')[0], 90)})
        elif role == 'user':
            spans.append({'at': at, 'end': at + dur, 'kind': 'user', 'tool': '',
                          'text': redact(str(content or '')[:90], 90)})
        else:
            bad = str(finish or '').lower() in ('error', 'failed')
            if not bad and content:
                try:
                    data = json.loads(content)
                    bad = isinstance(data, dict) and (_result_failed(data))
                except ValueError:
                    bad = 'Traceback (most recent call last)' in str(content)
            spans.append({'at': at, 'end': at + dur, 'kind': 'error' if bad else 'tool',
                          'tool': tool_name or 'ferramenta', 'text': result_summary(content)})
    return spans


def latency(spans):
    """p50/p95 por ferramenta a partir das faixas observadas."""
    by_tool = {}
    for sp in spans:
        if sp['kind'] != 'tool':
            continue
        by_tool.setdefault(sp['tool'], []).append(max(0.1, sp['end'] - sp['at']))
    out = []
    for tool, values in sorted(by_tool.items(), key=lambda kv: -len(kv[1])):
        values.sort()
        pick = lambda q: values[min(len(values) - 1, int(round(q * (len(values) - 1))))]
        out.append({'tool': tool, 'calls': len(values), 'p50': round(pick(.5), 2),
                    'p95': round(pick(.95), 2), 'max': round(values[-1], 2)})
    return out


def _result_failed(data):
    if data.get('error'):
        return True
    try:
        return int(data.get('exit_code') or 0) != 0
    except (ValueError, TypeError, OverflowError):
        return True


def failure_detail(content, limit=180):
    """Melhor linha para explicar uma falha: erro real, não o eco do comando."""
    texto = str(content or '')
    try:
        data = json.loads(texto)
    except (ValueError, TypeError):
        data = None
    if isinstance(data, dict):
        for chave in ('error', 'message', 'stderr', 'traceback'):
            valor = data.get(chave)
            if valor and str(valor).strip():
                linha = redact(str(valor).strip().splitlines()[-1], limit)
                codigo = data.get('exit_code')
                return f'[{codigo}] {linha}' if codigo not in (None, 0, '0') else linha
        codigo = data.get('exit_code')
        saida = str(data.get('output') or '').strip().splitlines()
        if saida:
            return (f'[{codigo}] ' if codigo not in (None, 0, '0') else '') + redact(saida[-1], limit)
    linhas = [l for l in texto.strip().splitlines() if l.strip()]
    for linha in reversed(linhas):
        if re.search(r'(?i)(error|erro|exception|traceback|failed|falhou|exit code)', linha):
            return redact(linha, limit)
    return redact(linhas[-1] if linhas else texto, limit)


def failures(profile, hours=24, limit=20):
    """Falhas observáveis: resultados com erro e sessões encerradas por falha."""
    cutoff = max(time.time() - hours * 3600, presentation_cutoff())
    out = []
    try:
        with closing(_db(profile)) as db:
            rows = db.execute('SELECT tool_name, content, timestamp FROM messages WHERE role = "tool" '
                              'AND timestamp > ? AND session_id IN (SELECT id FROM sessions WHERE hidden = 0) '
                              'ORDER BY timestamp DESC', (cutoff,)).fetchall()
            ended = db.execute('SELECT end_reason, ended_at FROM sessions WHERE hidden = 0 AND ended_at > ? '
                               'AND end_reason IS NOT NULL AND end_reason NOT IN ("completed", "user_stop") '
                               'ORDER BY ended_at DESC', (cutoff,)).fetchall()
    except (sqlite3.Error, ValueError):
        return {'count': 0, 'items': []}
    for tool, content, ts in rows:
        try:
            data = json.loads(content)
        except (ValueError, TypeError):
            data = None
        bad = isinstance(data, dict) and (_result_failed(data))
        if not bad and 'Traceback (most recent call last)' in str(content or ''):
            bad = True
        if bad:
            out.append({'at': float(ts or 0), 'tool': tool or 'ferramenta',
                        'text': failure_detail(content),
                        'raw': redact(str(content or '').replace('\n', ' '), 400)})
    for reason, started in ended:
        out.append({'at': float(started or 0), 'tool': 'sessão', 'text': 'encerrada: ' + redact(reason)})
    out.sort(key=lambda item: item['at'], reverse=True)
    por_ferramenta = {}
    for item in out:
        por_ferramenta[item['tool']] = por_ferramenta.get(item['tool'], 0) + 1
    return {'count': len(out), 'items': out[:limit],
            'byTool': sorted(por_ferramenta.items(), key=lambda kv: -kv[1])}


def active_sessions(profile, minutes=90, limit=10):
    """Sessões abertas agora, com tempo decorrido."""
    cutoff = max(time.time() - minutes * 60, presentation_cutoff())
    try:
        with closing(_db(profile)) as db:
            rows = db.execute(
                'SELECT id, source, model, started_at, COALESCE(NULLIF(last_activity_at,0),started_at), '
                'message_count, tool_call_count FROM sessions WHERE ended_at IS NULL '
                'AND COALESCE(NULLIF(last_activity_at,0),started_at) > ? '
                'ORDER BY 5 DESC LIMIT ?', (cutoff, limit)).fetchall()
    except (sqlite3.Error, ValueError):
        return []
    now = time.time()
    return [{'id': r[0][:12], 'source': r[1] or '—', 'model': r[2] or '—',
             'started': int(float(r[3] or 0)), 'last': int(float(r[4] or 0)),
             'elapsed': int(now - float(r[3] or now)), 'idle': int(now - float(r[4] or now)),
             'messages': int(r[5] or 0), 'tools': int(r[6] or 0)} for r in rows]


def cost_of(usage_data, table=None):
    """Custo estimado com a tabela local; devolve None quando não há preço."""
    table = pricing() if table is None else table
    if not isinstance(table, dict) or not table:
        return None
    total = 0.0
    known = False
    for model in usage_data.get('models', []):
        price = table.get(model['model'])
        if not isinstance(price, dict):
            return None
        try:
            pin, pout = float(price['in']), float(price['out'])
        except (KeyError, TypeError, ValueError):
            return None
        if not all(math.isfinite(v) and v >= 0 for v in (pin, pout)):
            return None
        known = True
        total += model['tokensIn'] / 1e6 * pin
        total += model['tokensOut'] / 1e6 * pout
    return round(total, 4) if known else None


def scan_failures(seen, hours=2, limit=3):
    """Compara falhas novas com o último instante visto e devolve os avisos pendentes."""
    novos = []
    if limit <= 0:
        return novos
    for slug in AGENTS:
        dados = failures(slug, hours, limit=1000000)
        marco = seen.get(slug, 0)
        recentes = sorted((item for item in dados['items'] if item['at'] > marco), key=lambda item: item['at'])
        if recentes:
            boundary = recentes[min(limit, len(recentes)) - 1]['at']
            batch = [item for item in recentes if item['at'] <= boundary]
            seen[slug] = boundary
            for item in batch:
                novos.append({'tipo': 'falha', 'perfil': slug, 'ferramenta': item['tool'],
                              'texto': item['text'], 'quando': item['at']})
    return novos


def config():
    """Configuração opcional do painel (config.json ao lado do código)."""
    defaults = {'title': 'Equipe', 'window_hours': 6, 'webhook': '', 'retention_days': 30}
    try:
        loaded = json.loads(Path(__file__).with_name('config.json').read_text())
        if isinstance(loaded, dict):
            defaults.update({k: v for k, v in loaded.items() if k in defaults})
    except (OSError, ValueError):
        pass
    return defaults


def notify_webhook(payload):
    """Avisa um webhook configurado; nunca derruba o painel se falhar."""
    url = config().get('webhook') or ''
    if not url.startswith(('http://', 'https://')):
        return False
    try:
        import urllib.request
        body = json.dumps(payload).encode()
        req = urllib.request.Request(url, data=body, headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(req, timeout=3):
            return True
    except Exception:
        return False


def compare(hours=24):
    """Uma linha por perfil: chamadas, tokens, ferramentas, falhas e custo."""
    rows = []
    for slug in AGENTS:
        u = usage(slug, hours)
        f = failures(slug, hours)
        rows.append({'profile': slug, 'calls': u['calls'], 'tokensIn': u['tokensIn'],
                     'tokensOut': u['tokensOut'], 'cacheRead': u['cacheRead'],
                     'tools': u['tools'], 'sessions': u['sessions'],
                     'errors': f['count'], 'cost': cost_of(u)})
    return rows


def tree(hours=24):
    """Delegações observadas como árvore: quem chamou quem, com tempo e estado."""
    cutoff = max(time.time() - hours * 3600, presentation_cutoff())
    try:
        with closing(sqlite3.connect(PATH.as_uri() + '?mode=ro', uri=True, timeout=.4)) as db:
            rows = db.execute('SELECT run,kind,sender,agent,task,ts FROM events WHERE ts > ? ORDER BY ts',
                              (cutoff,)).fetchall()
    except sqlite3.Error:
        return []
    runs = {}
    for run, kind, sender, agent, task, ts in rows:
        r = runs.setdefault(run, {'run': run, 'task': task, 'from': sender, 'to': agent,
                                  'start': ts, 'end': ts, 'state': 'despachado'})
        r['end'] = max(r['end'], ts)
        r['start'] = min(r['start'], ts)
        if kind == 'finish':
            r['state'] = 'concluído'
        elif kind == 'error':
            r['state'] = 'falhou'
        elif kind == 'start':
            r['state'] = 'executando'
    return sorted(runs.values(), key=lambda r: r['start'], reverse=True)[:40]


def _approvals_db():
    PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(PATH, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    db = sqlite3.connect(PATH, timeout=2)
    db.execute("""CREATE TABLE IF NOT EXISTS approvals (
        id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT, task TEXT, question TEXT,
        status TEXT DEFAULT 'pending', created_at INTEGER, decided_at INTEGER)""")
    return db


def approvals(write=None, approval_id=None, decision=None, agent=None, task=None, question=None):
    """Fila de aprovação humana. Sem write, apenas lê."""
    if write not in (None, 'create', 'decide'):
        raise ValueError('operação inválida')
    if write == 'create':
        if agent not in AGENTS or not isinstance(question, str) or not question.strip() or (task is not None and not isinstance(task, str)):
            raise ValueError('pedido de aprovação inválido')
        with closing(_approvals_db()) as db, db:
            cur = db.execute('INSERT INTO approvals(agent,task,question,created_at) VALUES(?,?,?,?)',
                             (agent, (task or '')[:120], question[:400], time.time()))
            return {'id': cur.lastrowid}
    if write == 'decide':
        if decision not in ('approved', 'rejected') or not approval_id:
            raise ValueError('decisão inválida')
        with closing(_approvals_db()) as db, db:
            cur = db.execute('UPDATE approvals SET status = ?, decided_at = ? WHERE id = ? AND status = "pending"',
                             (decision, int(time.time()), int(approval_id)))
            return {'updated': cur.rowcount}
    try:
        with closing(sqlite3.connect(PATH.as_uri() + '?mode=ro', uri=True, timeout=.6)) as db:
            rows = db.execute('SELECT id,agent,task,question,status,created_at,decided_at FROM approvals '
                              'WHERE created_at > ? ORDER BY id DESC LIMIT 50', (presentation_cutoff(),)).fetchall()
    except sqlite3.Error:
        return []
    return [dict(zip(('id', 'agent', 'task', 'question', 'status', 'created', 'decided'), r)) for r in rows]


def digest(day=None):
    """Resumo em markdown do dia: eventos, uso, falhas e sessões."""
    tz = ZoneInfo('America/Sao_Paulo')
    day = day or datetime.now(tz).strftime('%Y-%m-%d')
    start = datetime.strptime(day, '%Y-%m-%d').replace(tzinfo=tz).timestamp()
    end = start + 86400
    hours = max(1, (time.time() - start) / 3600)
    lines = [f'# Equipe · {day} (horário de Brasília)', '']
    try:
        with closing(sqlite3.connect(PATH.as_uri() + '?mode=ro', uri=True, timeout=.4)) as db:
            ev = db.execute('SELECT kind, COUNT(*) FROM events WHERE ts BETWEEN ? AND ? AND ts > ? GROUP BY kind',
                            (int(start), int(end), presentation_cutoff())).fetchall()
    except sqlite3.Error:
        ev = []
    total_ev = sum(n for _, n in ev) or 0
    lines.append(f'- eventos de despacho: **{total_ev}**' + (
        ' (' + ', '.join(f'{k}: {n}' for k, n in ev) + ')' if ev else ''))
    rows = compare(hours)
    lines += ['', '| perfil | chamadas | tokens in | tokens out | ferramentas | falhas |',
              '| --- | --- | --- | --- | --- | --- |']
    for r in rows:
        lines.append(f"| {r['profile']} | {r['calls']} | {r['tokensIn']} | {r['tokensOut']} | "
                     f"{r['tools']} | {r['errors']} |")
    worst = sorted(rows, key=lambda r: r['errors'], reverse=True)[:3]
    fails = [r for r in worst if r['errors']]
    lines.append('')
    lines.append('## Atenção' if fails else '## Sem falhas registradas')
    for r in fails:
        lines.append(f"- **{r['profile']}**: {r['errors']} falha(s) nas últimas {int(hours)} h")
    return '\n'.join(lines)

def trace(profile, limit=12):
    """Últimas ações observáveis do perfil: chamadas de ferramenta e respostas. Somente leitura."""
    path = PROFILES / profile / 'state.db'
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.6)) as db:
            session = db.execute('SELECT id FROM sessions WHERE message_count > 0 AND hidden = 0 '
                                 'ORDER BY COALESCE(NULLIF(last_activity_at,0),started_at) DESC LIMIT 1').fetchone()
            if not session:
                return []
            rows = db.execute('SELECT role, tool_name, tool_calls, content, timestamp FROM messages '
                              'WHERE session_id = ? AND timestamp > ? AND role IN ("assistant","tool") ORDER BY id DESC LIMIT ?',
                              (session[0], presentation_cutoff(), max(4, min(40, int(limit) * 3)))).fetchall()
    except (sqlite3.Error, ValueError):
        return []
    steps = []
    for role, tool_name, calls, content, ts in rows:
        stamp = float(ts or 0)
        if role == 'tool':
            steps.append({'at': stamp, 'kind': 'result', 'tool': tool_name or 'ferramenta',
                          'text': result_summary(content)})
            continue
        try:
            parsed = json.loads(calls) if calls else []
        except ValueError:
            parsed = []
        for call in parsed if isinstance(parsed, list) else []:
            fn = call.get('function') or {}
            name = fn.get('name') or call.get('name') or 'ferramenta'
            steps.append({'at': stamp, 'kind': 'call', 'tool': name,
                          'text': tool_summary(name, fn.get('arguments'))})
        if not parsed and content:
            first = redact(str(content).split('\n')[0], 100)
            if first:
                steps.append({'at': stamp, 'kind': 'answer', 'tool': '', 'text': first})
    steps.reverse()
    return steps[-int(limit):]


def publish(run, kind, sender, agent, task):
    if kind not in KINDS or agent not in EDGES.get(sender, set()) or task != 'Canário de despacho':
        raise ValueError('Evento fora do escopo do piloto')
    PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(PATH, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    os.close(fd)
    with closing(sqlite3.connect(PATH, timeout=2)) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, run TEXT, kind TEXT,
            sender TEXT, agent TEXT, task TEXT, ts INTEGER)''')
        db.execute('INSERT INTO events(run,kind,sender,agent,task,ts) VALUES(?,?,?,?,?,?)',
                   (run,kind,sender,agent,task,time.time()))
        db.execute('DELETE FROM events WHERE id <= (SELECT max(id)-500 FROM events)')


def snapshot():
    try:
        with closing(sqlite3.connect(PATH.as_uri()+'?mode=ro', uri=True, timeout=.3)) as db:
            rows = db.execute('SELECT id,run,kind,sender,agent,task,ts FROM events WHERE ts > ? ORDER BY id DESC LIMIT 100', (presentation_cutoff(),)).fetchall()
    except sqlite3.Error:
        rows = []
    events = [dict(zip(('id','run','kind','from','agent','task','ts'), row)) for row in reversed(rows)]
    return {'agents': AGENTS, 'events': events, 'live': live_activity(AGENTS),
            'presentation_reset': presentation_reset()}


def canary(sender='atlas', agent='turing'):
    run, task = uuid.uuid4().hex, 'Canário de despacho'
    def event(kind):
        publish(run,kind,sender,agent,task)
    event('dispatch')
    try:
        with subprocess.Popen(['hermes','--profile',agent,'-z',
                               'Teste sintético. Não use ferramentas. Responda só FROTA_CANARIO_OK.'],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True) as proc:
            event('start')
            try:
                out, _ = proc.communicate(timeout=35)
            except subprocess.TimeoutExpired:
                proc.kill(); proc.communicate(); raise
            ok = proc.returncode == 0 and 'FROTA_CANARIO_OK' in out
    except (OSError, subprocess.SubprocessError, sqlite3.Error):
        ok = False
    event('finish' if ok else 'error')
    print('Canário validado.' if ok else 'Canário sem confirmação do agente.')
    return 0 if ok else 1


def watch(follow):
    labels = dict(dispatch='despacho',start='processo iniciado',finish='entrega confirmada',error='falha')
    cursor = 0
    while True:
        data = snapshot()
        for row in data['events']:
            if row['id'] > cursor:
                print(f"{row['id']:>4}  {row['from']} → {row['agent']}  |  {labels[row['kind']]}  |  {row['task']}", flush=True)
                cursor = row['id']
        for row in data['live']:
            if row['state'] == 'working':
                print(f"      {row['profile']}: {row['activity']} via {row['channel']}", flush=True)
        if not follow: return
        time.sleep(2)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=['canario', 'ver', 'acompanhar', 'ao-vivo', 'aprovacoes'])
    p.add_argument('resto', nargs='*', help='aprovacoes: listar | aprovar <id> | rejeitar <id> | pedir <agente> <pergunta>')
    a = p.parse_args()
    if a.action == 'canario': raise SystemExit(canary())
    if a.action == 'aprovacoes':
        sub = (a.resto or ['listar'])[0]
        if sub == 'listar':
            for item in approvals():
                if item['status'] != 'pending':
                    continue
                print(f"{item['id']:>3} {item['agent']:10} {item['task'][:30]:32} {item['question']}")
        elif sub in ('aprovar', 'rejeitar') and len(a.resto) > 1:
            decisao = 'approved' if sub == 'aprovar' else 'rejected'
            print(approvals(write='decide', approval_id=a.resto[1], decision=decisao))
        elif sub == 'pedir' and len(a.resto) > 2:
            print(approvals(write='create', agent=a.resto[1], task='cli', question=' '.join(a.resto[2:])))
        else:
            raise SystemExit('uso: aprovacoes listar | aprovar <id> | rejeitar <id> | pedir <agente> <pergunta>')
        raise SystemExit(0)
    if a.action == 'ao-vivo':
        for row in live_activity():
            print(f"{row['profile']:10} {row['state']:8} {row['activity']:11} {row['channel']:10} {row['age']}s")
        raise SystemExit(0)
    try: watch(a.action == 'acompanhar')
    except KeyboardInterrupt: pass


# ---------------------------------------------------------------- marca d'água ----
# O "Limpar" do painel guarda o corte no servidor, não no navegador: assim vale
# para outro navegador, outra porta ou o app instalado, que têm storage separado.

def _settings_db():
    PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    db = sqlite3.connect(PATH, timeout=2)
    db.execute('CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS dispatches ('
               'run TEXT PRIMARY KEY, agent TEXT, prompt TEXT, started INTEGER, '
               'pid INTEGER, log TEXT, ended INTEGER, code INTEGER)')
    return db


def watermark():
    """Corte atual do histórico limpo: {'ts': epoch, 'at': epoch} ou None."""
    try:
        with closing(_settings_db()) as db:
            row = db.execute("SELECT v FROM settings WHERE k='cleared'").fetchone()
        return json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError):
        return None


def set_watermark(ts=None):
    marca = {'ts': int(ts if ts is not None else time.time()), 'at': int(time.time())}
    with closing(_settings_db()) as db, db:
        db.execute("INSERT INTO settings(k,v) VALUES('cleared',?) "
                   'ON CONFLICT(k) DO UPDATE SET v=excluded.v', (json.dumps(marca),))
    return marca


def clear_watermark():
    with closing(_settings_db()) as db, db:
        db.execute("DELETE FROM settings WHERE k='cleared'")
    return None


# -------------------------------------------------------------------- despacho ----
DISPATCH_DIR = Path.home() / '.local/state/hermes-pixel-hub/dispatch'


def perfil_modelo(agent):
    """Modelo e provedor padrão do perfil, lidos do config.yaml (sem carregar YAML)."""
    if agent not in AGENTS:
        raise ValueError('perfil desconhecido')
    texto = ((PROFILES / agent / 'config.yaml').read_text(errors='replace')
             if (PROFILES / agent / 'config.yaml').is_file() else '')
    modelo = provedor = None
    dentro = False
    for linha in texto.splitlines():
        if linha.startswith('model:'):
            dentro = True
            continue
        if dentro:
            if linha and not linha.startswith(' '):
                break
            chave, _, valor = linha.strip().partition(':')
            if chave == 'default' and not modelo:
                modelo = valor.strip()
            elif chave == 'provider' and not provedor:
                provedor = valor.strip()
    return {'profile': agent, 'model': modelo, 'provider': provedor}


SUGESTOES = []  # Configure explicit (model, provider) alternatives for your installation.


def modelos(agent):
    base = perfil_modelo(agent)
    vistos = {(base['model'], base['provider'])}
    sugestoes = [base] if base['model'] else []
    for modelo, provedor in SUGESTOES:
        if (modelo, provedor) not in vistos:
            sugestoes.append({'model': modelo, 'provider': provedor})
            vistos.add((modelo, provedor))
    return {'profile': agent, 'default': base, 'options': sugestoes}


def dispatch(agent, prompt, timeout=900, model=None, provider=None):
    """Envia uma tarefa a um perfil pela interface do painel.

    Roda `hermes --profile <agent> -z <prompt>` em segundo plano, grava saída em
    arquivo e permite acompanhar por id. Um envio por agente: se já houver um
    em execução, recusa em vez de empilhar processos.
    """
    if agent not in AGENTS:
        raise ValueError('perfil desconhecido')
    texto = (prompt or '').strip()
    if not texto:
        raise ValueError('tarefa vazia')
    if len(texto) > 4000:
        raise ValueError('tarefa longa demais (máximo 4000 caracteres)')
    for item in dispatch_list(100, include_history=True):
        if item['agent'] == agent and item['running']:
            raise ValueError(f'{agent} já está executando uma tarefa do painel')
    binario = os.environ.get('HERMES_BIN') or str(Path.home() / '.local/bin/hermes')
    if not Path(binario).exists():
        raise ValueError('binário do Hermes não encontrado')
    DISPATCH_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    run = uuid.uuid4().hex[:12]
    log = DISPATCH_DIR / f'{run}.log'
    with open(log, 'wb') as saida:
        proc = subprocess.Popen(
            [binario, '--profile', agent, '-z', texto]
            + (['-m', model] if model else []) + (['--provider', provider] if provider else []),
            stdout=saida, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
            start_new_session=True, cwd=str(Path.home()))
    with closing(_settings_db()) as db, db:
        db.execute('INSERT INTO dispatches(run,agent,prompt,started,pid,log,ended,code) '
                   'VALUES(?,?,?,?,?,?,NULL,NULL)',
                   (run, agent, texto[:400], time.time(), proc.pid, str(log)))
    with closing(_settings_db()) as db, db:
        db.execute("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                   (f'dispatch_model:{run}', json.dumps({'model': model, 'provider': provider})))
    return {'run': run, 'agent': agent, 'pid': proc.pid, 'log': str(log)}


def _running(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def dispatch_status(run):
    try:
        with closing(_settings_db()) as db:
            row = db.execute('SELECT run,agent,prompt,started,pid,log,ended,code '
                             'FROM dispatches WHERE run=?', (run,)).fetchone()
    except sqlite3.Error:
        return None
    if not row or row[3] <= presentation_cutoff():
        return None
    run_id, agent, prompt, started, pid, log, ended, code = row
    saida = ''
    try:
        texto = Path(log).read_text(errors='replace')
        saida = texto[-4000:]
    except OSError:
        pass
    vivo = _running(pid)
    if not vivo and ended is None:
        with closing(_settings_db()) as db, db:
            db.execute('UPDATE dispatches SET ended=? WHERE run=?', (int(time.time()), run_id))
        ended = int(time.time())
    return {'run': run_id, 'agent': agent, 'prompt': prompt, 'started': started,
            'running': vivo, 'ended': ended, 'seconds': (ended or int(time.time())) - started,
            'output': saida}


def dispatch_list(limit=20, include_history=False):
    try:
        with closing(_settings_db()) as db:
            rows = db.execute('SELECT run,agent,prompt,started,pid,ended FROM dispatches '
                              'WHERE started > ? ORDER BY started DESC LIMIT ?',
                              (0 if include_history else presentation_cutoff(), max(1, min(100, int(limit))))).fetchall()
    except sqlite3.Error:
        return []
    return [{'run': run, 'agent': agent, 'prompt': prompt, 'started': started,
             'running': _running(pid), 'ended': ended} for run, agent, prompt, started, pid, ended in rows]


def set_failures_watermark(ts=None):
    marca = {'ts': int(ts if ts is not None else time.time()), 'at': int(time.time())}
    with closing(_settings_db()) as db, db:
        db.execute("INSERT INTO settings(k,v) VALUES('cleared_failures',?) "
                   'ON CONFLICT(k) DO UPDATE SET v=excluded.v', (json.dumps(marca),))
    return marca


def failures_watermark():
    try:
        with closing(_settings_db()) as db:
            row = db.execute("SELECT v FROM settings WHERE k='cleared_failures'").fetchone()
        return json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError):
        return None


def clear_failures_watermark():
    with closing(_settings_db()) as db, db:
        db.execute("DELETE FROM settings WHERE k='cleared_failures'")
    return None


def failures_detailed(profile, hours=24, tool=None, limit=200):
    """Lista de falhas com detalhe por ferramenta, para o painel abrir o caso."""
    dados = failures(profile, hours, limit=1000000)
    itens = dados['items']
    marca = failures_watermark()
    if marca and marca.get('ts'):
        itens = [item for item in itens if item['at'] > marca['ts']]
    if tool:
        itens = [item for item in itens if item['tool'] == tool]
    return {'profile': profile, 'hours': hours, 'tool': tool, 'total': len(itens),
            'byTool': sorted(((name, sum(i['tool'] == name for i in itens))
                              for name in {i['tool'] for i in itens}), key=lambda kv: -kv[1]),
            'items': itens[:max(1, min(200, int(limit)))]}