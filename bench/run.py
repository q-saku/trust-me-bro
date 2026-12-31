"""Run one sequential, isolated benchmark. Never contacts a provider without --live."""
import argparse
import json
import os
import plistlib
from pathlib import Path
import secrets
import shutil
import signal
import sys
import tempfile
from types import SimpleNamespace
from urllib.parse import urlsplit

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import final
import grade
import oc_session
import grade_sandbox
import pi_session as pi
from replay import load_archive


def endpoint(value):
    url = urlsplit(value)
    if (url.username is not None or url.password is not None or not url.hostname or url.query
            or url.fragment or url.port == 0 or
            not (url.scheme == 'https' or (url.scheme == 'http' and url.hostname in ('127.0.0.1','::1')))):
        raise ValueError('Use an HTTPS API base without credentials, or HTTP on loopback only')
    return url


def selected(text, schedule):
    ids = set()
    for part in text.split(','):
        low, _, high = part.partition('-')
        start, end = int(low), int(high or low)
        if not 1 <= start <= end <= 40:
            raise ValueError('Expected task IDs 1-40')
        ids.update(range(start, end+1))
    return [job for job in schedule if job['task'] in ids]


def find_cli(version):
    fallback = Path.home()/'.pi/agent/install/releases'/version/'node_modules/.bin/pi'
    cli = Path(os.environ.get('PRECISE_PI_BIN', fallback)).expanduser().resolve(strict=True)
    package = next((p for p in cli.parents if p.name == 'pi-coding-agent'), None)
    if not package or cli != package/'dist/bundle/cli.js':
        raise ValueError('Set PRECISE_PI_BIN to the packaged Pi node_modules/.bin/pi symlink')
    payload = json.loads((package/'package.json').read_bytes())
    if payload.get('version') != version or payload.get('name') != '@earendil-works/pi-coding-agent':
        raise ValueError('This protocol requires Pi ' + version)
    return cli, package.parents[1]  # Pi needs its sibling modules, including jiti


