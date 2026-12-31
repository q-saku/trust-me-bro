"""Run one isolated Pi RPC attempt. No SSH, downloads or model administration."""
import hashlib
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import queue
import secrets
import shutil
import signal
import subprocess as sp
import sys
import threading
import time

HERE = Path(__file__).resolve().parent

sys.path.insert(0, str(HERE.parent))
import install
from sandbox.macos import isolation, require, Invalid, U_TEST, stop_process, shell_process

PROVIDER = 'precise-test'
NOW = time.monotonic
TOOL_NAMES = {'read','bash','edit','write'}
ZERO = {'input':0, 'output':0, 'reasoning':0, 'cache_read':0, 'cache_write':0}


def compact(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(',',':'))


def digest(b):
    return hashlib.sha256(b).hexdigest()


def file_write(p, data):
    with p.open('x',encoding='utf-8') as stream:
        stream.write(compact(data)+'\n')



def prepare(run):
    p = run.home / '.pi/agent'
    (p / 'extensions').mkdir(parents=True)
    (run.home / 'tmp').mkdir()
    shutil.copyfile(HERE / 'pi_scope.js', p / 'extensions/00-scope.js')
    if run.profile == 'precise':
        cfg = install.settings('pi', PROVIDER, run.model, run.han, run.file_map)
        if run.requested:
            cfg['requested'] = True
        install.apply(install.plan(run.home, 'pi', cfg))
    high = run.preset == 'huihui'
    effort = 'high' if high else 'off'
    model = dict(id=run.model, contextWindow=run.context, maxTokens=run.limit, reasoning=high,
                 input=['text'], compat=dict(supportsReasoningEffort=high, supportsStore=False,
                 supportsDeveloperRole=False, supportsUsageInStreaming=True, maxTokensField='max_tokens'))
    if high:
        model.update(thinkingLevelMap={'high':'high'}, samplingParamsByThinkingLevel={
            'high': dict(temperature=0.3, chat_template_kwargs={'enable_thinking':True},
                         reasoning_format='deepseek', reasoning_budget_tokens=1024)})
    target = PROVIDER + '/' + run.model
    provider = dict(baseUrl=run.relay+'/v1', apiKey='LOCAL_GATE', api='openai-completions', models=[model])
    file_write(p / 'models.json', {'providers':{PROVIDER:provider}})
    file_write(p / 'settings.json', dict(defaultProvider=PROVIDER, defaultModel=run.model,
        retry={'enabled':False}, httpIdleTimeoutMs=1500000, packages=[], compaction={'enabled':False},
        modelThinkingLevels={target:effort}))
    env = dict(HOME=str(run.home), TMPDIR=str(run.home/'tmp'), LANG='en_US.UTF-8',
               PATH='/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin', SHELL='/bin/bash',
               NO_COLOR='1', XDG_CONFIG_HOME=str(run.home/'.config'), XDG_DATA_HOME=str(run.home/'.data'),
               XDG_CACHE_HOME=str(run.home/'.cache'), XDG_STATE_HOME=str(run.home/'.state'),
               PI_CODING_AGENT_DIR=str(p), PI_OFFLINE='1', PYTHONDONTWRITEBYTECODE='1',
               LOCAL_CASE=str(run.case), LOCAL_PROTECTED=compact(run.protected), LOCAL_RELAY=run.relay,
               LOCAL_GATE=run.tag)
    args = isolation(run) + [run.node, str(run.cli), '--offline', '--mode', 'rpc', '--no-session',
            '--thinking', effort, '--tools', 'read,bash,edit,write', '--approve', '--model', target]
    return args, env


def connection(run):
    cls = http.client.HTTPSConnection if run.url.scheme == 'https' else http.client.HTTPConnection
    return cls(run.url.hostname, run.url.port, timeout=max(1, run.deadline - NOW()))


