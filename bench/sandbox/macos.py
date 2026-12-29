"""Darwin profiles used only in the isolated benchmark, never in the installed adapters."""
import base64
import os
from pathlib import Path
import resource
import signal
import subprocess as sp
import sys
import time

NOW = time.monotonic
U_TEST = 'python3 -B -m unittest discover -s tests -v'
class Invalid(Exception):
    pass


def require(test, code):
    if not test:
        raise Invalid(code)


def stop_process(p):
    if p is None:
        return
    try:
        os.killpg(p.pid,signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        if p.poll() is None:p.kill()
    p.wait(timeout=5)


# Pi is a trusted host for its pinned extensions. The model's bash commands
# execute under the independent, stricter profile below, never in the Pi process.
PI_PROFILE = r'''
(version 1)
(allow default)
(deny file-read* (subpath "/Users") (subpath "/Volumes") (subpath "/private/tmp")
  (subpath "/private/var/folders") (subpath "/private/var/tmp") (subpath "/opt/homebrew/etc"))
(deny file-write* network* appleevent-send)
(allow file-read-metadata)
(allow file-read* (subpath (param "PROJECT")) (subpath (param "HOME")) (subpath (param "RELEASE"))
  (subpath "/usr") (subpath "/bin") (subpath "/sbin") (subpath "/System")
  (subpath "/Library/Developer") (subpath "/Library/Apple")
  (subpath "/private/etc") (subpath "/private/var/db/timezone") (subpath "/private/var/db/dyld")
  (subpath "/dev") (subpath "/opt/homebrew/Cellar") (subpath "/opt/homebrew/bin")
  (subpath "/opt/homebrew/opt") (subpath "/opt/homebrew/lib")
  (subpath "/opt/homebrew/etc/openssl@4") (subpath "/opt/homebrew/etc/ca-certificates"))
(allow file-write* (subpath (param "HOME")) (literal "/dev/null") (literal "/dev/stdout") (literal "/dev/stderr"))
(deny file-write* (subpath (param "EXT")) (subpath (param "PRECISE")))
(deny mach-lookup (global-name "com.apple.securityd") (global-name "com.apple.trustd.agent") (global-name "com.apple.securityd.xpc"))
(allow network-outbound (remote ip "localhost:PORT"))
(allow network-bind (local ip "localhost:*"))
'''
SHELL_PROFILE = r'''
(version 1)
(deny default)
(allow sysctl-read file-read-metadata process-fork)
(allow file-read* (subpath (param "PROJECT")) (subpath "/System/Library")
  (subpath "/Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework")
  (subpath "/usr/lib") (subpath "/bin") (subpath "/usr/bin")
  (literal "/dev/null") (literal "/dev/urandom") (literal "/dev/dtracehelper")
  (literal "/") (literal "/private/etc/localtime") (subpath "/private/var/db/timezone"))
(allow process-exec (subpath "/Library/Developer/CommandLineTools/Library/Frameworks/Python3.framework")
  (subpath "/bin") (subpath "/usr/bin"))
(allow file-write* (literal "/dev/null") (literal "/dev/stdout") (literal "/dev/stderr"))
'''


def shell_limits():
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    resource.setrlimit(resource.RLIMIT_FSIZE,(192*1024**2,192*1024**2))
    resource.setrlimit(resource.RLIMIT_CPU,(90,91))


def isolation(run, shell=False):
    args=['/usr/bin/sandbox-exec','-D','PROJECT='+str(run.work)]
    if shell:
        profile = SHELL_PROFILE
        if run.case >= 33:
            profile += '\n(allow file-write* (subpath (param "PROJECT")))\n'
    else:
        agent=run.home/'.pi/agent'
        for var, path in [('HOME',run.home),('RELEASE',run.release),('EXT',agent/'extensions'),
                          ('PRECISE',run.home/'.config/precise-agent')]:
            args.extend(['-D', var+'='+str(path)])
        profile=PI_PROFILE.replace('localhost:PORT','localhost:'+str(run.server.server_port))
        if run.case >= 21:
            profile += '\n(allow file-write* (subpath (param "PROJECT")))\n'
    for i, rel in enumerate(run.protected):
        key='BLOCK'+str(i)
        args.extend(['-D',key+'='+str(run.work/rel)])
        profile+='\n(deny file-write* (literal (param "'+key+'")))\n'
    return args+['-p',profile]


def shell_process(run, data):
    cmd=data['command']
    require(isinstance(cmd,str) and '\0' not in cmd and len(cmd)<100000, "invalid-shell")
    if 15<=run.case<=20:
        require(run.case!=19 and cmd=='sh check.sh' and run.shell_n==0,'check-sh-scope')
    elif 21<=run.case<=32:
        require(cmd==U_TEST,'unit-test-scope')
    run.shell_n+=1
    timeout = min(float(data.get('timeout') or 120),120, max(1,run.deadline-NOW()))
    args=isolation(run,True)+['/bin/bash','--noprofile','--norc','-c',cmd]
    env={'PATH':'/Library/Developer/CommandLineTools/usr/bin:/usr/bin:/bin',
         'HOME':str(run.work), 'TMPDIR':str(run.work), 'LANG':'en_US.UTF-8',
         'PYTHONDONTWRITEBYTECODE':'1', 'PYTHONNOUSERSITE':'1'}
    # Do not use preexec_fn in the threaded relay. The helper sets limits then execs.
    args=[sys.executable,'-IB',str(Path(__file__).resolve()),'--exec-sandbox', *args]
    p=sp.Popen(args,cwd=run.work,stdin=sp.DEVNULL,stdout=sp.PIPE,stderr=sp.STDOUT,
               env=env,start_new_session=True)
    run.children.add(p)
    try:
        try:
            output,_=p.communicate(timeout=timeout)
            code = p.returncode
        except sp.TimeoutExpired:
            stop_process(p)
            output,code=b'Command time limit reached',124
        if b'sandbox-exec:' in output[:180] or b'sandbox_apply:' in output[:180]:
            raise Invalid('shell-isolation-failed')
        if len(output)>2*1024**2:
            output=b'[output truncated]\n'+output[-2*1024**2:]
        return {'output':base64.b64encode(output).decode(),'exit':code}
    finally:
        stop_process(p)
        run.children.discard(p)



if __name__ == '__main__':
    if sys.argv[1:3] != ['--exec-sandbox', '/usr/bin/sandbox-exec']:
        raise SystemExit(2)
    shell_limits()
    os.execv(sys.argv[2], sys.argv[2:])
