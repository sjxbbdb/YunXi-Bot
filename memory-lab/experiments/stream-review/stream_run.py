"""Isolated end-to-end timing. No answer keys or scoring modules."""
from stream_io import Turn,Pipe,ROOT,visible
from scope_run import ReadOnly,load,ident,chat,require,atomic,enc,G,CueSession,now
from context import Stale
from concurrent.futures import ThreadPoolExecutor,as_completed
from collections import defaultdict,Counter
import os,sys,json,hashlib,threading,time,queue
from graph_bench import MODEL

def process(x,w,call):
    finished=False
    try:
        call.start(x['text'])
        prev=list(zip(x['recent'],x.get('context') or [None]*len(x['recent']),strict=True))
        with ReadOnly(x['book']) as m:
            db=m.db()
            snap=db.read_bytes()
            require(hashlib.sha256(snap).hexdigest()==x['book_hash'],'wrong book')
            call.unchanged=lambda:require(db.read_bytes()==snap,'changed or revoked')
            result=chat(m,x['text'],x['at'],x.get('session') or ident(x),prev,call,w,demand=True)
            call.unchanged()
            result['inner_ms']=result['wall']
            if result.get('response') and not result.get('degraded') and not result.get('error'):
                result['stream']=call.finish(result['response'])
                result['wall']=result['stream']['complete_ms']
                finished=True
            else:result['wall']=now()-call.origin
        return dict(result,**{k:x[k] for k in ('q','no','book_hash') if k in x},events=call.events,
                    frames=call.frames,attempts=call.attempts,lane=call.lane,sent=call.origin)
    finally:
        if not finished:call.paint('cancel')
        call.ui.release(call.id)

def batch(tag,ui,wire,lanes,abort):
    run='demand-'+tag
    dest=G/'out'/run
    rec=G/'receipts'/run
    dest.mkdir(exist_ok=False)
    rec.mkdir(exist_ok=False)
    ins=load(tag)
    groups=defaultdict(list)
    for x in ins:groups[x.get('session') or ident(x)].append(x)
    free=queue.Queue()
    for lane in lanes:free.put(lane)
    def session(group):
        w=CueSession()
        lane=free.get()
        try:
            for x in group:
                if abort.is_set():return
                turn=Turn(wire,ui,lane,run,ident(x))
                r=process(x,w,turn)
                atomic(dest/(ident(x)+'.json'),r)
                if r.get('error'):
                    print('abnormal',run,ident(x),r['error'],[e.get('status') for e in turn.events],flush=True)
                    if any(e.get('status') in (401,403,429) for e in turn.events):
                        abort.set();return
        except Exception:
            abort.set()
            raise
        finally:free.put(lane)
    with ThreadPoolExecutor(max_workers=len(lanes)) as ex:
        tasks=[ex.submit(session,g) for g in groups.values()]
        count=0
        for task in as_completed(tasks):
            task.result()
            n=len(list(dest.glob('*.json')))
            if n//24>count:
                count=n//24
                print(tag,n,'finished',flush=True)
    require(not abort.is_set(),'stream interrupted')
    rs=[json.loads((dest/(ident(x)+'.json')).read_text()) for x in ins]
    with (G/'out'/(run+'.jsonl')).open('x') as f:
        for r in rs:print(enc(r),file=f)
    print('live',tag,len(rs),Counter(r.get('error','ok') for r in rs),sum(len(r['attempts']) for r in rs),'retries',flush=True)

class Sim:
    """Fragmented offline protocol fixtures. No transport, no persistence."""
    def register(self,id):self.items=queue.Queue()
    def release(self,id):pass
    def get(self,id):return self.items.get_nowait()
    def send(self,request,id,stream,**kwargs):
        parts=['{"use":f','alse,"rep','ly":"','你','好，','测试','。"}'] if stream else ['{"i":0,"why":"no_help"}']
        if stream:
            for i,chunk in enumerate(parts):
                self.items.put(dict(event='delta',seq=i+1,at=now(),delta=chunk))
        self.items.put(dict(event='end',status=200,timing=dict(completed_at=now(),fragments=len(parts)),
            body=dict(model=MODEL,status='completed',output=[dict(content=[dict(type='output_text',text=''.join(parts))])])))
def smoke():
    with Pipe(ROOT/'ui/Display') as ui:
        def one(i):
            x=load('locked')[i]
            r=process(x,CueSession(),Turn(Sim(),ui,i,'smoke',ident(x),output=False))
            assert r['response']=='你好，测试。' and r['stream']['frames']==4 and not r['deliver']
            return (r['route'],round(r['wall'],1))
        with ThreadPoolExecutor(max_workers=11) as ex:print('UI offline',list(ex.map(one,range(11))))
def live():
    require(os.environ.get('SYNTHETIC_RUN')=='1','not authorized')
    require(not list((G/'receipts').glob('demand-*')),'already started')
    require((ROOT/'frozen.sha256').is_file(),'not frozen')
    print('Waiting for native authorization',flush=True)
    with Pipe(ROOT/'meter/YunXiStream','--stream') as wire,Pipe(ROOT/'ui/Display') as ui:
        print('native streaming ready',flush=True)
        abort=threading.Event()
        def series(tags,lanes):
            for tag in tags:batch(tag,ui,wire,lanes,abort)
        with ThreadPoolExecutor(max_workers=2) as ex:
            a=ex.submit(series,('locked','fresh','blind','new'),range(8))
            b=ex.submit(series,('holdout','novel'),range(8,11))
            a.result();b.result()
if __name__=='__main__':
    if sys.argv[1:]==['--offline']:smoke()
    elif sys.argv[1:]==['--live']:live()
    else:raise SystemExit('use --offline to test with no model calls')
