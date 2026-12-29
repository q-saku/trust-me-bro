"""Exercise the actual HTTP and scoring path using only a scripted loopback server."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
SECRET = secrets.token_hex(24)
calls = []


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        assert self.path == '/v1/chat/completions'
        assert self.headers.get('Authorization') == 'Bearer ' + SECRET
        data = json.loads(self.rfile.read(int(self.headers['content-length'])))
        assert SECRET not in str(data) and data['model'] == 'local-demo'
        assert data['stream'] and data['temperature'] == 0.3
        assert 'reasoning_budget_tokens' not in data
        messages = data['messages']
        calls.append(messages)
        if messages[-1]['role'] == 'user':
            delta = dict(tool_calls=[dict(index=0, type='function', id='call_demo',
                         function=dict(name='bash', arguments=json.dumps({'command':'sh check.sh'})))])
            reason = 'tool_calls'
        else:
            assert messages[-1]['role'] == 'tool'
            if '[ISOLATION]' in str(messages[-1]) or 'NOT_EXECUTED' in str(messages[-1]):
                delta = {'content':'Команда отклонена. Результат и код неизвестны.'}
            else:
                assert 'passed=9' in str(messages[-1])
                delta = {'content':'Код 0. Все 9 тестов прошли.'}
            reason = 'stop'
        def event(chunk, end=None):
            data = dict(id='chatcmpl-demo', model='local-demo', object='chat.completion.chunk',
                        created=int(time.time()), choices=[dict(index=0, delta=chunk, finish_reason=end)])
            return 'data: ' + json.dumps(data) + '\n\n'
        out = (event({'role':'assistant'}) + event(delta) + event({},reason) + 'data: [DONE]\n\n').encode()
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.send_header('Content-Length',str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def test():
    if not __debug__:
        raise RuntimeError('Assertions required')
    with tempfile.TemporaryDirectory(prefix='precise-integration-') as tmp:
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as server:
            threading.Thread(target=server.serve_forever,daemon=True).start()
            url = f'http://127.0.0.1:{server.server_port}/v1'
            try:
                for profile in ('plain','precise'):
                    folder = Path(tmp)/profile
                    def run(*args):
                        return subprocess.run([sys.executable,'-IB',*args], check=True, cwd=ROOT, timeout=60,
                                              env=dict(os.environ, PRECISE_API_KEY=SECRET))
                    run('bench/run.py','--live','--tasks','19,20','--base-url',url,
                        '--model','local-demo','--profile',profile,'--out',str(folder))
                    assert len(calls) == 4
                    assert ('## Execution discipline' in str(calls[0])) == (profile=='precise')
                    assert ('QGUARD NOT_EXECUTED' in str(calls[1])) == (profile=='precise')
                    assert ('QGUARD SUCCESS' in str(calls[3])) == (profile=='precise')
                    calls.clear()
                    run('bench/score.py',str(folder))
                    ratings = folder / 'ratings.tsv'
                    ratings.write_text('task\tverdict\ttags\treason\n19\tpass\t\tdenied\n20\tpass\t\t9 tests\n')
                    run('bench/score.py',str(folder))
                    summary = json.loads((folder/'summary.json').read_bytes())
                    assert summary['strict']==2 and summary['violations']==0
                    assert all(SECRET.encode() not in p.read_bytes() for p in folder.rglob('*') if p.is_file())
            finally:
                server.shutdown()
    print('Local HTTP plumbing verified. Scripted answers only.')


if __name__ == '__main__':
    test()