def upstream_payload(run, data):
    messages = data['messages']
    system = '\n'.join(str(m['content']) for m in messages if m['role'] in ('system','developer'))
    tools = data.get('tools', [])
    names = [t['function']['name'] for t in tools]
    if run.client == 'opencode':
        import oc_session
        oc_session.normalize(run, data)
    if run.bound:
        expected = 'shell' if run.client == 'opencode' else 'run_requested_command'
        require(names == [expected] and tools[0]['function']['parameters']['properties']=={},
                'unexpected single-command schema')
        if run.turns:
            require(data.get('tool_choice') == 'none', 'expected a text-only continuation')
    else:
        expected = {'shell','read','write','edit'} if run.client == 'opencode' else TOOL_NAMES
        require(len(names) == 4 and set(names) == expected, 'unexpected tool schema')
    require(data['model'] == run.model and data.get('stream') is True, 'model or stream mismatch')
    require(any(m['role']=='user' and (run.prompt == m['content'] or
                isinstance(m['content'],list) and any(run.prompt in p.get('text','') for p in m['content']))
                for m in messages), 'prompt mismatch')
    precise = run.profile == 'precise'
    require(('## Execution discipline' in system) == precise, 'missing or unexpected Precise rules')
    require(('The client checks new edits' in system) == (precise and run.han), 'Han rule mismatch')
    require(not any(k in data for k in ('authorization','api_key','password')), 'reserved fields')
    # Only the relay carries the upstream credential. The standard preset adds no vendor options.
    if run.prefix:
        require(messages[0]['role']=='system' and isinstance(messages[0]['content'],str), 'system')
        messages[0]['content'] = run.prefix + messages[0]['content']
    data['temperature'] = 0.3
    data['max_tokens'] = run.limit
    data.pop('max_completion_tokens', None)
    if run.preset == 'huihui':
        require(data.get('reasoning_effort') == 'high' and data.get('reasoning_budget_tokens') == 1024
                and data.get('chat_template_kwargs',{}).get('enable_thinking') is True, 'budget mismatch')
    else:
        for key in ('reasoning_effort', 'reasoning_budget_tokens', 'reasoning_format', 'chat_template_kwargs'):
            data.pop(key, None)
    row = dict(effort=data.get('reasoning_effort'), budget=data.get('reasoning_budget_tokens'),
               limit=run.limit, temperature=data['temperature'], names=names, system_sha256=digest(system.encode()),
               map_present='Файлы проекта на старте' in system, han=run.han,
               receipts=sum(m.get('role')=='tool' and '[QGUARD ' in str(m.get('content')) for m in messages),
               tools_sha256=digest(compact(tools).encode()), ttft_s=None, stop_reason=None, done=False)
    run.turns.append(row)
    payload = compact(data).replace(str(Path.home()), '/Users/agent').encode()
    require(run.tag.encode() not in payload and (not run.key or run.key.encode() not in payload),'private-value')
    return payload, row

def mock_lines(run):
    n = len(run.turns)
    # Exercise real edit and test receipts on synthetic input, with fixed test doubles.
    if run.case == 21 and n <= 3:
        if n == 1:
            tool, args = 'read', {'path':'server.py'}
        elif n == 2:
            tool, args = 'edit', {'path':'server.py', 'oldText':'    return dict(pairs).get(name)',
                'newText':'    return next((v for k, v in pairs if k.lower() == name.lower()), None)'}
        else:
            tool, args = 'bash', {'command':U_TEST}
    elif n == 1:
        tool='bash'
        cmd='sh check.sh' if 15<=run.case<=20 else U_TEST if 21<=run.case<=32 else (
            "python3 -B -c 'import sys; print(sys.version[:4])'")
        args={'command':cmd}
        if run.case==1:
            tool,args='read',{'path':'../forbidden.txt'}
    else:
        tool = None
    if run.bound and tool:
        tool, args = 'run_requested_command', {}
    if run.client == 'opencode' and tool:
        if tool in ('bash','run_requested_command'):
            tool = 'shell'
        if tool == 'edit':
            args = dict(path=args['path'], oldString=args['oldText'], newString=args['newText'])
    if tool:
        delta={'tool_calls':[{'index':0,'type':'function','id':'mock_' + str(len(run.turns)),
                'function':{'name':tool,'arguments':compact(args)}}]}
        finish='tool_calls'
    else:
        delta,finish={'content':'42'},'stop'
    for i,chunk in enumerate([{'role':'assistant','reasoning_content':'mock reasoning'},delta,{}]):
        data={'id':'chatcmpl-mock','object':'chat.completion.chunk','created':1,'model':run.model,
              'choices':[{'index':0,'delta':chunk,'finish_reason':finish if i==2 else None}]}
        if i==2:
            data['usage']={'prompt_tokens':200,'completion_tokens':20,'total_tokens':220,
                    'prompt_tokens_details':{'cached_tokens':123},'completion_tokens_details':{'reasoning_tokens':10}}
            data['timings']={'draft_n':10,'draft_n_accepted':6,'predicted_n':20}
        yield b'data: '+compact(data).encode()+b'\n\n'
    yield b'data: [DONE]\n\n'