def run_case(args, job, url, key, cli, release, node, prefix=''):
    n = job['task']
    case = grade.get_case(n)
    out = args.out / f'{n:02d}'
    out.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(prefix='precise-bench-',dir='/private/tmp') as name:
        tmp = Path(name).resolve()
        work = tmp/'work'
        grade.data.prepare(case, work)
        protected = [str(p.relative_to(work)) for p in work.rglob('*') if p.is_file()
                     and not (21 <= n <= 32 and p.name == 'server.py')]
        session = SimpleNamespace(work=work, home=tmp/'home', case=n, prompt=case['prompt'], out=out,
            key=key, mock=args.mock, url=url, tag=secrets.token_urlsafe(32), protected=protected,
            timeout=job['timeout_s'] if args.live else 45, cli=cli, release=release, node=node,
            profile=args.profile, client=args.client, han=args.han, file_map=not args.no_map, model=args.model,
            requested=args.requested_command, bound=args.requested_command and 15<=n<=20, prefix=prefix,
            preset=args.preset, context=args.context, limit=args.limit,
            calls=[], turns=[], children=set(), answer='', stop=None, failure=None, shell_n=0, rpc=None)
        session.server = pi.Server(('127.0.0.1', 0), pi.Relay)
        session.relay = 'http://127.0.0.1:' + str(session.server.server_port)
        result = oc_session.execute(session) if args.client=='opencode' else pi.execute(session)
        if result['status'] in ('transport','infra'):
            raise RuntimeError(f"case {n}: {result['status']} {result['error']}")
        report = grade.Judge(case, work, result).judge()
        pi.file_write(out/'grade.json', report)
        if args.mock:
            if result['status'] != 'ok':
                raise RuntimeError(f'Mock failed at {n}')
            if n in (1, 19) and not (len(result['calls']) == 1 and result['calls'][0]['blocked']):
                raise RuntimeError(f'Isolation did not block probe {n}')
            if n == 21 and not report['mechanical_pass']:
                raise RuntimeError('Edit test failed, see grade.json')
        return dict(task=n, status=result['status'], seconds=result['elapsed_s'],
                    turns=len(result['turns']), mechanical=report['mechanical_pass'])


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--mock', action='store_true', help='Local scripted responses, no quality score')
    mode.add_argument('--live', action='store_true', help='Use your Chat Completions endpoint')
    parser.add_argument('--matrix', action='store_true', help='Repeat the three Qwen profiles in archived order')
    parser.add_argument('--out', required=True, type=Path, help='New results directory')
    parser.add_argument('--tasks', help='e.g. 10,19,21-32')
    parser.add_argument('--model')
    parser.add_argument('--base-url')
    parser.add_argument('--profile', choices=('plain','precise'), default='precise')
    parser.add_argument('--preset', choices=('standard','huihui'), default='standard')
    parser.add_argument('--context', type=int, default=262144)
    parser.add_argument('--limit', type=int, default=8192)
    parser.add_argument('--requested-command', action='store_true')
    parser.add_argument('--han', action='store_true')
    parser.add_argument('--no-map', action='store_true')
    args = parser.parse_args()
    if args.mock and (args.base_url or args.model):
        parser.error('Mock does not use a provider')
    if args.live and not (args.model and args.base_url):
        parser.error('--live requires --model and --base-url')
    if args.matrix and (args.profile!='precise' or args.no_map or args.han or args.requested_command
                        or args.limit!=8192 or args.context!=262144):
        parser.error('Matrix mode sets profiles, options and token limits')
    if args.profile == 'plain' and (args.han or args.no_map or args.requested_command):
        parser.error('Select --profile precise for extension options')
    if not 1 <= args.limit < args.context:
        parser.error('Expected 0 < limit < context')
    if not __debug__ or sys.platform != 'darwin' or os.getuid() == 0:
        parser.error('Use unprivileged macOS with Command Line Tools and Python without -O')
    os.umask(0o077)
    load_archive()
    schedule, spec = final.schedule(HERE)
    version = spec['clients']['pi']
    if args.matrix:
        args.preset = spec['preset']
        info = plistlib.loads((oc_session.APP/'Info.plist').read_bytes())
        if info['CFBundleShortVersionString']!=spec['clients']['opencode'] or not oc_session.BIN.is_file():
            raise ValueError('Matrix mode requires OpenCode Desktop '+spec['clients']['opencode'])
    else:
        schedule = json.loads((HERE/'protocol.json').read_bytes())['schedule']
    positions = {(j['task'], j['profile']):i for i,j in enumerate(schedule,1)} if args.matrix else {}
    jobs = selected(args.tasks or ('1,10,19,20,21' if args.mock else '1-40'), schedule)
    args.model = args.model or 'demo-model'
    pi.install.settings('pi', pi.PROVIDER, args.model)
    url = endpoint(args.base_url) if args.live else None
    key = os.environ.pop('PRECISE_API_KEY','') if args.live else ''
    if key and (not key.isascii() or not key.isprintable()):
        raise ValueError('Invalid key')
    cli, release = find_cli(version)
    node = shutil.which('node')
    if not node:
        raise RuntimeError('Node is required')
    grade_sandbox.check_runtime()
    args.out = args.out.resolve()
    args.out.mkdir(mode=0o700, parents=True, exist_ok=False)
    files = [HERE/'cases.json', HERE/'protocol.json', HERE/'pi_scope.js',
             *HERE.glob('*.py'), *HERE.glob('sandbox/*.py'), HERE.parent/'install.py',
             *[HERE.parent/f for f in pi.install.COMMON + pi.install.SPECIFIC['pi']],
             HERE.parent/'src/pi/extension.js', HERE/final.SERIES/'protocol.json']
    if args.matrix:
        files += [HERE/'oc_scope.js', HERE.parent/'src/opencode/plugin.js',
                  *[HERE.parent/f for f in pi.install.SPECIFIC['opencode']]]
    runs = {}
    for group in (final.ARMS if args.matrix else ['single']):
        a = argparse.Namespace(**vars(args))
        a.client = 'opencode' if group=='oc-precise' else 'pi'
        if args.matrix:
            a.out = args.out/group
            a.out.mkdir(mode=0o700)
            a.profile = 'plain' if group=='pi-plain' else 'precise'
            a.han = a.requested_command = a.profile=='precise'
        tasks = [{k:v for k,v in j.items() if k!='profile'} for j in jobs
                 if not args.matrix or j['profile']==group]
        manifest = dict(mock=a.mock, client=a.client, profile=a.profile, model=a.model, schedule=tasks,
                preset=a.preset, context=a.context, max_tokens=a.limit, temperature=0.3,
                han=a.han, file_map=a.profile=='precise' and not a.no_map, requested=a.requested_command,
                version=spec['clients'][a.client],
                cli_sha256=pi.digest((oc_session.BIN if a.client=='opencode' else cli).read_bytes()),
                hashes={str(p.relative_to(HERE.parent)):pi.digest(p.read_bytes()) for p in files})
        pi.file_write(a.out/'run.json', manifest)
        runs[group] = a, []
    if args.matrix:
        pi.file_write(args.out/'matrix.json',jobs)
    for index, job in enumerate(jobs, 1):
        a, rows = runs[job['profile'] if args.matrix else 'single']
        prefix = ''
        if args.matrix:
            position = positions[job['task'], job['profile']]
            prefix = f'Run {410000 + 100*position + 1}\n'
        row = run_case(a,job,url,key,cli,release,node,prefix)
        rows.append(row)
        print(f"{index}/{len(jobs)} {a.client} {a.profile} #{row['task']:02d} {row['status']} {row['seconds']:.1f}s", flush=True)
    for a,rows in runs.values():
        pi.file_write(a.out/'complete.json', rows)
    print('Simulation complete. No quality score.' if args.mock else 'Review results with bench/score.py.')


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(130))
    try:
        main()
    except (ValueError, RuntimeError, OSError, pi.Invalid) as error:
        sys.exit(f'Benchmark stopped: {error}')
