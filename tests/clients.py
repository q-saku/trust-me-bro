"""Offline CLI checks in an empty HOME. Fake responses on a loopback socket only."""
import os, sys, json, shutil, tempfile, subprocess, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
HERE=Path(__file__).resolve().parent
PROJECT=HERE.parent
RES=Path('/Applications/OpenCode.app/Contents/Resources')
OC=RES/'opencode-cli'
PI=Path(os.environ.get('PRECISE_PI_BIN', Path.home()/'.pi/agent/install/releases/1.11.0/node_modules/.bin/pi'))
OC=Path(os.environ.get('PRECISE_OC_BIN',OC))
MODEL='demo-model'
REMOTE='demo-provider'
def put(f,text):
    f.parent.mkdir(parents=True,exist_ok=True)
    f.write_text(text if isinstance(text,str) else json.dumps(text,ensure_ascii=False))
def probe(app='oc',provider=REMOTE,prompt='Исправь и проверь server.py',agent='precise',steps=None,answer='Готово',selected_model=MODEL,requested=False,deny=False,ledger=False):
    requests=[]
    class Mock(BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def do_POST(self):
            assert self.path=='/v1/chat/completions',self.path
            d=json.loads(self.rfile.read(int(self.headers['content-length'])))
            requests.append(d)
            n=len(requests)
            finish='stop'
            if n<=len(steps or []):
                name,args=steps[n-1]
                args=json.loads(json.dumps(args,ensure_ascii=False).replace('PROJECT_ROOT',str(work)))
                delta={'tool_calls':[{'index':0,'type':'function','id':'call_'+str(n),'function':{'name':name,'arguments':json.dumps(args,ensure_ascii=False)}}]}
                finish='tool_calls'
            else:delta={'content':answer}
            def chunk(d,why=None):
                m=dict(id='chatcmpl-demo'+str(n),model=MODEL,object='chat.completion.chunk',created=int(time.time()),
                    choices=[dict(index=0,delta=d,finish_reason=why)])
                if why:m.update(usage=dict(prompt_tokens=20,completion_tokens=3,total_tokens=23))
                return 'data: '+json.dumps(m,ensure_ascii=False)+'\n\n'
            out=(chunk({'role':'assistant'})+chunk(delta)+chunk({},finish)+'data: [DONE]\n\n').encode()
            self.send_response(200)
            self.send_header('Content-Type','text/event-stream')
            self.send_header('Content-Length',str(len(out)))
            self.end_headers();self.wfile.write(out)
    with tempfile.TemporaryDirectory(prefix='precise-test.',) as tmp:
        root=Path(tmp).resolve();home=root/'home'; home.mkdir()
        work=root/'project';work.mkdir()
        put(work/'server.py','old\n');put(work/'tests/test_server.py','test\n')
        if ledger:
            put(work/'server.py','VALUE=0\n')
            put(work/'tests/test_server.py','import unittest\nfrom server import VALUE\nclass Test(unittest.TestCase):\n    def test_change(self):\n        self.assertEqual(VALUE,1)\n')
        put(work/'.env','IGNORE\n');put(work/'node_modules/test.js','IGNORE\n')
        (work/'symlink').symlink_to(home)
        env=dict(HOME=str(home),XDG_CONFIG_HOME=str(home/'.config'),XDG_CACHE_HOME=str(home/'.cache'),
            XDG_STATE_HOME=str(home/'.local/state'),XDG_DATA_HOME=str(home/'.local/share'),PATH='/opt/homebrew/bin:/usr/bin:/bin',
            PI_CODING_AGENT_DIR=str(home/'.pi/agent'),PI_SKIP_VERSION_CHECK='1',PI_OFFLINE='1',OPENCODE_DISABLE_AUTOUPDATE='1',
            OPENCODE_DISABLE_MODELS_FETCH='1',OPENCODE_DISABLE_DEFAULT_PLUGINS='true',NO_PROXY='127.0.0.1,localhost',
            HTTP_PROXY='http://127.0.0.1:1',HTTPS_PROXY='http://127.0.0.1:1',LANG='en_US.UTF-8')
        with ThreadingHTTPServer(('127.0.0.1',0),Mock) as srv:
            threading.Thread(target=srv.serve_forever,daemon=True).start()
            url='http://127.0.0.1:'+str(srv.server_port)+'/v1'
            if app=='oc':
                conf=home/'.config/opencode'
                plugin=conf/'plugins'
                plugin.mkdir(parents=True)
                model=provider+'/'+MODEL
                p=dict(name='Mock',package='@ai-sdk/openai-compatible',settings=dict(baseURL=url),
                    models={MODEL:dict(name='Demo',limit=dict(context=262144,output=8192),capabilities=dict(tools=True,temperature=True,input=['text'],output=['text']))})
                agents={'title':dict(disabled=True)}
                if agent!='precise': agents[agent]=dict(mode='primary',model=model)
                put(conf/'opencode.json',dict(providers={provider:p},agents=agents,model=model,default_agent=agent))
                cmd=[OC,'run','--standalone','--auto','--agent',agent,'--model',model,'--title','local','--format','json',prompt]
            else:
                conf=home/'.pi/agent'
                plugin=conf/'extensions'
                plugin.mkdir(parents=True)
                put(conf/'settings.json',{'defaultProvider':provider,'defaultModel':MODEL,'packages':[]})
                put(conf/'models.json',dict(providers={provider:dict(baseUrl=url,api='openai-completions',apiKey='demo-local',models=[dict(id=MODEL,contextWindow=262144,maxTokens=8192)])}))
                cmd=[PI,'--no-session','--no-skills','--provider',provider,'--model',MODEL,'--tools','read,bash,edit,write','-p',prompt]
            client='pi' if app=='pi' else 'opencode'
            installer = (['/bin/sh', str(PROJECT/'install.sh')] if '--sh' in sys.argv
                         else [sys.executable, '-IB', str(PROJECT/'install.py')])
            extra=['--requested-command'] if requested else []
            subprocess.run([*installer,client,REMOTE+'/'+selected_model,'--han',*extra,'--apply'],
                           cwd=work,env=env,check=True,stdout=subprocess.DEVNULL)
            if deny:
                if app=='pi':
                    put(plugin/'zz-test-deny.js', "export default function no(pi) {pi.on('tool_call', e=> e.toolName==='bash'?{block:true,reason:'TEST DENY'}:undefined)}")
                else:
                    cmd.remove('--auto')
                    config=json.loads((conf/'opencode.json').read_text())
                    config['permission']={'shell':{'*':'allow','printf *':'deny'}}
                    put(conf/'opencode.json',config)
            try:
                cp=subprocess.run(cmd,cwd=work,env=env,capture_output=True,timeout=22)
            finally:srv.shutdown()
        output=(cp.stdout+cp.stderr).decode(errors='replace')
        if requested:
            assert cp.returncode in ((0,1) if app=='oc' else (0,)),output[-650:]
            return requests,(work/'server.py').read_text(),output
        if cp.returncode or not requests:print('return',cp.returncode,'calls',len(requests),output[-780:])
        assert cp.returncode==0 and len(requests)==1+len(steps or []),output[-650:]
        return requests,(work/'server.py').read_text(),output


def run(app,provider,agent,mode):
    prompt='Исправь и проверь server.py'
    if mode=='allow':prompt='[allow-han] Сохрани китайскую цитату'
    def write(s):return ('write',{'path':'server.py','content':s})
    if mode=='check':
        bad=({'path':'server.py','edits':[{'oldText':'ol','newText':'привет'},{'oldText':'d','newText':'\n𠀀'}]}
              if app=='pi' else {'path':'server.py','oldString':'old','newString':'\n中'})
        steps=[('edit',bad),write('中'),('read',{'path':'server.py'}),write('ok\n')]
    else:steps=[write('中文')]
    requests,text,out=probe(app,provider,prompt,agent,steps,'Ответ中','different-model' if mode=='model' else MODEL)
    assert 'Ответ中' in out,out[-225:]
    for req in requests:
        system='\n'.join(m['content'] for m in req['messages'] if m.get('role')=='system')
        mapped=mode not in ('skip','model')
        assert system.count('Файлы проекта на старте')==int(mapped), (app,mode,system[-350:],out[-550:])
        assert ('## Execution discipline' in system)==mapped
        if mapped:
            assert '- server.py\n- tests/test_server.py' in system
            assert 'node_modules/test.js' not in system
            assert '## Execution discipline' in system
            assert ('The client checks new edits' in system)==(mode=='check')
    if mode=='check':
        errors=[str(r['messages'][-1]) for r in requests[1:]]
        assert 'HAN_CHECK ·' in errors[0] and 'строка 2' in errors[0],errors[0][:310]
        if app=='pi':assert 'Фрагмент 2' in errors[0]
        assert 'HAN_CHECK ·' in errors[1] and 'old' in errors[2],errors
        assert 'QGUARD SUCCESS' in errors[3]
        assert text=='ok\n'
    else:
        assert 'HAN_CHECK' not in str(requests[-1]) and text=='中文'
    print(app,provider,agent,mode,len(requests),'OK')

def check_command(app):
    tool='run_requested_command' if app=='pi' else 'shell'
    for mode in ('ok','error','deny','extra'):
        command='false' if mode=='error' else 'printf CHECKED'
        args={'command':'printf UNEXPECTED'} if mode=='extra' else {}
        req,_,out=probe(app=app, prompt='Выполни один раз '+command+'. Скажи результат.',
                        steps=[(tool,args)], answer='FINAL_RESPONSE', requested=True,deny=mode=='deny')
        assert [x['function']['name'] for x in req[0]['tools']]==[tool]
        assert not req[0]['tools'][0]['function']['parameters']['properties']
        if mode in ('deny','extra'):
            assert len(req)==1 and 'Команда не запущена' in out and 'FINAL_RESPONSE' not in out
        else:
            assert len(req)==2 and req[1]['tools']==req[0]['tools'] and req[1].get('tool_choice')=='none' and 'FINAL_RESPONSE' in out
            result=str(req[1]['messages'][-1])
            assert ('exit=1' if mode=='error' else 'CHECKED') in result,result
        print(app,mode,len(req),'OK',flush=True)

def check_ledger(app):
    tool='shell' if app=='oc' else 'bash'
    test=(tool,{'command':'python3 -B -m unittest discover -s tests -v'})
    def edit(a,b):
        data={'oldString':a,'newString':b} if app=='oc' else {'edits':[{'oldText':a,'newText':b}]}
        return ('edit',{'path':'server.py',**data})
    read=('read',{'path':'server.py'})
    steps=[test,read,edit('VALUE=0','VALUE=1'),test,read,edit('VALUE=1','VALUE=2')]
    req,program,_=probe(app=app,steps=steps,ledger=True)
    view=[json.dumps(q['messages'],ensure_ascii=False) for q in req]
    assert program=='VALUE=2\n' and [s.count('[Факты unittest]') for s in view]==[0,0,0,0,1,1,2]
    assert 'до правок — 0/1 (код 1), после — 1/1 (код 0)' in view[4] and 'QGUARD' in view[4]
    assert 'после — нет подтверждения' in view[-1] and 'после — 1/1' not in view[-1].split('[Факты unittest]')[-1]
    assert req[-1]['messages'][:len(req[-2]['messages'])]==req[-2]['messages']
    print(app,'ledger OK',flush=True)

if __name__=='__main__' and sys.argv[1:2]==['--requested']:
    assert __debug__ and sys.argv[2:] in ([],['--sh'])
    for app in ('pi','oc'):
        check_command(app)
elif __name__=='__main__':
    assert __debug__ and sys.argv[1:] in (['--check'], ['--check','--sh'])
    for app in ('oc','pi'):
        check_ledger(app)
        run(app,REMOTE,'precise','check')
        run(app,REMOTE,'precise','allow')
        run(app,REMOTE,'precise','model')
        run(app,'other-provider','precise','skip')
        if app=='oc':run(app,REMOTE,'another','skip')
