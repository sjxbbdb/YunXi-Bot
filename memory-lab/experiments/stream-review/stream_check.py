"""Offline proof of per-turn request identity, prefix history and clock order."""
from collections import defaultdict, Counter
from concurrent.futures import ThreadPoolExecutor
import json, sys, statistics
from scope_run import load,ident,rows,CueSession,G,Network,one,enc
from stream_io import visible,ReplyDecoder,MODEL,digest

class Audit(Network):
    def __call__(self,job,policy,data,check):
        req=dict(model=MODEL,instructions=policy,input='请仅输出 JSON。\n'+enc(data),store=False,
                 max_output_tokens=720,reasoning={'effort':'low'},text={'format':{'type':'json_object'}})
        if job=='reply':req['stream']=True
        obj=super().__call__(job,policy,data,check)
        self.events[-1].update(wire_key=digest(req))
        return obj

def check(tag):
    label='demand-'+tag
    by_session=defaultdict(list)
    inp=load(tag)
    results=rows(G/'out'/(label+'.jsonl'))
    assert len(set(map(ident,results)))==len(results)==len(inp)
    for x,r in zip(inp,results,strict=True):
        assert ident(x)==ident(r)
        by_session[x.get('session') or ident(x)].append((x,r))
    def validate(group):
        w=CueSession()
        for x,r in group:
            slot=ident(r)
            assert r['response'] and not r.get('error') and r['wall']==r['stream']['complete_ms']
            c=Audit(label,slot,'replay')
            obj=one(x,c,w,demand=True)
            for field in ('route','local_route','gate','reason','revision','pool','review','offered','deliver','decision','allowed','response','error'):
                assert obj.get(field)==r.get(field),(slot,field)
            for m,e in zip(c.events,r['events'],strict=True):
                rec=json.loads((c.folder/(slot+'-'+e['job']+'.json')).read_text())
                assert e['job']==m['job'] and e['via']=='live' and e['status']==200 and e['usage']['output_tokens']>0
                for field in ('wire_key','key'):assert m[field]==rec[field]==e[field]
                if e['job']=='review':
                    assert not rec['deltas'] and e['stream']==False
                    continue
                a=rec['deltas']
                t=r['stream']
                assert e['stream'] and len(a)==e['timing']['fragments'] and len(a)>0
                assert abs(t['model_done_ms']+r['sent']-e['timing']['completed_at'])<=0.001
                assert abs(t['first_delta_ms']-a[0][0])<=.001
                assert 0<=e['t']<=a[0][0]<=a[-1][0]<=t['model_done_ms']+.001
                assert t['first_delta_ms']<=t['ready_ms']<=t['first_ms']<=t['complete_ms']
                assert t['model_done_ms']<=t['complete_ms'] and t['early']==(t['first_ms']<t['model_done_ms'])
                frames=r['frames']
                dec=ReplyDecoder(bool(r['offered']))
                prev='';last=0;j=0
                for at,delta in a:
                    assert at>=last
                    last=at
                    text=dec.feed(delta)
                    if text!=prev and visible(text):
                        assert text.startswith(prev) and r['response'].startswith(text)
                        stamp,count=frames[j]
                        assert len(text)==count and at<=stamp+.001<=t['complete_ms']+.001
                        if not j:assert t['ready_ms']<=stamp<=t['first_ms']
                        else:assert frames[j-1][0]<=stamp and stamp>=t['first_ms']
                        prev=text;j+=1
                assert dec.finish(''.join(s for _,s in a))==rec['obj']
                assert t['chars']==len(prev) and prev==r['response'] and t['frames']==j==len(frames)
                assert t['text_ms']==frames[-1][0]
    with ThreadPoolExecutor(max_workers=5) as ex:list(ex.map(validate,by_session.values()))
    print(tag,len(results),'OK',flush=True)
    return results

def main(tags):
    group=[r for tag in tags for r in check(tag)]
    last={}
    for r in sorted(group,key=lambda x:x['sent']):
        lane=r['lane']
        assert 0<=lane<11 and r['sent']>=last.get(lane,0)-.001
        last[lane]=r['sent']+r['wall']
    print('turns',len(group),'lanes',len(last),'total seconds',round((max(last.values())-min(r['sent'] for r in group))/1000,3))
    for k in ('first_ms','complete_ms','chars','frames'):
        a=[r['stream'][k] for r in group]
        print(k,'mean',round(statistics.mean(a),4),'median',statistics.median(a),'p95',sorted(a)[(95*len(a)-1)//100],'max',max(a))
    print('multiple updates',sum(len(r['frames'])>1 for r in group),'first before last push',sum(r['stream']['first_ms']<r['stream']['text_ms'] for r in group))
    print('visible before response.completed',sum(r['stream']['early'] for r in group),'total deltas',sum(r['events'][-1]['timing']['fragments'] for r in group))
    print('retry',sum(len(r['attempts']) for r in group),'route',Counter(r['route'] for r in group))
if __name__=='__main__':main(sys.argv[1:] or ['locked','fresh','blind','new','novel','holdout'])