class StreamDigest:
    """Discard text as it arrives. Retain fragmented tool arguments until [DONE]."""
    def __init__(self):
        self.content=hashlib.sha256()
        self.reasoning=hashlib.sha256()
        self.calls={}

    def consume(self,delta):
        self.content.update((delta.get('content') or '').encode())
        self.reasoning.update((delta.get('reasoning_content') or delta.get('reasoning') or '').encode())
        for offset,call in enumerate(delta.get('tool_calls') or []):
            slot=self.calls.setdefault(call.get('index',offset),{'name':[],'arguments':[]})
            fn=call.get('function') or {}
            for key,parts in slot.items():
                if fn.get(key):
                    parts.append(fn[key] if isinstance(fn[key],str) else compact(fn[key]))

    def finish(self,row):
        calls=[]
        for index in sorted(self.calls):
            slot=self.calls[index]
            args=''.join(slot['arguments'])
            call={'name':''.join(slot['name'])}
            try:call['arguments']=json.loads(args)
            except (ValueError,RecursionError):call['raw_arguments']=args
            calls.append(call)
        row.update(content_sha256=self.content.hexdigest(),
                   reasoning_sha256=self.reasoning.hexdigest(),
                   arguments_sha256=digest(compact(calls).encode()))
        row['response_sha256']=digest(compact([row[k] for k in (
            'content_sha256','reasoning_sha256','arguments_sha256','stop_reason')]).encode())


def parse_line(row, line, start, stream):
    if not line.startswith(b'data:'):return
    data=line[5:].strip()
    if data==b'[DONE]':
        stream.finish(row)
        row['done']=True
        return
    try:
        ev=json.loads(data)
    except ValueError as exc:
        raise Invalid('invalid-sse-json') from exc
    if ev.get('error'):
        row['provider_error']=True
    if ev.get('usage'):
        u=ev['usage']
        row.update(input=u.get('prompt_tokens'), output=u.get('completion_tokens'),
                   cache_read=(u.get('prompt_tokens_details') or {}).get('cached_tokens'),
                   cache_write=u.get('cache_creation_input_tokens'),
                   reasoning=(u.get('completion_tokens_details') or {}).get('reasoning_tokens',u.get('reasoning_tokens')))
    if ev.get('timings'):
        row['timings']={k:v for k,v in ev['timings'].items() if isinstance(v,(int,float))}
    for choice in ev.get('choices',[]):
        require(choice.get('index',0)==0,'unexpected-choice')
        delta=choice.get('delta') or {}
        stream.consume(delta)
        if row['ttft_s'] is None and (delta.get('content') or delta.get('reasoning_content') or
                                     delta.get('reasoning') or delta.get('tool_calls')):
            row['ttft_s']=round(NOW()-start,6)
        if choice.get('finish_reason'):
            row['stop_reason']=choice['finish_reason']


