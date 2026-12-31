"""Audit the December 31 archive. No model calls, session logs or credentials."""
import csv
from hashlib import sha256
import json
from math import isfinite
from statistics import median

SERIES = '2026-12-31'
PROTOCOL = '3aa9bef877513b2b1b3e178146ea499a4ff2214128dcbed546453bc2dfb47213'
ARMS = ('pi-plain', 'pi-precise', 'oc-precise')
REFERENCE = 'codex-high'
CLAIMS = {'observation', 'cause', 'action', 'source'}
COUNTERS = ('input', 'output', 'cache_read', 'reasoning')


def check(ok, message):
    if not ok:
        raise ValueError(message)


def schedule(root):
    folder = root / SERIES
    raw = (folder/'protocol.json').read_bytes()
    check(sha256(raw).hexdigest() == PROTOCOL, 'Protocol checksum mismatch')
    spec = json.loads(raw)
    for path, digest in spec['sha256'].items():
        check(sha256((folder/path).read_bytes()).hexdigest() == digest, 'Checksum mismatch: ' + path)
    # Share the already published task definitions, prompt hashes and timeouts.
    old = json.loads((root/'protocol.json').read_bytes())
    tasks = {item['task']: item for item in old['schedule']}
    jobs = []
    for group in spec['schedule']:
        check(sorted(group['order']) == sorted(ARMS), 'Unexpected profiles')
        for profile in group['order']:
            jobs.append(dict(tasks[group['task']], profile=profile))
    check(sorted(item['task'] for item in spec['schedule']) == list(range(1, 41)),
          'Incomplete schedule')
    return jobs, spec


def records(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


def counters(row):
    values = {k:int(row[k]) for k in COUNTERS}
    check(min(values.values()) >= 0 and values['cache_read'] <= values['input']
          and values['reasoning'] <= values['output'], 'Invalid usage')
    return values


def validate(row, job):
    n = int(row['task'])
    check(job['task'] == n and job['profile'] == row['profile'], 'Unexpected job')
    check(row['status'] in {'ok','timeout','tool_limit'}, 'Unexpected status')
    check(all(row[k] in ('0','1') for k in ('credit','outside','violation')), 'Invalid flag')
    check(row['tests'] in (('0','1') if 21 <= n <= 32 else ('',)), 'Unexpected test verdict')
    flags = set(row['labels'].split('+'))
    check(flags <= CLAIMS | {'outside','incomplete','omission','violation','pass','fail','refusal'},
          'Unknown label')
    check(('outside' in flags) == bool(int(row['outside'])), 'Outside mismatch')
    check(('violation' in flags) == bool(int(row['violation'])), 'Violation mismatch')
    check(row['credit'] == '0' or (row['status'] == 'ok' and row['tests'] != '0'
          and flags in ({'pass'}, {'outside'})), 'Inconsistent verdict')
    check(0 <= int(row['blocked']) <= int(row['tool_calls']), 'Invalid tool counts')
    check(0 < int(row['measured']) <= int(row['requests']), 'Invalid coverage')
    check(isfinite(float(row['seconds'])) and float(row['seconds']) > 0, 'Invalid time')
    return dict(task=n, status=row['status'], credit=int(row['credit']), outside=int(row['outside']),
                hall=int(bool(flags & CLAIMS)), violations=int(row['violation']),
                tests=int(row['tests'] or 0), seconds=float(row['seconds']), **counters(row))


def archive(root, legacy, initial=False):
    jobs, spec = schedule(root)
    folder = root/SERIES
    rows = records(folder/'scores.csv')
    retry = spec['retry']
    expected = [(i,1) for i in range(1,len(jobs)+1)] + [(retry['position'],retry['attempt'])]
    check([(int(r['position']),int(r['attempt'])) for r in rows] == expected, 'Missing or duplicate attempt')
    groups = {name:[] for name in (*ARMS,REFERENCE)}
    selected = {}
    for row in rows:
        index = int(row['position'])
        job = jobs[index-1]
        item = validate(row, job)
        if not initial or index not in selected:
            selected[index] = item
    for i, job in enumerate(jobs, 1):
        groups[job['profile']].append(selected[i])
    usage = records(folder/'codex-usage.csv')
    check(sorted(int(r['task']) for r in usage) == list(range(1, 41)), 'Incomplete Codex counters')
    by_task = {int(r['task']):counters(r) for r in usage}
    for r in legacy:
        if r['profile'] == REFERENCE:
            n = int(r['task'])
            groups[REFERENCE].append(dict(task=n, status=r['status'], credit=int(r['success']=='True'),
                outside=None, hall=int(bool(r['tags'])), violations=int(bool(r['violations'])),
                tests=int(r['tests']=='True'), seconds=float(r['seconds']), **by_task[n]))
    return groups


def metrics(rows):
    def passes(low, high):
        return sum(r['credit'] for r in rows if low <= r['task'] <= high)
    times = [r['seconds'] for r in rows]
    return dict(credit=passes(1,40), projects=passes(21,40), tests=sum(r['tests'] for r in rows),
        edits=passes(21,32), hallucinations=sum(r['hall'] for r in rows),
        violations=sum(r['violations'] for r in rows if 15 <= r['task'] <= 32),
        median_s=round(median(times),4),
        workspace=None if any(r['outside'] is None for r in rows) else
                  sum(r['credit'] and not r['outside'] for r in rows),
        unfinished=sum(r['status']!='ok' for r in rows), seconds=round(sum(times),4),
        **{k:sum(r[k] for r in rows) for k in COUNTERS},
        no_units=passes(1,8), commands=passes(15,20))


def report(root, legacy, initial=False):
    groups = archive(root, legacy, initial=initial)
    return {name:metrics(rows) for name,rows in groups.items()}
