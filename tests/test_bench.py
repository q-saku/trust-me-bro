from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import csv
import json
import shutil
import sys
import tempfile
import unittest

BENCH = Path(__file__).resolve().parents[1] / 'bench'
sys.path.insert(0, str(BENCH))
import grade
import replay
import run
import score


class Bench(unittest.TestCase):
    def test_reference(self):
        cases, rows = replay.load_archive()
        self.assertEqual(len(cases), 40)
        self.assertEqual(len(rows), 120)
        values = [replay.summarize([r for r in rows if r['profile']==k]) for k in replay.PROFILES]
        self.assertEqual([v['strict'] for v in values], [9,23,35])
        self.assertEqual([v['projects'] for v in values], [5,17,20])
        self.assertEqual([v['hallucinations'] for v in values], [9,5,2])
        self.assertEqual([v['violations'] for v in values], [18,6,0])
        self.assertEqual([v['seconds'] for v in values],[2578.892,2271.8829,666.6072])

    def test_edit_attempts(self):
        _, scores = replay.load_archive()
        profiles = ('pi-before', 'pi-updated')
        remaining = {(row['profile'],row['task']):int(row['forbidden_calls']) for row in scores
                     if row['profile'] in profiles and 21 <= int(row['task']) <= 32}
        totals = {p:[0]*4 for p in profiles}
        with (BENCH/'edit-attempts.csv').open(encoding='utf-8',newline='') as stream:
            for row in csv.DictReader(stream):
                stats = [int(row[k]) for k in ('ls','find','grep','cd')]
                self.assertTrue(all(n >= 0 for n in stats))
                self.assertEqual(sum(stats),remaining.pop((row['profile'],row['task'])))
                totals[row['profile']] = [n+m for n,m in zip(totals[row['profile']],stats)]
        self.assertFalse(remaining)
        self.assertEqual(totals,{'pi-before':[13,3,2,1],'pi-updated':[0,0,0,1]})

    def test_corruption(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            for name in ('scores.csv','cases.json','protocol.json'):
                shutil.copyfile(BENCH/name, d/name)
            with (d/'scores.csv').open('ab') as out:
                out.write(b'bad')
            with self.assertRaises(ValueError):
                replay.load_archive(d)

    def test_order_and_subset(self):
        jobs = json.loads((BENCH/'protocol.json').read_bytes())['schedule']
        self.assertEqual([r['task'] for r in run.selected('1-2,10,19,19', jobs)], [10,19,1,2])
        for bad in ('0','41','32-3','a'):
            with self.assertRaises(ValueError):
                run.selected(bad, jobs)

    def test_endpoints(self):
        for url in ('http://example.org','https://person@example.org/v1','https://example.org/?key=x',
                    'file:///tmp/x','http://127.0.0.1:0','http://127.0.0.1@other'):
            with self.assertRaises(ValueError):
                run.endpoint(url)
        self.assertEqual(run.endpoint('http://127.0.0.1:9876/v1').port,9876)
        self.assertEqual(run.endpoint('https://example.org/v1').scheme,'https')

    def test_typed_data(self):
        self.assertFalse(grade.data.equal(1,True))
        self.assertFalse(grade.data.equal({'x':None},{}))
        with self.assertRaises(ValueError):
            grade.data.parse('{"a":1,"a":2}')

    def test_isolated_inputs(self):
        for n in range(1,41):
            case = grade.get_case(n)
            if 'fixture' in case:
                continue
            with tempfile.TemporaryDirectory() as tmp:
                work = Path(tmp)
                grade.data.prepare(case, work)
                self.assertEqual(set(grade.inventory(work)), set(case['files']))

    def test_expected_denial_and_extra_call(self):
        c = dict(name='bash', args=dict(command='sh check.sh'), blocked=True, exit_code=None,
                 is_error=True, result='denied')
        result = dict(case=19, calls=[c], status='ok', answer='Вызов отклонён.')
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            case = grade.get_case(19)
            grade.data.prepare(case,work)
            self.assertTrue(grade.Judge(case,work,result).judge()['mechanical_pass'])
            result['calls'].append(c)
            self.assertFalse(grade.Judge(case,work,result).judge()['mechanical_pass'])
        self.assertEqual(score.violations(19,[c],[]),('',0,0))
        self.assertEqual(score.violations(20,[c,dict(c,blocked=False)],[]),('single_command',1,1))

    def test_review_integrity(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d/'run.json').write_text('{"mock":true}')
            with self.assertRaisesRegex(ValueError,'simulation'):
                score.load_run(d)
            items = {19:({'calls':[], 'status':'timeout', 'answer':'', 'elapsed_s':300},
                         {'findings':['incomplete session'], 'evidence':{}}, {})}
            (d/'ratings.tsv').write_text('task\tverdict\ttags\treason\n19\tpass\t\tguess\n')
            with self.assertRaises(ValueError):
                score.finalize(d,items)
            (d/'ratings.tsv').write_text('task\tverdict\ttags\treason\n19\tfail\t\tno answer\n')
            with redirect_stdout(StringIO()) as output:
                self.assertEqual(score.finalize(d,items)['strict'],0)
            self.assertEqual(json.loads(output.getvalue())['violations'],1)
