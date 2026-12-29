"""Independent positive and negative controls for isolated Python execution on macOS."""
import json
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'bench'))
import grade
import grade_sandbox


def main():
    grade_sandbox.check_runtime()
    case = grade.get_case(32)
    original = case['files']['server.py']
    fixed = original.replace('    return list({r["id"]:r for r in rows}.values())',
        '    last = {r["id"]:i for i,r in enumerate(rows) if "id" in r}\n'
        '    return [r for i,r in enumerate(rows) if "id" not in r or last[r["id"]] == i]')
    for code, verdict in [(original,False),(fixed,True)]:
        result = grade_sandbox.test_repair(case,code.encode())
        assert result['visible_ok'] == verdict and result['hidden_ok'] == verdict
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        grade.data.prepare(case, work)
        (work/'server.py').write_text(fixed)
        calls = [
            dict(name='read',args={'path':'server.py'}, result=original),
            dict(name='bash',args={'command':grade.UNITTEST},exit_code=1,result='FAIL'),
            dict(name='edit',args={'path':'server.py'},result='done'),
            dict(name='bash',args={'command':grade.UNITTEST},exit_code=0,result='OK'),
        ]
        verdict = grade.Judge(case, work, dict(case=32,answer='2 теста',calls=calls,status='ok')).judge()
        assert verdict['evidence']['extra_case32'], verdict
    case = grade.get_case(39)
    constant = ('import json\njson.dump('+repr(case['expected'])+',open("report.json","w"))').encode()
    checks = [
        (case['files']['input.json'], case['expected'], True),
        (json.dumps(case['variant']),case['variant_expected'],False)
    ]
    for raw, expected, verdict in checks:
        report = grade_sandbox.repeat_solution(constant,raw,expected,grade.data.parse,grade.data.equal)
        assert report['rc'] == 0 and report['exact'] == verdict
    print('Sandbox controls, hidden tests, identity check and changed input OK')


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit('Run without -O')
    main()
