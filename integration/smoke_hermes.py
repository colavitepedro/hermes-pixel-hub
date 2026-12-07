"""Opt-in offline smoke test using the installed Hermes Python and plugin dispatcher."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from integration.activity_reader import ActivityReader
from integration.test_activity import wait_snapshot


def exercise():
    from agent.secret_scope import reset_multiplex_context, set_multiplex_context
    from hermes_cli.lifecycle import finalize_session, invoke_hook
    from hermes_constants import reset_hermes_home_override, set_hermes_home_override
    from model_tools import handle_function_call

    home = Path(os.environ['HERMES_HOME'])
    with ActivityReader(os.environ['HERMES_PIXEL_HUB_SOCKET'], profiles={'demo'}) as reader:
        invoke_hook('on_session_start', session_id='synthetic-cli-id', model='discard-me')
        wait_snapshot(reader, lambda rows: len(rows) == 1 and rows[0]['activity'] == 'working')
        finalize_session(session_id='synthetic-cli-id')
        wait_snapshot(reader, lambda rows: not rows)
        multiplex = set_multiplex_context(True)
        try:
            # Unscoped multiplex may still load the launch profile's plugin; it must not emit.
            invoke_hook('on_session_start', session_id='unscoped-ignored')
            scope = set_hermes_home_override(home)
            try:
                session = 'synthetic-session-id'
                ids = dict(session_id=session, tool_call_id='synthetic-call-id')
                fixture = home / 'fixture.txt'
                fixture.write_text('synthetic-private-fixture\n')
                # Show the in-flight pre-tool animation via the real dispatcher, then let
                # Hermes execute a harmless built-in tool and emit its real post-tool hook.
                assert invoke_hook('pre_tool_call', tool_name='read_file',
                                   args={'path': str(fixture)}, **ids) == []
                view = wait_snapshot(reader, lambda rows: rows and rows[0]['activity'] == 'reading')
                assert len(view['sessions']) == 1 and view['sessions'][0]['profile'] == 'demo'
                assert 'synthetic' not in json.dumps(view) and str(home) not in json.dumps(view)
                result = handle_function_call('read_file', {'path': str(fixture)},
                                              skip_pre_tool_call_hook=True, session_id=session,
                                              tool_call_id=ids['tool_call_id'])
                assert 'synthetic-private-fixture' in result
                wait_snapshot(reader, lambda rows: rows and rows[0]['activity'] == 'working')
                invoke_hook('on_session_end', session_id=session, completed=True)
                wait_snapshot(reader, lambda rows: rows and rows[0]['activity'] == 'idle')
                finalize_session(session_id=session)
                wait_snapshot(reader, lambda rows: not rows)
            finally:
                reset_hermes_home_override(scope)
        finally:
            reset_multiplex_context(multiplex)
    print('Hermes dispatcher: standalone and scoped multiplex delivered; unscoped multiplex dropped; read_file pre/post, idle, and finalize verified')


def main():
    scratch = Path(os.environ['TMPDIR']).resolve(strict=True)
    repo = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(dir=scratch, prefix='ph-') as tmp:
        root = Path(tmp)
        home = root / 'hermes'
        installed = home / 'plugins' / 'pixel_hub_activity'
        shutil.copytree(repo / 'integration' / installed.name, installed, ignore=shutil.ignore_patterns('__pycache__'))
        (home / 'config.yaml').write_text('plugins:\n  enabled: [pixel_hub_activity]\n')
        env = {
            'HOME': tmp, 'HERMES_HOME': str(home), 'TMPDIR': tmp,
            'PATH': '/usr/bin:/bin', 'PYTHONPATH': str(repo), 'PYTHONDONTWRITEBYTECODE': '1',
            'HERMES_PIXEL_HUB_SOCKET': str(root / 'a.sock'),
            'HERMES_PIXEL_HUB_PROFILES': json.dumps({str(home): 'demo'}),
            'HERMES_PIXEL_HUB_STANDALONE_HOME': str(home),
        }
        subprocess.run([sys.executable, '-B', '-m', 'integration.smoke_hermes', '--exercise'],
                       env=env, cwd=tmp, check=True, timeout=45)


if __name__ == '__main__':
    if sys.argv[1:] == ['--exercise']:
        # The internal child mode is only for the isolated environment prepared above.
        base = Path(os.environ['TMPDIR']).resolve(strict=True)
        if Path(os.environ['HOME']) != base or Path(os.environ['HERMES_HOME']) != base / 'hermes':
            raise SystemExit('refusing to exercise outside disposable Hermes home')
        exercise()
    else:
        main()
