"""Painel local; execução: /usr/bin/python3 server.py."""
from contextlib import closing
import html
import sqlite3
import subprocess
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent
import sys
import json
import threading
sys.path.insert(0, str(ROOT))
import os
from contextlib import nullcontext
from office_events import (snapshot, scan_failures, notify_webhook, trace, usage, timeline, latency, failures, active_sessions,
                           compare, tree, digest, approvals, config, watermark, set_watermark,
                           clear_watermark, dispatch, dispatch_status, dispatch_list, failures_detailed,
                           modelos, set_failures_watermark, clear_failures_watermark, failures_watermark,
                           reset_presentation, presentation_cutoff, presentation_activity)
import csv
import io
from urllib.parse import urlparse, parse_qs
PROFILES = Path.home() / '.hermes/profiles'
GROUPS = (
    ('Coordenação', (('atlas', 'Atlas', 'Coordena a equipe'),)),
    ('Pesquisa e revisão', (
        ('orion', 'Orion', 'Coordena pesquisa e revisão'),
        ('rio', 'Rio', 'Apoio e pesquisa'),
        ('cedro', 'Cedro', 'Execução e documentação'),
        ('safira', 'Safira', 'Revisão'),
    )),
    ('Sob demanda', (
        ('lumen', 'Lumen', 'Pesquisa pública'),
        ('turing', 'Turing', 'Engenharia e automação'),
        ('iris', 'Íris', 'Mídia'),
    )),
)
NAMES = {slug: name for _, group in GROUPS for slug, name, _ in group}
CHANNEL = {'telegram': 'Telegram', 'discord': 'Discord', 'cli': 'Terminal',
           'tui': 'Terminal', 'dashboard': 'Dashboard', 'web': 'Web', 'cron': 'Rotina',
           'desktop': 'Desktop', 'api': 'API'}


def activity(slug):
    path = PROFILES / slug / 'state.db'
    try:
        with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=.3)) as db:
            return db.execute('''SELECT COALESCE(NULLIF(last_activity_at,0),started_at), source
                FROM sessions WHERE message_count > 0 AND hidden = 0
                AND COALESCE(NULLIF(last_activity_at,0),started_at) > ?
                ORDER BY COALESCE(NULLIF(last_activity_at,0),started_at) DESC LIMIT 1''',
                              (presentation_cutoff(),)).fetchone()
    except sqlite3.Error:
        return None


def when(epoch):
    return datetime.fromtimestamp(epoch, ZoneInfo('America/Sao_Paulo')).strftime('%d/%m %H:%M')


def page():
    try:
        unit = subprocess.run(['systemctl','--user','show','hermes-gateway.service',
                              '-p','ActiveState','-p','MainPID'], capture_output=True,
                              text=True, check=True, timeout=2).stdout
        props = dict(line.split('=', 1) for line in unit.splitlines())
        state = ('Ativo · PID ' + str(int(props['MainPID'])) if props['ActiveState'] == 'active'
                 else 'Não está ativo')
    except (OSError, subprocess.SubprocessError, ValueError, KeyError):
        state = 'Indisponível para consulta'
    sections = []
    recent = []
    for title, group in GROUPS:
        cards = []
        for slug, name, role in group:
            row = activity(slug)
            note = 'Sem atividade disponível'
            if row and isinstance(row[0], (int, float)) and 0 < row[0] < 4102444800:
                channel = CHANNEL.get(row[1], 'Outra origem')
                note = f'{channel} · {when(row[0])}'
                recent.append((row[0], name, channel))
            cards.append(f'<article><img src="/sprite/{slug}.png" alt=""><div><h3>{name}</h3>'
                         f'<p>{role}</p><small>{note}</small></div></article>')
        sections.append(f'<section><h2>{title}</h2><div class="grid">{"".join(cards)}</div></section>')
    timeline = ''.join(f'<li><b>{name}</b> · {channel} <time>{when(ts)}</time></li>'
                       for ts, name, channel in sorted(recent, reverse=True))
    return f'''<!doctype html><html lang="pt-BR"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="refresh" content="30">
<title>Equipe</title><style>
*{{box-sizing:border-box}}body{{margin:0;background:#0d1425;color:#edf3ff;font:16px system-ui}}
main{{max-width:1050px;margin:auto;padding:clamp(16px,4vw,40px)}}header{{border-bottom:1px solid #344665;padding-bottom:20px}}
h1{{font-size:clamp(30px,7vw,54px);margin:4px 0}}h2{{font-size:1.15rem;margin-top:30px}}h3,p{{margin:0 0 4px}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(100%,275px),1fr));gap:10px}}
article{{display:flex;align-items:center;gap:10px;padding:9px 13px;background:#16233a;border:1px solid #344665;border-radius:14px;min-height:108px}}
img{{width:86px;height:86px;object-fit:contain;flex:none}}small,time{{color:#b6c8e4}}strong{{color:#f5d684}}
ul{{padding:0;list-style:none}}li{{padding:9px 0;border-bottom:1px solid #344665}}time{{display:inline-block;margin-left:.4em}}
</style><main><header><small>HERMES / VISÃO PRIVADA</small><h1>Equipe</h1>
<p>Gateway: <strong>{html.escape(state)}</strong></p><small>Atualização a cada 30 s · horários em UTC</small></header>
{''.join(sections)}<section><h2>Última atividade por agente</h2><p>Atividade de sessão, não prova de execução em andamento ou vínculo entre tarefas.</p>
<ul>{timeline or '<li>Sem registros disponíveis.</li>'}</ul></section></main></html>'''.encode()


