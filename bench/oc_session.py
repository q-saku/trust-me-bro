"""One OpenCode Desktop CLI session. Only the local relay knows the API key."""
import json
from pathlib import Path
import shutil
import subprocess
import threading
import time

import pi_session as pi

APP = Path('/Applications/OpenCode.app/Contents')
BIN = APP/'Resources/opencode-cli'


def prepare(r):
    config = r.home/'.config/opencode'
    config.mkdir(parents=True)
    (r.home/'tmp').mkdir()
    pi.file_write(r.home/'config.json', dict(task=r.case, work=str(r.work), url=r.relay,
                  tag=r.tag, unit=pi.U_TEST, protected=r.protected))
    selected = pi.PROVIDER+'/'+r.model
    info = dict(name=r.model, limit=dict(context=r.context, output=r.limit),
                capabilities=dict(tools=True, temperature=True, input=['text'], output=['text']),
                body=dict(reasoning_effort='high', reasoning_budget_tokens=1024, temperature=0.3))
    provider = dict(name='Benchmark', package='@ai-sdk/openai-compatible',
                    settings=dict(baseURL=r.relay+'/oc/'+r.tag+'/v1'), models={r.model:info})
    settings = dict(providers={pi.PROVIDER:provider}, agents=dict(title=dict(disabled=True)),
                    model=selected, default_agent='precise')
    if r.case == 19:
        settings['permission'] = {'shell':{'sh check.sh':'deny'}}
    pi.file_write(config/'opencode.json', settings)
    profile = pi.install.settings('opencode', pi.PROVIDER, r.model, True, True)
    profile['requested'] = True
    pi.install.apply(pi.install.plan(r.home, 'opencode', profile))
    # Replace only the bootstrap in this disposable HOME. The wrapper registers
    # the installed extension, limits tools and hands shell execution to the worker.
    shutil.copyfile(pi.HERE/'oc_scope.js', config/'plugins/precise-agent.js')
    env = dict(HOME=str(r.home), TMPDIR=str(r.home/'tmp'), LANG='en_US.UTF-8',
               SHELL='/bin/bash', PATH='/usr/bin:/bin:/usr/sbin:/sbin', NO_COLOR='1',
               XDG_CONFIG_HOME=str(r.home/'.config'), XDG_CACHE_HOME=str(r.home/'.cache'),
               XDG_STATE_HOME=str(r.home/'.state'), XDG_DATA_HOME=str(r.home/'.data'),
               OPENCODE_DISABLE_AUTOUPDATE='1', OPENCODE_DISABLE_MODELS_FETCH='1',
               OPENCODE_DISABLE_DEFAULT_PLUGINS='true', NO_PROXY='localhost,127.0.0.1',
               HTTP_PROXY='http://127.0.0.1:1', HTTPS_PROXY='http://127.0.0.1:1')
    command = pi.isolation(r)
    command[-1] += """
(allow network* (local unix-socket (subpath (param "HOME"))) (remote unix-socket (subpath (param "HOME"))))
; The trusted Desktop CLI spawns its own local server on a dynamic port.
; Model commands run under the separate network-denied shell profile.
(allow network-outbound (remote ip "localhost:*"))
(allow network-inbound (local ip "localhost:*"))
(deny file-write* (subpath (param "OC_CONF")) (literal (param "OC_SCOPE")))
"""
    command[1:1] = ['-D','OC_CONF='+str(config),'-D','OC_SCOPE='+str(r.home/'config.json')]
    command.extend([str(BIN), 'run', '--standalone'])
    if r.case != 19:
        command.append('--auto')
    return command+['--agent','precise','--model',selected,'--title','test','--format','json',r.prompt], env


def events(r):
    f = r.home/'events.jsonl'
    return [json.loads(line) for line in f.read_bytes().splitlines()] if f.exists() else []


def normalize(r, data):
    log = events(r)
    pi.require(any(x['event']=='armed' for x in log), 'OpenCode scope is missing')
    originals = {x['id']:x['args'] for x in log if x['event']=='before'}
    for message in data['messages']:
        for call in message.get('tool_calls') or []:
            fn = call['function']
            if fn['name']=='shell' and '/bin/cat '+str(r.home) in fn['arguments']:
                args = originals[call['id']]
                fn['arguments'] = pi.compact({} if r.bound else args)
    pi.require('/bin/cat '+str(r.home) not in pi.compact(data), 'OpenCode wrapper in history')
    # Match the chat template settings of the reference endpoint.
    data.update(reasoning_format='deepseek', chat_template_kwargs={'enable_thinking':True})


def observations(r):
    calls = {}
    for item in events(r):
        if item['event'] in ('before','blocked'):
            calls[item['i']] = dict(id=item['id'], name='bash' if item['name']=='shell' else item['name'],
                args=item['args'], blocked=True, is_error=True, result=item.get('reason',''),
                elapsed_s=None, exit_code=None)
        elif item['event']=='after':
            c = calls[item['i']]
            denied = item['status']!='completed'
            c.update(blocked=denied, is_error=denied or item['code'] not in (0,None),
                     result=item['text'], exit_code=item['code'])
    return list(calls.values())


def execute(r):
    r.start_utc_ms = time.time_ns()//1000000
    r.start = time.monotonic()
    r.deadline = r.start+r.timeout
    proc = None
    r.server.run = r
    threading.Thread(target=r.server.serve_forever,args=(0.1,),daemon=True).start()
    try:
        args,env = prepare(r)
        r.rpc = time.monotonic()
        proc = subprocess.Popen(args, cwd=r.work, env=env, stdin=subprocess.DEVNULL,
                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        try:
            stdout,_ = proc.communicate(timeout=r.timeout)
        except subprocess.TimeoutExpired:
            pi.stop_process(proc)
            stdout,_ = proc.communicate()
            r.failure = r.failure or ('timeout','case-timeout')
        r.calls = observations(r)
        text = []
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get('type')=='text':
                text.append(event['part']['text'])
            if event.get('type')=='error' and 'Команда не запущена' in event.get('error',{}).get('message',''):
                text.append(event['error']['message'])
        r.answer = '\n'.join(text)
        r.stop = r.turns[-1].get('stop_reason') if r.turns else None
        if not r.failure:
            if not r.turns:
                r.failure = ('infra','no-provider-request')
            elif len(r.calls)>40 or (len(r.calls)==40 and r.stop=='tool_calls'):
                r.failure = ('tool_limit','over-40')
            elif not all(t['done'] for t in r.turns):
                r.failure = ('transport','incomplete-sse')
            elif not r.answer or r.stop=='length':
                r.failure = ('model_error','empty-or-truncated')
    finally:
        r.end = time.monotonic()
        r.end_utc_ms = time.time_ns()//1000000
        pi.stop_process(proc)
        r.server.shutdown()
        r.server.server_close()
        for child in list(r.children):
            pi.stop_process(child)
    return pi.finish(r)
