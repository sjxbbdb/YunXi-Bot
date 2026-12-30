"""Live and replay modes for sealed synthetic conversations. No answer key imports."""
import os,sys,hashlib,json,copy,time,threading,re
from collections import Counter,defaultdict
from concurrent.futures import ThreadPoolExecutor,as_completed
from graph_bench import G, Network, cases, rows, now, TRIAL
from graph_first import chat
from context import require, atomic, enc
from applicable import CueSession
from runner import Probe
from vector_memory import Indexed

class ReadOnly(Indexed, Probe):
    pass

def load(tag):
    if tag in ('holdout','novel'):
        return rows(TRIAL/(tag+'.inputs'))
    return cases(tag)

def ident(x):
    return str(x.get('q') or x['no'])

def one(r,c,w,assess=True,demand=False):
    prev=list(zip(r['recent'],r.get('context') or [None]*len(r['recent']),strict=True))
    with ReadOnly(r['book']) as m:
        before=m.db().read_bytes()
        require(hashlib.sha256(before).hexdigest()==r['book_hash'],'unexpected ledger')
        c.start=now()
        res=chat(m,r['text'],r['at'],r.get('session') or ident(r),prev,c,w,assess=assess,demand=demand)
        require(before==m.db().read_bytes(),'snapshot changed')
    return dict(res,**{k:r[k] for k in ('q','no','book_hash') if k in r},events=c.events)

def batch(tag,mode,workers,variant='scope'):
    require(tag in ('locked','fresh','blind','new','casual','novel','holdout'),'tag')
    require(mode in ('live','replay','dry') and variant in ('scope','control','demand'),'mode')
    run=variant+'-'+tag
    dest=G/'out'/run
    rec=G/'receipts'/run
    if mode=='live':
        require(os.environ.get('SYNTHETIC_RUN')=='1','not live')
        dest.mkdir(exist_ok=False)
        rec.mkdir(exist_ok=False)
    completed=0
    groups=defaultdict(list)
    inputs=load(tag)
    for r in inputs:
        require(re.fullmatch('[A-Za-z0-9_-]+',ident(r)),'bad id')
        groups[r.get('session') or ident(r)].append(r)
    require(len(set(map(ident,inputs)))==len(inputs),'duplicate slot')
    if mode=='replay':
        # Only the consolidated records and signed-helper receipts are packaged.
        ref_rows=rows(G/'out'/(run+'.jsonl'))
        replay={ident(x):x for x in ref_rows}
        require(len(ref_rows)==len(replay)==len(inputs) and set(replay)==set(map(ident,inputs)),
                'incomplete recorded run')
    halt=threading.Event()
    def session(group):
        w=CueSession()
        seq=[]
        for r in group:
            if halt.is_set():break
            slot=ident(r)
            c=Network(run,slot,mode)
            result=one(r,c,w,assess=variant=='scope',demand=variant=='demand')
            f=dest/(slot+'.json')
            if mode=='live':
                atomic(f,result)
                if any(e.get('status') in (401,403,429) for e in c.events):
                    halt.set()
            elif mode=='replay':
                ref=replay[slot]
                for field in ('route','local_route','gate','reason','revision','pool','review','offered','deliver','decision','allowed','response','error'):
                    require(ref.get(field)==result.get(field),'replay changed '+field)
                require([e['key'] for e in c.events]==[e['key'] for e in ref['events']],'request changed')
            seq.append(result)
        return seq
    out={}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        tasks=[ex.submit(session,b) for b in groups.values()]
        for task in as_completed(tasks):
            for z in task.result():
                out[ident(z)]=z
                if len(out)%24==0:print(run,len(out),Counter(a.get('error','ok') for a in out.values()),flush=True)
    require(len(out)==len(inputs),'incomplete series')
    if mode=='live':
        with (G/'out'/(run+'.jsonl')).open('x') as f:
            for r in inputs: print(enc(out[ident(r)]),file=f)
    print(mode,run,len(out),Counter(z['route'] for z in out.values()),Counter(z.get('error','ok') for z in out.values()),flush=True)

if __name__=='__main__':
    mode,variant,workers,*tags=sys.argv[1:]
    for tag in tags:batch(tag,mode,int(workers),variant)