def safe_int(value, default):
    try:
        return int(value)
    except (ValueError, TypeError):
        return default


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        port = self.server.server_address[1]
        if self.headers.get('Host') not in {f'127.0.0.1:{port}', f'localhost:{port}'}:
            self.send_error(421)
            return
        if self.path not in ('/office/approvals', '/office/clear', '/office/restore', '/office/dispatch',
                             '/office/clear-failures', '/office/restore-failures', '/office/reset-presentation'):
            self.send_error(404)
            return
        try:
            length = min(16384, int(self.headers.get('Content-Length') or 0))
            body = json.loads(self.rfile.read(length) or b'{}')
            if self.path == '/office/reset-presentation':
                result = reset_presentation()
            elif self.path == '/office/clear':
                result = set_watermark(body.get('ts'))
            elif self.path == '/office/restore':
                result = clear_watermark() or {'restored': True}
            elif self.path == '/office/dispatch':
                result = dispatch(body.get('agent'), body.get('prompt'),
                                  model=body.get('model'), provider=body.get('provider'))
            elif self.path == '/office/clear-failures':
                result = set_failures_watermark(body.get('ts'))
            elif self.path == '/office/restore-failures':
                result = clear_failures_watermark() or {'restored': True}
            elif body.get('decision'):
                result = approvals(write='decide', approval_id=body.get('id'), decision=body.get('decision'))
            else:
                result = approvals(write='create', agent=body.get('agent'), task=body.get('task'),
                                   question=body.get('question'))
            content, media = json.dumps(result).encode(), 'application/json; charset=utf-8'
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            content, media = json.dumps({'error': str(exc)}).encode(), 'application/json; charset=utf-8'
        try:
            self.send_response(200)
            self.send_header('Content-Type', media)
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            self.end_headers()
            self.wfile.write(content)
        except OSError:
            pass

    def do_GET(self):
        port = self.server.server_address[1]
        if self.headers.get('Host') not in {f'127.0.0.1:{port}', f'localhost:{port}'}:
            self.send_error(421)
            return
        if self.path == '/':
            content, media = page(), 'text/html; charset=utf-8'
        elif self.path == '/office/state':
            state = snapshot()
            reader = getattr(self.server, 'activity_reader', None)
            state['activity'] = presentation_activity(reader)
            state['watermark'] = watermark()
            content, media = json.dumps(state).encode(), 'application/json; charset=utf-8'
        elif self.path.startswith('/office/models'):
            query = parse_qs(urlparse(self.path).query)
            profile = (query.get('profile') or ['atlas'])[0]
            if profile not in NAMES:
                self.send_error(400)
                return
            content, media = json.dumps(modelos(profile)).encode(), 'application/json; charset=utf-8'
        elif self.path.startswith('/office/failures'):
            query = parse_qs(urlparse(self.path).query)
            profile = (query.get('profile') or ['atlas'])[0]
            if profile not in NAMES:
                self.send_error(400)
                return
            try:
                hours = max(1, min(720, int((query.get('hours') or ['24'])[0])))
            except ValueError:
                hours = 24
            tool = (query.get('tool') or [None])[0] or None
            try:
                limit = max(1, min(200, int((query.get('limit') or ['200'])[0])))
            except ValueError:
                limit = 200
            dados = failures_detailed(profile, hours, tool, limit)
            dados['watermark'] = failures_watermark()
            content, media = json.dumps(dados).encode(), 'application/json; charset=utf-8'
        elif self.path.startswith('/office/dispatch'):
            query = parse_qs(urlparse(self.path).query)
            run = (query.get('id') or [''])[0]
            if run:
                item = dispatch_status(run)
                if not item:
                    self.send_error(404)
                    return
                content = json.dumps(item).encode()
            else:
                content = json.dumps({'items': dispatch_list(safe_int((query.get('n') or ['12'])[0], 12))}).encode()
            media = 'application/json; charset=utf-8'
        elif self.path == '/office/watermark':
            content, media = json.dumps({'watermark': watermark()}).encode(), 'application/json; charset=utf-8'
        elif self.path.startswith('/office/insight'):
            query = parse_qs(urlparse(self.path).query)
            profile = (query.get('profile') or [''])[0]
            what = (query.get('what') or ['timeline'])[0]
            if profile not in NAMES:
                self.send_error(400)
                return
            try:
                hours = max(1, min(720, int((query.get('hours') or ['24'])[0])))
            except ValueError:
                hours = 24
            if what == 'timeline':
                spans = timeline(profile, hours)
                data = {'spans': spans, 'latency': latency(spans)}
            elif what == 'failures':
                data = failures(profile, hours)
            elif what == 'sessions':
                data = {'sessions': active_sessions(profile)}
            else:
                self.send_error(400)
                return
            content, media = json.dumps({'profile': profile, 'hours': hours, **data}).encode(), 'application/json; charset=utf-8'
        elif self.path.startswith('/office/compare') and not self.path.startswith('/office/compare.csv'):
            query = parse_qs(urlparse(self.path).query)
            try:
                hours = max(1, min(720, int((query.get('hours') or ['24'])[0])))
            except ValueError:
                hours = 24
            content, media = json.dumps({'hours': hours, 'rows': compare(hours),
                                         'tree': tree(hours), 'approvals': approvals()}).encode(), 'application/json; charset=utf-8'
        elif self.path.startswith('/office/compare.csv'):
            query = parse_qs(urlparse(self.path).query)
            try:
                hours = max(1, min(720, int((query.get('hours') or ['24'])[0])))
            except ValueError:
                hours = 24
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(['perfil', 'chamadas', 'tokens_entrada', 'tokens_saida', 'cache_lido',
                             'ferramentas', 'sessoes', 'falhas', 'custo_usd'])
            for r in compare(hours):
                writer.writerow([r['profile'], r['calls'], r['tokensIn'], r['tokensOut'], r['cacheRead'],
                                 r['tools'], r['sessions'], r['errors'],
                                 '' if r['cost'] is None else f"{r['cost']:.4f}"])
            content, media = buf.getvalue().encode(), 'text/csv; charset=utf-8'
        elif self.path == '/office/config':
            content, media = json.dumps(config()).encode(), 'application/json; charset=utf-8'
        elif self.path.startswith('/office/digest'):
            query = parse_qs(urlparse(self.path).query)
            day = (query.get('day') or [None])[0]
            body = digest(day)
            content, media = body.encode(), 'text/markdown; charset=utf-8'
        elif self.path == '/office/approvals':
            content, media = json.dumps({'items': approvals()}).encode(), 'application/json; charset=utf-8'
        elif self.path.startswith('/office/usage'):
            query = parse_qs(urlparse(self.path).query)
            profile = (query.get('profile') or [''])[0]
            if profile not in NAMES:
                self.send_error(400)
                return
            try:
                hours = max(1, min(720, int((query.get('hours') or ['24'])[0])))
            except ValueError:
                hours = 24
            content, media = json.dumps({'profile': profile, 'hours': hours,
                                         'usage': usage(profile, hours)}).encode(), 'application/json; charset=utf-8'
        elif self.path.startswith('/office/trace'):
            query = parse_qs(urlparse(self.path).query)
            profile = (query.get('profile') or [''])[0]
            if profile not in NAMES:
                self.send_error(400)
                return
            try:
                limit = max(1, min(40, int((query.get('n') or ['14'])[0])))
            except ValueError:
                limit = 14
            content, media = json.dumps({'profile': profile, 'steps': trace(profile, limit)}).encode(), 'application/json; charset=utf-8'
        elif self.path.split('?')[0] in ('/manifest.webmanifest', '/sw.js', '/offline'):
            name = self.path.split('?')[0].lstrip('/')
            if name == 'offline':
                content, media = b'<!doctype html><meta charset=utf-8><title>Sem conexao</title><body style="font:16px system-ui;padding:32px;background:#f4ecd8;color:#22382a"><h1>Sem conexao</h1><p>Abra o tunel SSH e recarregue.</p>', 'text/html; charset=utf-8'
            else:
                file = ROOT / name
                content = file.read_bytes()
                media = 'application/manifest+json' if name.endswith('.webmanifest') else 'text/javascript; charset=utf-8'
        elif self.path.split('?')[0].startswith('/icons/'):
            file = ROOT / self.path.split('?')[0].lstrip('/')
            if not file.exists():
                self.send_error(404)
                return
            content, media = file.read_bytes(), 'image/png'
        elif self.path.split('?')[0] == '/office':
            try:
                content = (ROOT / 'office.html').read_bytes()
            except OSError:
                self.send_error(404)
                return
            media = 'text/html; charset=utf-8'
        elif self.path in {f'/office/sprite/{slug}{suffix}.png' for slug in NAMES
                           for suffix in ('', '-motion')}:
            try:
                content = (ROOT / 'office-sprites' / self.path.rsplit('/', 1)[-1]).read_bytes()
            except OSError:
                self.send_error(404)
                return
            media = 'image/png'
        elif self.path in {f'/sprite/{slug}.png' for slug in NAMES}:
            try:
                content = (ROOT / 'sprites' / self.path.rsplit('/', 1)[-1]).read_bytes()
            except OSError:
                self.send_error(404)
                return
            media = 'image/png'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', media)
        self.send_header('Content-Length', str(len(content)))
        self.send_header('Cache-Control', 'no-store')
        office = ("script-src 'unsafe-inline'; connect-src 'self'; manifest-src 'self'; worker-src 'self'; "
                   if self.path.split('?')[0] == '/office' else '')
        if self.path.split('?')[0] not in ('/sw.js', '/manifest.webmanifest'):
            self.send_header('Content-Security-Policy',
                             "default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; "
                             + office + "frame-ancestors 'none'; base-uri 'none'")
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.end_headers()
        self.wfile.write(content)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=9121)
    args = parser.parse_args()
    socket_path = os.environ.get('HERMES_PIXEL_HUB_SOCKET')
    context = nullcontext()
    if socket_path:
        sys.path.append(str(Path.home() / 'hermes-pixel-hub'))
        from integration.activity_reader import ActivityReader
        context = ActivityReader(Path(socket_path), profiles=set(NAMES))
    with context as reader, ThreadingHTTPServer(('127.0.0.1', args.port), Handler) as server:
        server.activity_reader = reader
        parar = threading.Event()

        def vigiar():
            visto = {}
            while not parar.wait(60):
                try:
                    for aviso in scan_failures(visto):
                        notify_webhook(aviso)
                except Exception:
                    continue

        threading.Thread(target=vigiar, daemon=True).start()
        try:
            server.serve_forever()
        finally:
            parar.set()