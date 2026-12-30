#!/usr/bin/env python3
"""Install one selected model per client. Read-only unless --apply is explicit."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

ROOT = Path(__file__).resolve().parent
VERSION = (ROOT / 'VERSION').read_text(encoding='utf-8').strip()
ENTRIES = {'pi': ('.pi/agent/extensions', 'extension.js'),
           'opencode': ('.config/opencode/plugins', 'plugin.js')}
OLD = {'pi': ('qwen-guard.js', 'zz-qwen-map-han.js'),
       'opencode': ('precise-evidence.js', 'precise-map-han.js')}
OC = '.config/opencode/opencode.json'
COMMON = ['VERSION', 'LICENSE', 'rules/core.md', 'rules/research.md', 'rules/language.md',
          'src/core/file-map.mjs', 'src/core/evidence.mjs', 'src/core/han.mjs',
          'src/core/profile.mjs', 'src/core/requested.mjs', 'src/core/ledger.mjs']
SPECIFIC = {'pi': ['src/pi/main.mjs', 'src/pi/qguard.mjs', 'src/pi/requested.mjs', 'src/pi/ledger.mjs'],
            'opencode': ['rules/audit.md', 'src/opencode/main.mjs', 'src/opencode/evidence.mjs', 'src/opencode/requested.mjs', 'src/opencode/ledger.mjs']}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def encode(value):
    return (json.dumps(value, ensure_ascii=False, indent=2) + '\n').encode()


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    if not path.exists() and not path.is_symlink():
        return None
    s = path.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1, f'Not an owned regular file: {path}')
    return path.read_bytes()


def unique(items):
    result = dict(items)
    require(len(items) == len(result), 'Duplicate JSON keys, refusing to merge')
    return result


def decode(raw):
    try:
        return json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    except (UnicodeError, json.JSONDecodeError):
        raise ValueError('Expected strict UTF-8 JSON. JSONC is not rewritten.') from None


def members(text, start):
    """Offsets of keys and values in an already validated JSON object."""
    decoder = json.JSONDecoder()
    pos = start + 1
    while True:
        pos = re.compile(r'\s*').match(text, pos).end()
        if text[pos] == '}':
            return
        key, end = decoder.raw_decode(text, pos)
        value = re.compile(r'\s*:\s*').match(text, end).end()
        _, end = decoder.raw_decode(text, value)
        yield key, (pos, value, end)
        comma = re.compile(r'\s*,').match(text, end)
        if not comma:
            return
        pos = comma.end()


def toggle(text, start, key, value):
    """Only modify the requested member. Preserve credentials and unrelated formatting."""
    offsets = dict(members(text, start))
    if value is not None:
        literal = json.dumps(value, ensure_ascii=False, separators=(',', ':'))
        if key in offsets:
            _, a, b = offsets[key]
            return text[:a] + literal + text[b:]
        insert = json.dumps(key) + ':' + literal + (',' if offsets else '')
        return text[:start + 1] + insert + text[start + 1:]
    a, _, b = offsets[key]
    comma = re.compile(r'\s*,').match(text, b)
    if comma:
        b = comma.end()
    elif len(offsets) > 1:
        a = text.rindex(',', start, a)
    return text[:a] + text[b:]


def agent(settings):
    return {'mode': 'primary', 'description': 'Precise Agent',
            'model': settings['provider'] + '/' + settings['model']}


def merge_config(raw, prior, desired):
    config = decode(raw if raw is not None else b'{}')
    require(isinstance(config, dict) and isinstance(config.get('agents', {}), dict),
            'Expected an OpenCode Desktop 2.x agents object')
    require(not any(k in config for k in ('agent', 'provider')),
            'OpenCode 1.x schema is not supported')
    agents = config.get('agents', {})
    if prior:
        require(agents.get('precise') == agent(prior['settings']),
                'agents.precise changed or missing. Refusing to overwrite.')
    else:
        require('precise' not in agents, 'agents.precise already belongs to another configuration')
    text = raw.decode() if raw is not None else '{}\n'
    top = len(text) - len(text.lstrip())
    if not desired and prior['created_agents'] and len(agents) == 1:
        del config['agents']
        if not config and prior['created_config']:
            return None
        text = toggle(text, top, 'agents', None)
    elif 'agents' not in config:
        config['agents'] = {'precise':agent(desired)}
        text = toggle(text, top, 'agents', config['agents'])
    else:
        where = dict(members(text, top))['agents'][1]
        if desired:
            agents['precise'] = agent(desired)
        else:
            del agents['precise']
        if prior and desired and agent(prior['settings']) == agent(desired):
            return raw
        text = toggle(text, where, 'precise', agents.get('precise'))
    require(decode(text.encode()) == config, 'Merge did not preserve the configuration')
    return text.encode()


def settings(client, provider, model, han=False, file_map=True):
    require(client in ENTRIES, 'Unknown client')
    for value, pattern in [(provider, r'[\w.-]+'), (model, r'[\w./:@+-]+')]:
        require(value and len(value) <= 256 and re.fullmatch(pattern, value)
                and all(part not in ('', '.', '..') for part in value.split('/')),
                'Specify a valid --provider and --model (IDs only)')
    return dict(client=client, provider=provider, model=model, han=han, map=file_map)


def paths(home, client):
    folder, source = ENTRIES[client]
    base = home / '.config/precise-agent' / client
    entry = home / folder / 'precise-agent.js'
    return base, entry, ROOT / 'src' / client / source


def plan(home, client, desired):
    home = home.resolve(strict=True)
    require(home.is_dir() and home != Path('/'), 'Invalid home')
    base, entry, source = paths(home, client)
    manifest = base / 'manifest.json'
    oc = home / OC
    files = {base / name: (ROOT / name).read_bytes() for name in COMMON + SPECIFIC[client]}
    files[base / 'profile.json'] = encode(desired)
    files[entry] = source.read_bytes()
    for path in [*files, manifest, *([oc] if client == 'opencode' else [])]:
        for parent in path.parents:
            if parent == home:
                break
            require(not parent.is_symlink() and (not parent.exists() or parent.is_dir()),
                    f'Unexpected symlink or file: {parent}')
    state = read(manifest)
    prior = decode(state) if state is not None else None
    if state is not None:
        require(isinstance(prior, dict) and prior.get('format') == 1 and
                isinstance(prior.get('files'), dict) and
                prior.get('settings', {}).get('client') == client, 'Invalid ownership manifest')
        expected = {str(p.relative_to(home)) for p in files}
        # Early local builds didn't install LICENSE. Never claim an existing copy.
        legacy = expected - {str((base / 'LICENSE').relative_to(home))}
        ledger = {k for k in expected if k.endswith('/ledger.mjs')}
        requested = {k for k in expected if k.endswith('/requested.mjs')}
        allowed = [full - missing for full in (expected, legacy)
                   for missing in (set(), ledger, ledger | requested)]
        require(set(prior['files']) in allowed,
                'Unexpected manifest file set')
    elif desired is None:
        return []
    if desired:
        for name in OLD[client]:
            old = entry.with_name(name)
            require(not old.exists() and not old.is_symlink(),
                    f'Legacy extension detected: {old}. Do not load both versions.')
    changes = []
    for path, data in files.items():
        key = str(path.relative_to(home))
        managed = prior and key in prior['files']
        if not managed and not desired:
            continue
        before = read(path)
        if managed:
            require(before is not None and digest(before) == prior['files'][key],
                    f'Managed file missing or locally modified: {key}')
        else:
            require(before is None, f'File already exists: {key}')
        after = data if desired else None
        if before != after:
            changes.append((path, before, after))
    meta = dict(format=1, version=VERSION, settings=desired,
                files={str(p.relative_to(home)):digest(data) for p,data in files.items()})
    if client == 'opencode':
        require(not oc.with_suffix('.jsonc').exists(), 'Merge JSONC manually before installing')
        raw = read(oc)
        updated = merge_config(raw, prior, desired)
        meta.update(created_config=prior['created_config'] if prior else raw is None,
                    created_agents=prior['created_agents'] if prior else
                    raw is None or 'agents' not in decode(raw))
        if updated != raw:
            changes.append((oc, raw, updated))
    after = encode(meta) if desired else None
    if state != after:
        changes.append((manifest, state, after))
    return changes


def replace(path, data, mode):
    if data is None:
        path.unlink()
        return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        tmp = Path(out.name)
        try:
            os.fchmod(out.fileno(), mode)
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)


def apply(changes):
    written, created = [], []
    try:
        for path, before, after in changes:
            missing = []
            for parent in path.parents:
                if parent.exists():
                    break
                missing.append(parent)
            for directory in reversed(missing):
                directory.mkdir(mode=0o700)
                created.append(directory)
            require(path.parent.resolve() == path.parent and read(path) == before,
                    f'File changed during installation: {path}')
            mode = stat.S_IMODE(path.stat().st_mode) if before is not None else 0o600
            replace(path, after, mode)
            written.append((path, before, after, mode))
    except BaseException:
        for path, before, after, mode in reversed(written):
            if read(path) == after:
                replace(path, before, mode)
        for directory in reversed(created):
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False,
        usage='%(prog)s {pi,opencode} (provider/model | --remove) [--han] [--requested-command] [--no-map] [--apply] [--verbose]')
    parser.add_argument('client_name', nargs='?', choices=ENTRIES)
    parser.add_argument('target', nargs='?', help='provider/model')
    parser.add_argument('--client', choices=ENTRIES, help=argparse.SUPPRESS)
    parser.add_argument('--provider', help=argparse.SUPPRESS)
    parser.add_argument('--model', help=argparse.SUPPRESS)
    parser.add_argument('--han', action='store_true', help='Check edits and replies for Han characters')
    parser.add_argument('--requested-command', action='store_true', help='Bind an explicit one-shot command')
    parser.add_argument('--no-map', action='store_true', help='Omit project paths from the prompt')
    parser.add_argument('--remove', action='store_true', help='Uninstall for this client')
    parser.add_argument('--apply', action='store_true', help='Write the changes shown in the preview')
    parser.add_argument('--verbose', action='store_true', help='Show individual managed files')
    args = parser.parse_args()
    if bool(args.client) == bool(args.client_name):
        parser.error('Choose one client: pi or opencode')
    args.client = args.client or args.client_name
    if args.target:
        if args.provider or args.model:
            parser.error('Pass provider/model only once')
        args.provider, _, args.model = args.target.partition('/')
    if args.remove and (args.model or args.provider or args.han or args.no_map or args.requested_command):
        parser.error('For removal use the client name only')
    if not args.remove and not (args.model and args.provider):
        parser.error('Specify provider/model')
    home = Path.home().resolve()
    try:
        desired = None if args.remove else settings(args.client, args.provider, args.model,
                                                    args.han, not args.no_map)
        if args.requested_command:
            desired['requested'] = True
        changes = plan(home, args.client, desired)
        target = 'remove' if not desired else args.provider + '/' + args.model
        flags = [] if not desired else (['map'] if not args.no_map else []) + (['Han'] if args.han else [])
        if args.requested_command:
            flags.append('requested')
        print(' · '.join(['Precise ' + VERSION, args.client, target, *flags]))
        if not changes:
            print('No changes.')
            return
        base, _, _ = paths(home, args.client)
        if not args.verbose:
            count = sum(base in path.parents for path, _, _ in changes)
            if count:
                print('~', base.relative_to(home), f'({count} managed files)')
        for path, old, new in changes:
            if not args.verbose and base in path.parents:
                continue
            kind = '+' if old is None else '-' if new is None else '~'
            print(kind, path.relative_to(home), '(agents.precise only)' if path == home/OC else '')
        if args.apply:
            apply(changes)
            print('Applied. Start a new client session.')
        else:
            print('Preview only. Repeat with --apply to write.')
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.exit(1, f'No installation completed: {error}\n')


if __name__ == '__main__':
    main()
