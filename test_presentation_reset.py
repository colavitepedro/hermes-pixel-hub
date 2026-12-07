"""Presentation reset regression: synthetic databases only, no production writes."""
import json
from contextlib import closing
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.request
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from http.server import ThreadingHTTPServer

import office_events as e
import server

SCRATCH = Path(tempfile.gettempdir())


class PresentationResetTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=SCRATCH)
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for obj, key, value in ((e, 'PATH', self.root/'office.sqlite3'),
                                (e, 'PROFILES', self.root),
                                (server, 'PROFILES', self.root)):
            p = patch.object(obj, key, value)
            p.start()
            self.addCleanup(p.stop)
        self.before = time.time()-10
        profile = self.root/'atlas'
        profile.mkdir()
        with closing(sqlite3.connect(profile/'state.db')) as db, db:
            db.executescript('''
                CREATE TABLE sessions(id TEXT, source TEXT, model TEXT, started_at REAL,
                  last_activity_at REAL, last_activity_description TEXT, message_count INT,
                  tool_call_count INT, hidden INT, ended_at REAL, end_reason TEXT);
                CREATE TABLE messages(id INTEGER PRIMARY KEY, session_id TEXT, role TEXT,
                  tool_name TEXT, tool_calls TEXT, content TEXT, timestamp REAL, finish_reason TEXT);
                CREATE TABLE session_model_usage(model TEXT, billing_provider TEXT, api_call_count INT,
                  input_tokens INT, output_tokens INT, cache_read_tokens INT,
                  actual_cost_usd REAL, estimated_cost_usd REAL, last_seen REAL);
            ''')
            db.execute('INSERT INTO sessions VALUES(?,?,?,?,?,?,5,2,0,NULL,NULL)',
                       ('session-one','cli','test-model',self.before,self.before,'terminal'))
            db.execute('INSERT INTO messages VALUES(1,?,?,?,?,?,?,NULL)',
                       ('session-one','tool','terminal',None,'{"exit_code":1,"error":"old"}',self.before))
            db.execute('INSERT INTO session_model_usage VALUES("test-model","test",7,12345,678,90,1.234567,NULL,?)', (self.before,))
        e.publish('old','dispatch','atlas','turing','Canário de despacho')
        e.approvals(write='create',agent='atlas',question='old question')
        with closing(e._settings_db()) as db, db:
            db.execute('INSERT INTO dispatches VALUES("old","atlas","old prompt",?,99999999,?,NULL,NULL)',
                       (self.before,str(self.root/'missing.log')))
        self.http = ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        thread = threading.Thread(target=self.http.serve_forever,daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.base = f'http://127.0.0.1:{self.http.server_port}'

    def request(self, route, post=None, raw=False):
        req = urllib.request.Request(self.base+route,
              data=json.dumps(post).encode() if post is not None else None,
              headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(req) as r:
            return r.read().decode() if raw else json.load(r)

    def test_all_history_routes_and_usage(self):
        use = self.request('/office/usage?profile=atlas')
        compare = self.request('/office/compare')['rows']
        self.assertTrue(self.request('/office/state')['events'])
        self.assertTrue(self.request('/office/trace?profile=atlas')['steps'])
        result = self.request('/office/reset-presentation', {'ts':1})
        cut = result['presentation_reset']['ts']
        self.assertGreater(cut, self.before)
        self.assertEqual(e.presentation_cutoff(), cut)
        self.assertTrue(result['usage_preserved'])
        self.request('/office/clear', {})
        self.request('/office/restore', {})
        self.request('/office/clear-failures', {})
        self.request('/office/restore-failures', {})
        state = self.request('/office/state')
        self.assertEqual(state['presentation_reset']['ts'],cut)
        self.assertEqual(state['events'],[])
        self.assertEqual(state['live'],[])
        self.assertEqual(self.request('/office/trace?profile=atlas')['steps'],[])
        self.assertEqual(self.request('/office/failures?profile=atlas')['total'],0)
        self.assertEqual(self.request('/office/failures?profile=atlas')['byTool'],[])
        for what,key in [('timeline','spans'),('sessions','sessions'),('failures','items')]:
            self.assertEqual(self.request('/office/insight?profile=atlas&what='+what)[key],[])
        self.assertEqual(self.request('/office/dispatch')['items'],[])
        with self.assertRaises(urllib.error.HTTPError) as exc:
            self.request('/office/dispatch?id=old')
        self.assertEqual(exc.exception.code,404)
        exc.exception.close()
        self.assertEqual(self.request('/office/approvals')['items'],[])
        after = self.request('/office/compare')
        self.assertEqual(after['tree'],[])
        self.assertEqual(after['approvals'],[])
        for old,new in zip(compare,after['rows']):
            for key in ('calls','tokensIn','tokensOut','cacheRead','tools','sessions','cost'):
                self.assertEqual(old[key],new[key],key)
        self.assertEqual(self.request('/office/usage?profile=atlas'),use)
        self.assertIn('eventos de despacho: **0**',self.request('/office/digest',raw=True))
        self.assertIsNone(server.activity('atlas'))
        # Same session can keep working: old messages stay hidden; fresh ones appear.
        now = time.time()
        with closing(sqlite3.connect(self.root/'atlas/state.db')) as db, db:
            db.execute('UPDATE sessions SET last_activity_at=?',(now,))
            db.execute('INSERT INTO messages VALUES(2,?,?,?,?,?,?,NULL)',
                       ('session-one','tool','terminal',None,'{"exit_code":1,"error":"new"}',now))
        e.publish('new','dispatch','atlas','turing','Canário de despacho')
        e.approvals(write='create',agent='atlas',question='new question')
        with closing(e._settings_db()) as db, db:
            db.execute('INSERT INTO dispatches VALUES("new","atlas","new prompt",?,99999999,?,1,0)',
                       (now,str(self.root/'missing.log')))
        self.assertEqual(len(self.request('/office/state')['events']),1)
        self.assertEqual(len(e.trace('atlas')),1)
        self.assertEqual(len(e.timeline('atlas')),1)
        self.assertEqual(e.failures('atlas')['count'],1)
        self.assertEqual(len(e.active_sessions('atlas')),1)
        self.assertEqual(len(e.live_activity()),1)
        self.assertEqual(len(e.approvals()),1)
        self.assertEqual(len(e.dispatch_list()),1)
        self.assertEqual(e.dispatch_status('new')['prompt'],'new prompt')
        self.assertEqual(len(e.dispatch_list(include_history=True)),2)
        with closing(sqlite3.connect(self.root/'atlas/state.db')) as db, db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM messages').fetchone()[0],2)
        self.assertEqual(self.request('/office/usage?profile=atlas'),use)

    def test_equal_timestamp_and_hidden_dispatch_still_busy(self):
        mark = e.reset_presentation()['presentation_reset']
        cut = mark['ts']
        with closing(e._settings_db()) as db, db:
            db.execute('UPDATE events SET ts=?', (cut,))
        with closing(sqlite3.connect(self.root/'atlas/state.db')) as db, db:
            db.execute('UPDATE messages SET timestamp=?', (cut,))
        self.assertEqual(e.snapshot()['events'], [])
        self.assertEqual(e.trace('atlas'), [])
        self.assertEqual(e.timeline('atlas'), [])
        self.assertEqual(e.failures('atlas')['count'], 0)
        with patch.object(e, '_running', return_value=True):
            with self.assertRaisesRegex(ValueError, 'já está executando'):
                e.dispatch('atlas', 'must not spawn')
        # Repeated resets cannot move the global boundary backwards.
        with patch.object(e.time, 'time', return_value=cut-1):
            self.assertEqual(e.reset_presentation()['presentation_reset']['ts'], cut)

    def test_fresh_state_and_persisted_boundary(self):
        with patch.object(e, 'PATH', self.root/'fresh'/'office.sqlite3'):
            self.assertEqual(e.snapshot()['events'], [])
            self.assertIsNone(e.presentation_reset())
            mark = e.reset_presentation()['presentation_reset']
            # A separate SQLite connection and a new HTTP server see the same mark.
            with closing(sqlite3.connect(e.PATH)) as db:
                saved = json.loads(db.execute("SELECT v FROM settings WHERE k='presentation_reset'").fetchone()[0])
            self.assertEqual(saved, mark)
            with ThreadingHTTPServer(('127.0.0.1', 0), server.Handler) as second:
                thread = threading.Thread(target=second.serve_forever, daemon=True)
                thread.start()
                try:
                    with urllib.request.urlopen(f'http://127.0.0.1:{second.server_port}/office/state') as response:
                        self.assertEqual(json.load(response)['presentation_reset'], mark)
                finally:
                    second.shutdown()
                    thread.join()

    def test_model_defaults_and_invalid_query(self):
        (self.root/'atlas'/'config.yaml').write_text('model:\n  default: example-model\n  provider: example-provider\n')
        data = self.request('/office/models?profile=atlas')
        self.assertEqual(data['default']['model'], 'example-model')
        self.assertEqual(data['default']['provider'], 'example-provider')
        self.assertEqual(len(data['options']), 1)
        self.assertEqual(self.request('/office/dispatch?n=invalid')['items'][0]['run'], 'old')
        self.assertEqual(self.request('/office/compare?hours=invalid')['hours'], 24)

    def test_activity_reader_receipt_boundary(self):
        reader = SimpleNamespace(_lock=threading.Lock(),
            _rows={('atlas','token'):SimpleNamespace(updated=time.monotonic()-10)})
        reader.snapshot=lambda: {'version':1,'sessions':[{'profile':'atlas','session':'token','activity':'working'}]}
        e.reset_presentation()
        self.assertEqual(e.presentation_activity(reader)['sessions'],[])
        reader._rows[('atlas','token')].updated=time.monotonic()
        self.assertEqual(len(e.presentation_activity(reader)['sessions']),1)


if __name__ == '__main__':
    unittest.main()