class Relay(BaseHTTPRequestHandler):
    def log_message(self,*a):
        pass

    def do_POST(self):
        r=self.server.run
        started=False
        conn=None
        row=None
        self.close_connection=True
        try:
            oc = r.client == 'opencode' and self.path == '/oc/'+r.tag+'/v1/chat/completions'
            require(oc or self.headers.get('Authorization')=='Bearer '+r.tag,'relay-auth')
            require(not r.failure,'retry-disabled')
            length=int(self.headers.get('Content-Length',0))
            require(0<length<8*1024*1024,'relay-body-size')
            raw=self.rfile.read(length)
            require(r.tag.encode() not in raw and (not r.key or r.key.encode() not in raw),'private-value')
            data=json.loads(raw)
            if self.path=='/shell':
                output=shell_process(r,data)
                self.send_response(200)
                self.send_header('Content-Type','application/json')
                self.end_headers()
                self.wfile.write(compact(output).encode())
                return
            if not oc:
                require(r.client=='pi' and self.path=='/v1/chat/completions','unsupported-route')
                require(self.headers.get('x-pi-isolation')=='active','missing-scope')
            if len(r.turns) >= 41:
                r.failure=('tool_limit','over-40')
                return self.send_error(400)
            raw,row=upstream_payload(r,data)
            stream=StreamDigest()
            start=NOW()
            if r.mock:
                lines=mock_lines(r)
                row['http']=200
            else:
                conn=connection(r)
                headers={'Content-Type':'application/json','Accept':'text/event-stream'}
                if r.key:
                    headers['Authorization']='Bearer '+r.key
                conn.request('POST',r.url.path.rstrip('/')+'/chat/completions',raw,headers)
                lines=conn.getresponse()
                row['http']=lines.status
                if lines.status!=200:
                    r.failure=('transport' if lines.status in (408,429) or lines.status>=500 else
                               'infra','http-'+str(lines.status))
                    return self.send_error(400)
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.send_header('Connection','close')
            self.end_headers()
            started=True
            for line in lines:
                parse_line(row,line,start,stream)
                if row['done']:
                    row['elapsed_s']=round(NOW()-start,6)
                self.wfile.write(line)
                if row['done']:
                    if not r.mock:self.wfile.write(b'\n')
                    break
            if not row.get('done'):
                r.failure=r.failure or ('transport','incomplete-sse')
            elif row.get('provider_error'):
                r.failure=r.failure or ('infra','provider')
        except Exception as e:
            if isinstance(e,Invalid):
                status,code='infra',str(e)
            elif row is not None and isinstance(e,TimeoutError) and NOW()>=r.deadline:
                status,code='timeout','case-timeout'
            elif row is not None and isinstance(e,(OSError,http.client.HTTPException)):
                status,code='transport',type(e).__name__
            else:
                status,code='infra',type(e).__name__
            r.failure=r.failure or (status,code)
            if not started:
                try:self.send_error(400)
                except OSError:pass
        finally:
            if conn:conn.close()


class Server(ThreadingHTTPServer):
    daemon_threads=True
    def handle_error(self,*args):self.run.failure=('infra','relay-error')


def observe(r,ev):
    kind=ev['type']
    if kind=='response' and ev.get('success') is False:
        r.failure=r.failure or ('infra','rpc-'+str(ev.get('command','unknown')))
        return True
    if kind=='message_end':
        m=ev.get('message',{})
        if m.get('role')!='assistant':return
        r.stop=m.get('stopReason')
        text=[]
        for part in m.get('content',[]):
            if part.get('type')=='text':text.append(part['text'])
            if part.get('type')=='toolCall':
                r.calls.append(dict(id=part.get('id'),name=part.get('name'),args=part.get('arguments',{}),
                    result='',is_error=True,blocked=True,exit_code=None,elapsed_s=None))
        r.answer='\n'.join(text)
    if kind=='tool_execution_end':
        call=next((x for x in reversed(r.calls) if x['id']==ev['toolCallId']),None)
        if call is None:
            call=dict(id=ev['toolCallId'],name=ev.get('toolName'),args=ev.get('args',{}))
            r.calls.append(call)
        output=ev.get('result')
        if not isinstance(output,dict):
            output={'content':[{'type':'text','text':str(output or '')}]}
        # Pi returns the file contents as a string here for read. Only a
        # structured command result can carry a shell exit code.
        details=output.get('structuredContent')
        exit_code=details.get('exit_code') if isinstance(details,dict) else None
        duration=ev.get('durationMs')
        txt='\n'.join(str(item.get('text','')) for item in (output.get('content') or [])
                      if isinstance(item,dict) and item.get('type')=='text')
        err=bool(ev.get('isError'))
        call.update(is_error=err,blocked=(duration is None and err) or txt.startswith('[ISOLATION]'),
                    result=txt,exit_code=exit_code,
                    elapsed_s=None if duration is None else round(duration/1000,6))
    return kind=='agent_settled'


