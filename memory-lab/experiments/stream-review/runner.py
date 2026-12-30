"""Read-only comparison. Uses no grading key, future message or answer label."""
import os,json,time,sys,hashlib
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
from context import ROOT,enc,Stale,require,atomic
from engine import Memory
import plan,union
PUBLIC=ROOT/'experiment'
def init(tag):
    if 'PROJ' in os.environ:
        plan.VAULT=Path(os.environ['PROJ'])/'memory-lab/target/desk/YunXiOpenAI'
    os.environ.update(MEMORY_SYNTHETIC_AUDIT='1',JOINT_REPLAY_LOG=tag)
def rows(path):
    return [json.loads(line) for line in path.read_text().splitlines()]
class Probe(Memory):
    get_at=union.Lab.get_at
    view=union.Lab.view
    def __init__(self,book):
        super().__init__(book,cloud=False,create=False)
    def cli(self,*p,**kw):
        require(len(p)==3 and p[0]=='--at' and p[2] in ('snapshot','activation-view','event-view','wake-view'),'read only')
        return super().cli(*p,**kw)
def old(m,r):
    result=union.runone(m,r,set(),plan.cloud,approval=None,alt=True)
    return dict(pick=next(iter(result['direct']),''),intent=result['intent']['read'],
                pool=result.get('direct_pool',result['shortlist']),initial=result['selected'],
                error=result.get('direct_error',''))
def one(d,mode):
    r=dict(no=1,at=d['at'],text=d['text'])
    start=time.monotonic()
    with Probe(d['book']) as m:
        before=hashlib.sha256(m.db().read_bytes()).hexdigest()
        try:
            if mode=='old':out=old(m,r)
            else:
                from wake import activate
                out=activate(m,r,d['recent'],plan.cloud)
        except Stale as ex:
            out=dict(pick='',error=str(ex),degraded=True)
        assert hashlib.sha256(m.db().read_bytes()).hexdigest()==before
    return dict(out,q=d['q'],book_hash=before,ms=round((time.monotonic()-start)*1000))
def batch(name,data,func,workers=7):
    init(name)
    dest=PUBLIC/name
    dest.mkdir(exist_ok=True)
    assert len(data)==len({d['q'] for d in data})
    with ThreadPoolExecutor(workers) as pool:
        fut={pool.submit(func,d):d['q'] for d in data if not (dest/(d['q']+'.json')).exists()}
        for i,f in enumerate(as_completed(fut),1):
            out=f.result()
            assert out['q']==fut[f]
            atomic(dest/(fut[f]+'.json'),out)
            if i%10==0 or i==len(fut):print(name,i,'of',len(fut),flush=True)
if __name__=='__main__':
    mode=sys.argv[1]
    assert mode in ('old','new')
    batch(mode,rows(PUBLIC/'inputs.jsonl'),lambda d:one(d,mode))
