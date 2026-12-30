"""Isolated full conversations. The scoring module is not imported here."""
from cases import TRIAL,rows,Probe,batched,BASE
from context import require,enc,digest,Stale,atomic
from speed_io import channel,now
from plan import MODEL
from graph_first import chat
from applicable import CueSession
from collections import defaultdict,Counter
import os,sys,json,re,hashlib
G=BASE.parent/'graph'
TAGS=('locked','fresh','blind','new','casual')
def cases(tag):
    if tag=='casual':
        messages=json.loads((G/'casual.json').read_text())
        assert len(set(messages))==len(messages)==24
        return [dict(r,text=t,recent=[],context=[],q='casual'+str(i)) for i,(r,t) in
                enumerate(zip(rows(TRIAL/'new.inputs'),messages))]
    assert tag in TAGS
    return rows(TRIAL/(tag+'.inputs'))
def batches(tag):
    sessions=defaultdict(list)
    for x in cases(tag):sessions[x.get('session') or x['q']].append(x)
    return list(sessions.values())
def run_case(x,window,c):
    recent=x['recent'];prev=list(zip(recent,x['context'] or [None]*len(recent),strict=True))
    with Probe(x['book']) as m:
        before=m.db().read_bytes()
        require(hashlib.sha256(before).hexdigest()==x['book_hash'],'wrong snapshot')
        c.start=now()
        result=chat(m,x['text'],x['at'],x.get('session') or x['q'],prev,c,window)
        require(before==m.db().read_bytes(),'mutation')
    return dict(result,**{k:x[k] for k in ('q','no','book_hash') if k in x},events=c.events)
class Network:
    def __init__(self,run,slot,mode):
        self.folder=G/'receipts'/run;self.slot=slot;self.mode=mode;self.events=[];self.start=now()
    def __call__(self,job,policy,data,check):
        order=[e['job'] for e in self.events]+[job]
        require(order in (['review'],['reply'],['review','reply']),'budget exceeded')
        req=dict(model=MODEL,instructions=policy,input='请仅输出 JSON。\n'+enc(data),store=False,
                 max_output_tokens=720,reasoning={'effort':'low'},text={'format':{'type':'json_object'}})
        require(len(req['input'])<7200 and not re.search('sk-proj-|/Users/|<system-reminder>',req['input']),'unsafe payload')
        key=digest(req);path=self.folder/(self.slot+'-'+job+'.json')
        e=dict(job=job,key=key,via=self.mode,t=now()-self.start);self.events.append(e)
        start=now()
        try:
            if self.mode=='dry':
                obj=dict(i=0,scope='none',impact='none') if job=='review' else dict(use=False,reply='模拟回复')
            elif self.mode=='replay':
                response=json.loads(path.read_text());require(response['key']==key,'receipt mismatch');obj=response['obj']
            else:
                require(self.mode=='live' and os.getenv('SYNTHETIC_RUN')=='1' and not path.exists(),'online not allowed')
                # Exactly one upstream request. This adapter has no hidden retries or fallback.
                packet,fields=channel().request(req)
                body=packet.get('body',{})
                e.update(status=packet.get('status'),usage=body.get('usage',{}),**fields)
                require(not packet.get('blocked') and e['status']==200 and body.get('status')=='completed' and body.get('model')==MODEL,'provider failure')
                obj=json.loads(''.join(c['text'] for m in body['output'] for c in m.get('content',[]) if c['type']=='output_text'))
                atomic(path,dict(key=key,obj=obj))
            return check(obj)
        finally:e.update(ms=now()-start)
def batch(tag,name,mode,workers):
    run=name+'-'+tag
    path=G/'out'/(run+'.jsonl')
    if mode=='live':
        require(not path.exists(),'exists')
        (G/'receipts'/run).mkdir(exist_ok=False)
    def session(batch):
        w=CueSession()
        return [run_case(r,w,Network(run,str(r.get('no') or r['q']),mode)) for r in batch]
    out=[r for b in batched(batches(tag),session,workers) for r in b]
    assert len(out)==len(cases(tag))
    if mode=='replay':
        other=rows(path)
        for a,b in zip(out,other,strict=True):
            for field in ('q','no','book_hash','route','trace','reason','pool','offered','review','decision','allowed','pick','deliver','response','error'):
                require(a.get(field)==b.get(field),'replay drift '+field)
            require([e['key'] for e in a['events']]==[e['key'] for e in b['events']],'request drift')
    if mode=='live':
        with path.open('x') as f:
            for r in out:print(enc(r),file=f)
    print(mode,tag,len(out),Counter(r['route'] for r in out),Counter(r.get('error','ok') for r in out),Counter(r.get('reason') for r in out),flush=True)
if __name__=='__main__':
    mode,name,n,*tags=sys.argv[1:]
    assert mode in ('dry','live','replay') and re.fullmatch('[a-z0-9]+',name)
    for tag in tags:batch(tag,name,mode,int(n))
