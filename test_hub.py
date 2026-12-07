import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from unittest import TestCase, mock
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import office_events as events
from server import Handler, ThreadingHTTPServer


class HubTest(TestCase):
    def test_events_and_http(self):
        with TemporaryDirectory() as directory, mock.patch.object(events, 'PATH', Path(directory)/'events.db'):
            self.assertEqual(events.snapshot()['events'], [])
            with self.assertRaises(ValueError):
                events.publish('test', 'start', 'turing', 'atlas', 'Canário de despacho')
            for kind in ('dispatch', 'start', 'finish'):
                events.publish('test', kind, 'atlas', 'turing', 'Canário de despacho')
            with ThreadingHTTPServer(('127.0.0.1', 0), Handler) as server:
                thread = Thread(target=server.serve_forever, daemon=True)
                thread.start()
                url = f'http://127.0.0.1:{server.server_port}'
                try:
                    with urlopen(url+'/office/state', timeout=2) as response:
                        rows = json.load(response)['events']
                    self.assertEqual([r['kind'] for r in rows], ['dispatch','start','finish'])
                    self.assertEqual({r['run'] for r in rows}, {'test'})
                    with urlopen(url+'/office', timeout=2) as response:
                        page = response.read()
                    self.assertIn(b'id="scene"', page)          # canvas do mapa
                    self.assertIn(b'office/state', page)        # fonte de eventos
                    self.assertIn(b'prefers-reduced-motion', page)
                    for request, code in [(url+'/README.md',404),(Request(url,headers={'Host':'other'}),421)]:
                        with self.assertRaises(HTTPError) as error:
                            urlopen(request, timeout=2)
                        self.assertEqual(error.exception.code, code)
                finally:
                    server.shutdown()
                    thread.join()


class AnalyticsTest(TestCase):
    def test_latency_percentiles(self):
        spans = [{'at': 0, 'end': d, 'kind': 'tool', 'tool': 'terminal', 'text': 'x'}
                 for d in (1, 2, 3, 4, 100)]
        rows = events.latency(spans)
        self.assertEqual(rows[0]['tool'], 'terminal')
        self.assertEqual(rows[0]['calls'], 5)
        self.assertEqual(rows[0]['p50'], 3)
        self.assertEqual(rows[0]['p95'], 100)

    def test_latency_ignores_non_tool_spans(self):
        spans = [{'at': 0, 'end': 1, 'kind': 'answer', 'tool': '', 'text': 'oi'}]
        self.assertEqual(events.latency(spans), [])

    def test_config_defaults_without_file(self):
        cfg = events.config()
        self.assertEqual(cfg['title'], 'Equipe')
        self.assertIsInstance(cfg['window_hours'], int)
        self.assertEqual(cfg['webhook'], '')

    def test_webhook_rejects_non_http(self):
        self.assertFalse(events.notify_webhook({'x': 1}))

    def test_scan_failures_dedupes_by_timestamp(self):
        def fake(profile, hours=24, limit=20):
            return {'count': 1, 'items': [{'at': 100, 'tool': 'terminal', 'text': 'x'}]}
        with mock.patch.object(events, 'failures', side_effect=fake):
            seen = {}
            self.assertEqual(len(events.scan_failures(seen)), len(events.AGENTS))
            self.assertEqual(events.scan_failures(seen), [])

    def test_approvals_roundtrip(self):
        with TemporaryDirectory() as directory, mock.patch.object(events, 'PATH', Path(directory)/'events.db'):
            novo = events.approvals(write='create', agent='atlas', task='t', question='Liberar?')
            pendentes = [a for a in events.approvals() if a['id'] == novo['id']]
            self.assertEqual(pendentes[0]['status'], 'pending')
            self.assertEqual(events.approvals(write='decide', approval_id=novo['id'], decision='approved')['updated'], 1)
            self.assertEqual([a for a in events.approvals() if a['id'] == novo['id']][0]['status'], 'approved')
            with self.assertRaises(ValueError):
                events.approvals(write='create', agent='ninguem', question='x')
