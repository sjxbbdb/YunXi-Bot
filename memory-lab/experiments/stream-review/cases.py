"""Only simulation inputs. No targets, grading files or previous choices reach policy functions."""
import os,sys,hashlib,json
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
from context import ROOT,require,enc,Stale
from runner import PUBLIC,rows,Probe
from wake import prior
from need import frame
import plan
BASE=ROOT.parent.parent
OUT=BASE/'outputs'
TRIAL=BASE/'trial'
def setup(tag):
    plan.ROOT=TRIAL
    os.environ.update(MEMORY_SYNTHETIC_AUDIT='1',JOINT_REPLAY_LOG=tag)
    if os.environ.get('ALLOW_SYNTHETIC_LIVE')=='1':
        plan.VAULT=Path(os.environ['PROJ'])/'memory-lab/target/desk/YunXiOpenAI'
    else:
        plan.VAULT=TRIAL/'offline-only'
        os.environ['MEMORY_CACHE_ONLY']='1'
def read_one(p):return json.loads(p.read_text())
def daily(tag):
    original=rows(ROOT/'bench/check96.jsonl' if tag=='locked' else ROOT.parent/'live/bench/direct96.jsonl')
    before=rows(PUBLIC/(tag+'.jsonl'))
    assert len(original)==len(before)==96
    previous=[];session=None
    for n,(raw,d) in enumerate(zip(original,before,strict=True),1):
        assert raw['no']==n==d['no']
        if d['session']!=session:
            session=d['session'];previous=[]
        yield dict(no=n,at=raw['at'],text=raw['text'],recent=[s for s,k in previous],
                   context=[k for s,k in previous],book=d['book'],session=session,group=tag)
        if plan.gate(raw['text']):previous=[]
        else:previous=(previous+[(raw['text'],raw.get('created'))])[-3:]
def blind():
    data=rows(PUBLIC/'inputs.jsonl')
    require(len(data)==len({x['q'] for x in data})==240,'fixture size')
    return [dict(r,group='blind',context=[]) for r in data]
def frozen(r):
    if r['group']=='blind':return read_one(PUBLIC/'new'/(r['q']+'.json'))
    return rows(PUBLIC/(r['group']+'.jsonl'))[r['no']-1]
def batched(seq,fn,workers=7):
    results=[None]*len(seq)
    with ThreadPoolExecutor(workers) as pool:
        fut={pool.submit(fn,r):i for i,r in enumerate(seq)}
        for n,f in enumerate(as_completed(fut),1):
            results[fut[f]]=f.result()
            if n%20==0 or n==len(seq):print(n,'/',len(seq),flush=True)
    return results
def preflight(r):
    if plan.gate(r['text']):return 'blocked'
    try:return frame(r,r['recent'],plan.cloud)['step']
    except Stale as e:return str(e)
if __name__=='__main__':
    from collections import Counter
    setup('prepare')
    # No history or candidate content in this stage. Clock + user lines only.
    data=list(daily('locked'))+blind()
    assert len(data)==336
    print('probe',preflight(data[0]),flush=True)
    print(Counter(batched(data[1:],preflight)),flush=True)