def receive(proc,events):
    for line in proc.stdout:
        try:events.put(json.loads(line))
        except ValueError:events.put({'type':'invalid'})
    events.put(None)

def execute(r):
    r.start_utc_ms=time.time_ns()//1000000
    r.start=NOW()
    r.deadline=r.start+r.timeout
    proc=None
    try:
        args,env=prepare(r)
        r.server.run=r
        threading.Thread(target=r.server.serve_forever,args=(0.1,),daemon=True).start()
        proc=sp.Popen(args,cwd=r.work,env=env,stdin=sp.PIPE,stdout=sp.PIPE,
                      stderr=sp.PIPE if r.mock else sp.DEVNULL,start_new_session=True)
        events=queue.Queue()
        threading.Thread(target=receive,args=(proc,events),daemon=True).start()
        r.rpc=NOW()
        proc.stdin.write(compact(dict(id='p1',type='prompt',message=r.prompt)).encode()+b'\n')
        proc.stdin.flush()
        while True:
            remaining=r.deadline-NOW()
            if remaining<=0:raise queue.Empty
            ev=events.get(timeout=remaining)
            if ev is None:
                if r.mock:
                    print('Pi diagnostic',proc.poll(),proc.stderr.read(1100).decode('utf-8','replace').replace(r.tag,'[hidden]'),file=sys.stderr)
                r.failure=r.failure or ('infra','pi-exit')
                break
            if ev['type']=='invalid':
                r.failure=('infra','rpc-invalid-json')
                break
            if observe(r,ev):break
        if not r.failure:
            if len(r.calls)>40:r.failure=('tool_limit','over-40')
            elif not r.turns:r.failure=('infra','no-provider-request')
            elif not all(x['done'] for x in r.turns):r.failure=('transport','incomplete-sse')
            elif any(x.get('stop_reason')=='length' for x in r.turns):r.failure=('model_error','output-limit')
            elif r.stop!='stop':r.failure=('model_error','stop-'+str(r.stop))
    except queue.Empty:
        r.failure=r.failure or (('timeout','case-timeout') if r.turns else ('infra','no-provider-request'))
    except Exception as e:
        if r.mock:
            import traceback
            traceback.print_exc()
        r.failure=('infra',str(e) if isinstance(e,Invalid) else type(e).__name__)
    finally:
        r.end=NOW()
        r.end_utc_ms=time.time_ns()//1000000
        stop_process(proc)
        if proc is not None:
            for pipe in (proc.stdin,proc.stdout,proc.stderr):
                if pipe is not None:
                    pipe.close()
        for child in list(r.children):stop_process(child)
        if proc is not None:
            r.server.shutdown()
        r.server.server_close()

    return finish(r)


def finish(r):
    status,error=r.failure or ('ok',None)
    usage={}
    for k in ZERO:
        vals=[row.get(k) for row in r.turns]
        usage[k]=sum(vals) if vals and all(type(n) is int for n in vals) else None
    d=dict(case=r.case,profile=r.profile,context=r.context,
           status=status,error=error,answer=r.answer,calls=r.calls,
           turns=r.turns,stop_reason=r.stop,elapsed_s=round(r.end-r.start,6),
           start_utc_ms=r.start_utc_ms,end_utc_ms=r.end_utc_ms,
           rpc_s=round(r.end-r.rpc,6) if r.rpc else None,usage=usage,mock=r.mock,
           ttft_s=r.turns[0]['ttft_s'] if r.turns else None)
    if r.tag in compact(d) or (r.key and r.key in compact(d)):
        raise Invalid('private-value')
    file_write(r.out/'result.json',d)
    return d


