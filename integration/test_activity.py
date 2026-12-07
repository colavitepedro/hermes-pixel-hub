import json
from pathlib import Path
import socket
import tempfile
import time
import unittest

from integration.activity_reader import ActivityReader, _decode
from integration.pixel_hub_activity import _aliases, _observer


def wait_snapshot(reader, predicate, seconds=3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        snapshot = reader.snapshot()
        if predicate(snapshot['sessions']):
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f'activity snapshot did not converge: {reader.snapshot()}')


class ActivityTests(unittest.TestCase):
    def test_allowlist_scope_and_fail_open(self):
        home = '/demo/one'
        active = home
        packets = []
        hook = _observer('tool_start', {home: 'demo'}, lambda: active, packets.append, b'key')
        payload = dict(session_id='private-session', tool_call_id='private-call',
                       args={'command': 'secret', 'path': '/private'}, result='private-output',
                       platform='private-channel', user_message='private-prompt', task_id='private-task')
        self.assertIsNone(hook(tool_name='mcp_secret_name', **payload))
        packet, = packets
        self.assertEqual(json.loads(packet)[-1], 'tool')
        self.assertNotIn(b'private', packet)
        self.assertNotIn(b'secret', packet)
        self.assertEqual(set(json.loads(packet)[:2]), {'tool_start', 'demo'})
        active = '/wrong/one'
        hook(tool_name='terminal', profile='demo', profile_home=home, **payload)
        self.assertEqual(len(packets), 1)
        bad = _observer('start', {home: 'demo'}, lambda: home,
                        lambda _: (_ for _ in ()).throw(BlockingIOError()), b'key')
        self.assertIsNone(bad(**payload))
        active = home
        missing = dict(payload, session_id=None)
        hook(tool_name='terminal', **missing)
        self.assertEqual(len(packets), 1)

    def test_config_and_wire_validation(self):
        self.assertEqual(_aliases('{"/demo/a":"a"}'), {'/demo/a': 'a'})
        for invalid in ('{"/demo/a":"a","/demo/b":"a"}', '{"/demo/a":"a","/demo/a":"b"}',
                        '{"relative":"a"}', '{"/demo/../data":"a"}', '[{"/demo/a":"a"}]'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _aliases(invalid)
        token = 'f' * 32
        for packet in (["start", "unknown", token], ["start", "a", "raw"],
                       ["start", "a", token, "extra"], ["tool_start", "a", token, token, "bad"]):
            self.assertIsNone(_decode(json.dumps(packet).encode(), {'a'}))
        self.assertIsNone(_decode(b'\xff', {'a'}))
        self.assertIsNone(_decode(b'x' * 257, {'a'}))

    def test_socket_correlation_capacity_ttl_and_close(self):
        with tempfile.TemporaryDirectory(prefix='ph-') as tmp:
            path = Path(tmp) / 'a.sock'
            with ActivityReader(path, profiles={'a', 'b'}, ttl_seconds=0.5, max_sessions=2) as reader:
                with self.assertRaises(OSError):
                    ActivityReader(path, profiles={'a'})
                with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as client:
                    def emit(event, profile, session, *tool):
                        client.sendto(json.dumps([event, profile, session, *tool]).encode(), str(path))

                    shared, other, call1, call2 = [hex(i)[2:] * 32 for i in range(1, 5)]
                    emit('tool_start', 'a', shared, call1, 'reading')
                    emit('tool_start', 'a', shared, call2, 'terminal')
                    emit('start', 'b', shared)
                    emit('tool_end', 'a', shared, call1)
                    view = wait_snapshot(reader, lambda rows: len(rows) == 2 and rows[0]['profile'] == 'a')
                    self.assertEqual(view['sessions'][0]['activity'], 'terminal')
                    view['sessions'].clear()
                    self.assertEqual(len(reader.snapshot()['sessions']), 2)
                    emit('idle', 'a', shared)
                    emit('tool_end', 'a', shared, call2)
                    wait_snapshot(reader, lambda rows: rows and rows[0]['activity'] == 'idle')
                    emit('start', 'a', other)
                    view = wait_snapshot(reader, lambda rows: rows and rows[0]['session'] == other)
                    self.assertEqual([r['profile'] for r in view['sessions']], ['a', 'a'])
                    emit('close', 'a', other)
                    wait_snapshot(reader, lambda rows: len(rows) == 1 and rows[0]['session'] == shared)
                    wait_snapshot(reader, lambda rows: not rows)
            self.assertFalse(path.exists())
