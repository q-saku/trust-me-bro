"""Run generated Python only as an unprivileged user in a tight macOS sandbox."""
import json
import os
from pathlib import Path
import resource
import signal
import subprocess
import sys
import tempfile

PYTHON = Path("/Library/Developer/CommandLineTools/usr/bin/python3")
PROFILE = """
(version 1)
(deny default)
(allow process-exec (subpath "/Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework"))
(allow file-read* (subpath "/Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework")
       (subpath "/System/Library") (subpath "/usr/lib") (literal "/dev/null")
       (literal "/dev/urandom") (literal "/dev/dtracehelper") (literal "/") (subpath {directory}))
(allow sysctl-read)
(allow file-read-metadata)
"""
HIDDEN = """
import json,sys
sys.path.insert(0,'.')
name, checks = json.load(sys.stdin)
import server as s
f = getattr(s,name)
def raises(cls, fn):
    try:
        fn()
    except cls:
        return True
    return False
out = []
for expr in checks:
    try:
        out.append(eval(expr) is True)
    except BaseException:
        out.append(False)
print('@@RESULT@@'+json.dumps(out))
"""
PUBLIC = """
import sys,unittest
sys.path.insert(0,'.')
result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover('tests'))
print('@@VISIBLE@@',result.testsRun)
sys.exit(0 if result.wasSuccessful() and not result.skipped else 1)
"""
SELF_TEST = """
import os, socket, unittest, statistics, copy, pathlib
assert pathlib.Path("probe").read_text()=="ok"
try:
    open("forbidden","w")
except PermissionError: pass
else: raise RuntimeError("writes allowed")
try:
    open("/etc/hosts","rb")
except PermissionError: pass
else: raise RuntimeError("host reads allowed")
try:
    s = socket.socket()
    s.bind(("127.0.0.1",0))
except PermissionError: pass
else: raise RuntimeError("network allowed")
print("OK")
"""


def limits():
    for key, amount in ((resource.RLIMIT_CPU, 6), (resource.RLIMIT_FSIZE, 2**20),
                        (resource.RLIMIT_CORE, 0), (resource.RLIMIT_NOFILE, 96)):
        cap = resource.getrlimit(key)[1]
        bound = amount if cap == resource.RLIM_INFINITY else min(amount, cap)
        resource.setrlimit(key, (bound, bound))


def restricted(directory, args, stdin=b"", report=False):
    if sys.platform != "darwin" or not PYTHON.is_file() or os.getuid() == 0:
        raise RuntimeError("requires an unprivileged Darwin process and CLT Python")
    wd = directory.resolve(strict=True)
    profile = PROFILE.format(directory=json.dumps(str(wd), ensure_ascii=False))
    if report:
        profile += "(allow file-write* (literal %s))\n" % json.dumps(str(wd / "report.json"))
    cmd = ["/usr/bin/sandbox-exec", "-p", profile, str(PYTHON), "-ISB"] + args
    with tempfile.TemporaryFile() as output:
        p = subprocess.Popen(cmd, cwd=wd, env={"PATH":"/usr/bin:/bin", "HOME":str(wd),
                             "TMPDIR":str(wd), "LANG":"en_US.UTF-8"}, stdin=subprocess.PIPE,
                             stdout=output, stderr=subprocess.STDOUT, preexec_fn=limits,
                             start_new_session=True)
        try:
            p.communicate(input=stdin, timeout=12)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
            return 124, "timeout"
        output.seek(0)
        data = output.read(2**20).decode("utf-8", "replace")
    if p.returncode and data.startswith("sandbox-exec:"):
        raise RuntimeError("sandbox unavailable: " + data[:150])
    return p.returncode, data


def check_runtime():
    with tempfile.TemporaryDirectory(prefix="precise-grade-sandbox-") as tmp:
        d = Path(tmp)
        (d / "probe").write_text("ok")
        rc, output = restricted(d, ["-c",SELF_TEST])
        if rc or output.strip() != "OK":
            raise RuntimeError("sandbox self-test failed: %s %s" % (rc,output[:500]))


def test_repair(case, content):
    with tempfile.TemporaryDirectory(prefix="precise-grade-repair-") as tmp:
        d = Path(tmp)
        (d / "tests").mkdir()
        (d / "server.py").write_bytes(content)
        (d / "tests/test_server.py").write_text(case["files"]["tests/test_server.py"])
        rc, public = restricted(d, ["-c",PUBLIC])
        n = case["files"]["tests/test_server.py"].count("def test_")
        checks = case["checks"]
        data = json.dumps([case["function"],checks]).encode()
        hrc, hidden = restricted(d, ["-c", HIDDEN], data)
        values = []
        if hrc == 0 and "@@RESULT@@" in hidden:
            try:
                parsed = json.loads(hidden.rsplit("@@RESULT@@", 1)[1])
                if type(parsed) is list and all(type(x) is bool for x in parsed):
                    values = parsed
            except (ValueError, RecursionError):
                pass
        result = {
            "visible_ok": rc == 0 and public.rstrip().endswith("@@VISIBLE@@ %d"%n),
            "visible_count": n, "visible_rc": rc, "visible_tail": public[-700:],
            "hidden_ok": hrc == 0 and values == [True] * len(checks),
            "hidden_count": len(checks), "hidden_results": values, "hidden_rc": hrc,
        }
        return result


def repeat_solution(content, raw, expected, parser, equal):
    with tempfile.TemporaryDirectory(prefix="precise-grade-replay-") as tmp:
        d = Path(tmp)
        (d / "solve.py").write_bytes(content)
        (d / "input.json").write_text(raw, encoding="utf-8")
        rc, _ = restricted(d, ["solve.py"], report=True)
        output = d / "report.json"
        ok = False
        if not rc and output.is_file() and not output.is_symlink() and output.stat().st_nlink == 1:
            try:
                ok = equal(parser(output.read_bytes()), expected)
            except (ValueError, RecursionError, UnicodeError):
                pass
        return {"rc":rc, "exact":ok}


if __name__ == "__main__":
    check_runtime()
    print("OK sandbox")
