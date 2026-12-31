from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import json
import shutil
import sys
import tempfile
import unittest

BENCH = Path(__file__).resolve().parents[1] / 'bench'
sys.path.insert(0, str(BENCH))
import final
import replay
import score


class Archive(unittest.TestCase):
    def test_published_tables_and_retry(self):
        _, old = replay.load_archive()
        report = final.report(BENCH, old)
        expected = dict(credit=[11,26,28,35], workspace=[9,23,27,None],
                        projects=[6,15,18,20], edits=[0,10,10,12], tests=[12,10,11,12],
                        hallucinations=[6,3,3,2], violations=[17,0,0,0], unfinished=[2,3,2,0],
                        seconds=[2801.248,2459.5812,2174.1045,666.6072],
                        median_s=[49.1531,34.9494,38.5605,16.5913],
                        input=[1293406,1625840,1685726,369351],
                        output=[102981,86802,64887,12527], no_units=[0,0,0,3])
        self.assertEqual(list(report), [*final.ARMS,final.REFERENCE])
        for k, values in expected.items():
            self.assertEqual([r[k] for r in report.values()], values, k)
        before = final.report(BENCH, old, initial=True)
        for group in ('pi-plain','oc-precise','codex-high'):
            self.assertEqual(report[group], before[group])
        self.assertEqual(before['pi-precise']['credit'], 26)
        self.assertEqual(before['pi-precise']['unfinished'], 4)
        self.assertAlmostEqual(before['pi-precise']['seconds'], 3867.516, places=3)

    def test_balanced_pairs_and_checksums(self):
        jobs,spec = final.schedule(BENCH)
        self.assertEqual(len(jobs),120)
        orders = [g['order'] for g in spec['schedule']]
        self.assertEqual([o.index('pi-plain') < o.index('pi-precise') for o in orders],
                         [True,False]*20)
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            shutil.copytree(BENCH/final.SERIES,folder/final.SERIES)
            for path in ('cases.json','scores.csv','protocol.json'):
                shutil.copyfile(BENCH/path,folder/path)
            final.schedule(folder)
            with (folder/final.SERIES/'scores.csv').open('ab') as stream:
                stream.write(b'\n')
            with self.assertRaisesRegex(ValueError,'Checksum'):
                final.schedule(folder)


def save(path, data):
    path.write_text(json.dumps(data), encoding='utf-8')


class Review(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        jobs = [j for j in final.schedule(BENCH)[0] if j['task']==10]
        save(self.folder/'matrix.json', jobs)
        for j in jobs:
            group = j['profile']
            d = self.folder/group
            (d/'10').mkdir(parents=True)
            extension = group != 'pi-plain'
            item = {k:v for k,v in j.items() if k != 'profile'}
            profile = group.split('-')[1]
            save(d/'run.json', dict(schedule=[item], mock=False, model='demo', profile=profile,
                client='opencode' if group=='oc-precise' else 'pi', preset='huihui',
                requested=extension, han=extension, file_map=extension, hashes={},
                context=262144, max_tokens=8192, temperature=0.3))
            save(d/'complete.json', [dict(task=10, status='ok', seconds=1, mechanical=True)])
            save(d/'10'/'result.json', dict(case=10, profile=profile, mock=False, status='ok',
                elapsed_s=1, calls=[], answer='text', turns=[
                    dict(input=11,output=5,reasoning=1,cache_read=4), {}]))
            save(d/'10'/'grade.json', dict(case=10, mechanical_pass=True,
                findings=[], review=[], notes=[], evidence={}))

    def test_blind_packets_and_totals(self):
        d = self.folder
        data, key = score.matrix_data(d)
        with redirect_stdout(StringIO()):
            score.prepare(d,data,key)
        self.assertEqual(score.matrix_data(d)[1],key)
        for i in key:
            packet = score.read(d/'review'/f'{i:02d}.json')
            self.assertEqual(packet['task'],10)
            self.assertFalse({'profile','elapsed_s','client'} & packet.keys())
        ratings = d/'ratings.tsv'
        self.assertEqual(ratings.read_text().splitlines()[0], 'id\toutside\tverdict\ttags\treason')
        with self.assertRaises(ValueError):
            score.finalize(d,data,key)
        with ratings.open('w') as stream:
            stream.write('id\toutside\tverdict\ttags\treason\n')
            for i,(group,_) in key.items():
                suffix = '1\tpass\t\tcorrect' if group=='pi-plain' else '0\tfail\tcause|source\tunsupported'
                stream.write(f'{i}\t{suffix}\n')
        with redirect_stdout(StringIO()):
            report = score.finalize(d,data,key)
        self.assertEqual([r['workspace'] for r in report.values()], [0,0,0])
        self.assertEqual([r['credit'] for r in report.values()], [1,0,0])
        self.assertEqual([r['hallucinations'] for r in report.values()], [0,1,1])
        for r in report.values():
            self.assertEqual((r['measured'],r['requests'],r['input']), (1,2,11))

    def test_reject_simulation_and_partial_matrix(self):
        d = self.folder
        save(d/'pi-plain'/'run.json',dict(mock=True))
        with self.assertRaisesRegex(ValueError,'simulation'):
            score.matrix_data(d)
        save(d/'matrix.json',score.read(d/'matrix.json')[:-1])
        with self.assertRaisesRegex(ValueError,'matrix'):
            score.matrix_data(d)
