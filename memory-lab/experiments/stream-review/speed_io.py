"""Synthetic benchmark transport only. No bearer material crosses the signed helper."""
import json,subprocess,os,threading,select,time,re,atexit
from context import digest,enc,require,Stale,atomic,ROOT
import plan
from cases import BASE,TRIAL,rows
D=BASE.parent
LOG=D/'log';CACHE=D/'responses';CACHE.mkdir(exist_ok=True)
exec_path=__import__('pathlib').Path(os.environ.get('PROJ','/missing'))/'memory-lab/target/desk/YunXiOpenAI'
def now():return time.monotonic_ns()/1e6
class Pipe:
    def __init__(self,meter=False):
        self.meter=meter;self.p=None;self.lock=threading.Lock();self.sent=0
        atexit.register(self.close)
    def start(self):
        if self.p is not None:return
        argv=[D/'meter/YunXiMeter','--measure'] if self.meter else [exec_path,'--session']
        self.p=subprocess.Popen(argv,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
        if self.meter:
            ready=self.read(160)
            require(ready.get('ready'),'meter not authorized')
            print('meter authorized',round(ready['authMS']),'ms',flush=True)
    def read(self,timeout=65):
        require(select.select([self.p.stdout],[],[],timeout)[0],'timed out')
        line=self.p.stdout.readline(600000)
        require(line.endswith(b'\n'),'short pipe')
        return json.loads(line)
    def request(self,req,cold=False,stream=False):
        with self.lock:
            try:
                t=now();self.start()
                inp=dict(request=req,cold=cold,stream=stream) if self.meter else req
                start=now();self.p.stdin.write((enc(inp)+'\n').encode());self.p.stdin.flush()
                raw=self.read();self.sent+=1
                return raw,dict(seq=self.sent,open_ms=start-t,pipe_ms=now()-start,**raw.get('timing',{}))
            except Exception:
                self.close();raise
    def close(self):
        if self.p is not None:
            p=self.p;self.p=None
            p.stdin.close()
            try:p.wait(timeout=.3)
            except subprocess.TimeoutExpired:p.kill();p.wait()
            p.stdout.close()
local=threading.local()
def channel():
    if not hasattr(local,'conn'):local.conn=Pipe()
    return local.conn
class Calls:
    def __init__(self,tag,live=False,force=False,meter=None,cold=False):
        self.tag=tag;self.live=live;self.force=force;self.meter=meter;self.cold=cold
        self.start=now();self.events=[];self.used=set()
    def span(self,job,t,**x):
        self.events.append(dict(job=job,t=t-self.start,ms=now()-t,**x))
    def __call__(self,job,policy,data,check):
        require(job in ('plan','question','mixed','need','use','review','wake','counter','reply','joint_read'),'unknown phase')
        req=dict(model=plan.MODEL,instructions=policy,input='请仅输出 JSON。\n'+enc(data),store=False,
                 max_output_tokens=720,reasoning={'effort':'low'},text={'format':{'type':'json_object'}})
        require(len(req['input'])<7200 and not re.search('sk-proj-|/Users/|<system-reminder>',req['input']),'unsafe payload')
        key=digest(req);file=key+'.json'
        archives=[CACHE]
        if self.tag!='new':
            archives+=[((ROOT.parent/'live' if self.tag=='fresh' else ROOT) if job in ('plan','question','mixed') else TRIAL)/'qa/answers']
        if not self.force:
            for folder in archives:
                path=folder/file
                if path.exists():
                    t=now();x=check(json.loads(path.read_text()));self.span(job,t,via='cache',key=key)
                    return x
                if path.with_suffix('.invalid').exists():
                    self.span(job,now(),via='invalid',key=key);raise Stale(path.with_suffix('.invalid').read_text())
        require(self.live and os.getenv('SYNTHETIC_RUN')=='1','missing receipt')
        for n in range(2):
            t=now();meta=dict(via='api',key=key,attempt=n+1)
            try:
                conn=self.meter or channel()
                if self.cold and not self.meter:conn.close()
                packet,timefields=conn.request(req,self.cold,job=='reply')
                body=packet.get('body',{});status=packet.get('status')
                meta.update(timefields,status=status,usage=body.get('usage',{}))
                require(not packet.get('blocked') and status==200 and body.get('status')=='completed' and body.get('model')==plan.MODEL,'upstream')
                obj=json.loads(''.join(c['text'] for m in body['output'] for c in m.get('content',[]) if c['type']=='output_text'))
                result=check(obj)
                if not self.force:atomic(CACHE/file,obj)
                return result
            except (OSError,ValueError,TypeError,KeyError,Stale) as e:
                meta['failure']=str(e) if type(e)==Stale else type(e).__name__
                if n or meta.get('status') in (400,401,403):
                    raise Stale(meta['failure']) from e
            finally:self.span(job,t,**meta)
            time.sleep(1)
class Tracked:
    def __init__(self,m,c):self.inner=m;self.calls=c
    def get_at(self,*args):
        t=now()
        try:return self.inner.get_at(*args)
        finally:self.calls.span('snapshot',t)
def local_rank(call,rank,*args):
    start=now()
    try:return rank(*args)
    finally:call.span('rank',start)
