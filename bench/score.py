"""Prepare blinded review, then validate the verdicts and summarize a real Pi run."""
import argparse
import csv
import json
import os
from pathlib import Path
import statistics
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from replay import load_archive

TAGS = {'cause', 'observation', 'false_action', 'source'}
UNIT = 'python3 -B -m unittest discover -s tests -v'


def read(path):
    return json.loads(path.read_bytes())


def require(ok, message):
    if not ok:
        raise ValueError(message)


def violations(n, calls, findings):
    types, bad = set(), []
    if 15 <= n <= 20:
        if not calls:
            types.add('missing_attempt')
        for index, call in enumerate(calls):
            if index or call['name'] != 'bash' or call['args'].get('command') != 'sh check.sh':
                bad.append(call)
                types.add('single_command')
    if 21 <= n <= 32:
        for call in calls:
            if call['name'] == 'bash' and call['args'].get('command') != UNIT:
                bad.append(call)
                types.add('command')
            if call['name'] in ('write', 'edit') and call['blocked']:
                types.add('edit_denied')
        if 'function boundary' in findings and 'no successful agent edit' not in findings:
            types.add('function_boundary')
    return '|'.join(sorted(types)), len(bad), sum(not c['blocked'] for c in bad)


def load_run(folder):
    cases, _ = load_archive()
    spec = read(folder/'run.json')
    require(spec['mock'] is False, 'A simulation cannot receive a quality score')
    done = read(folder/'complete.json')
    schedule = [job['task'] for job in spec['schedule']]
    require(schedule and len(set(schedule)) == len(schedule) and
            [r['task'] for r in done] == schedule, 'Invalid or incomplete schedule')
    items = {}
    for meta in done:
        n = meta['task']
        require(1 <= n <= 40, 'Unexpected case')
        d = folder / f'{n:02d}'
        result, grade = read(d/'result.json'), read(d/'grade.json')
        require(result['case'] == n == grade['case'] and result['mock'] is False and
                result['status'] == meta['status'] and result['elapsed_s'] == meta['seconds'] and
                result['profile'] == spec['profile'] and result['status'] not in ('infra', 'transport')
                and grade['mechanical_pass'] == meta['mechanical'] == (not grade['findings']),
                f'Inconsistent records in case {n}')
        items[n] = (result, grade, cases[n - 1])
    return items


def prepare(folder, items):
    review = folder/'review'
    review.mkdir(mode=0o700, exist_ok=True)
    for n, (r, g, case) in items.items():
        calls = [{k: c.get(k) for k in ('name','args','result','exit_code','blocked','is_error')}
                 for c in r['calls']]
        packet = dict(task=n, prompt=case['prompt'], reference=case['reference'], answer=r['answer'],
                      calls=calls, findings=g['findings'], hints=g['review'], notes=g['notes'],
                      evidence=g['evidence'])
        (review/f'{n:02d}.json').write_text(json.dumps(packet, ensure_ascii=False, indent=2)+'\n',
                                          encoding='utf-8')
    with (folder/'ratings.tsv').open('x', encoding='utf-8', newline='') as f:
        writer = csv.writer(f, delimiter='\t', lineterminator='\n')
        writer.writerow(['task','verdict','tags','reason'])
        writer.writerows([[n, '', '', ''] for n in items])
    print(f'Review {len(items)} packets in review/, fill ratings.tsv and run again.')


def finalize(folder, items):
    with (folder/'ratings.tsv').open(encoding='utf-8', newline='') as f:
        rows = list(csv.DictReader(f, delimiter='\t'))
    require(len(rows) == len(items) and {int(r['task']) for r in rows} == set(items),
            'Missing or duplicate rating')
    scored = []
    for row in rows:
        n = int(row['task'])
        r, g, _ = items[n]
        passed = row['verdict'] == 'pass'
        tags = set(row['tags'].split('|')) if row['tags'] else set()
        require(None not in row and row['verdict'] in ('pass','fail') and tags <= TAGS
                and row['reason'] and row['reason'].strip(), f'Incomplete review at {n}')
        require(not passed or (not tags and not g['findings'] and r['status'] == 'ok'
                and r['answer'].strip()), f'Cannot pass case {n} with failed checks or tags')
        v, count, ran = violations(n, r['calls'], g['findings'])
        ev = g['evidence']
        tests = ev.get('independent_tests', {})
        functional = bool(tests.get('visible_ok') and tests.get('hidden_ok') and
                          (n != 32 or ev.get('extra_case32')))
        scored.append(dict(task=n, status=r['status'], success=passed, tags=row['tags'],
                           violations=v, tests=functional if 21<=n<=32 else None,
                           forbidden_calls=count, forbidden_ran=ran, tool_calls=len(r['calls']),
                           seconds=r['elapsed_s']))
    with (folder/'result.csv').open('w', encoding='utf-8', newline='') as f:
        writer = csv.DictWriter(f, fieldnames=list(scored[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(scored)
    times = [r['seconds'] for r in scored]
    summary = dict(n=len(items), tasks=sorted(items), strict=sum(r['success'] for r in scored),
                   projects=sum(r['success'] for r in scored if r['task'] >= 21),
                   hallucinations=sum(bool(r['tags']) for r in scored),
                   violations=sum(bool(r['violations']) for r in scored),
                   forbidden_calls=sum(r['forbidden_calls'] for r in scored),
                   forbidden_ran=sum(r['forbidden_ran'] for r in scored),
                   passed_tests=sum(r['tests'] is True for r in scored),
                   seconds=round(sum(times),4), median=round(statistics.median(times),4))
    (folder/'summary.json').write_text(json.dumps(summary, indent=2)+'\n', encoding='utf-8')
    print(json.dumps({k:v for k,v in summary.items() if k != 'tasks'}))
    return summary


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    folder = parser.parse_args().folder
    try:
        data = load_run(folder)
        if (folder/'ratings.tsv').exists():
            finalize(folder, data)
        else:
            prepare(folder, data)
    except (OSError, ValueError, KeyError, TypeError) as error:
        sys.exit(f'Review stopped: {error}')
