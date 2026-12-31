"""Bind answerability to the exact active Rust projection, never an archived prediction."""
from context import digest,require
from answerability import phase1
from answerability.network import Graph
from on_demand import time_scope

def narrow(text,at,rev,recent,mode,reason,pool,trace,gate):
    ids = [r['id'] for r in pool]
    require(len(ids)==len(set(ids)) and 1<=len(ids)<=6, 'invalid active set')
    notes=[]
    for item,tr,g in zip(pool,trace,gate['dimensions'], strict=True):
        require(item['id']==tr['id'], 'misaligned candidate')
        support=g['support']
        guard=dict(conflict=g['conflict'],trace_conflict=tr['conflict'],time_risk=g['time_risk'],
                   object_score=support['O'],action_score=support['A'],condition_score=support['C'])
        require(guard['conflict']==(tr['conflict'] or support['O']==.25 or support['A']==.20),
                'unbound conflict')
        notes.append(dict(text=item['text'],at=item['at'],authorized=True,
            categories=item['categories'],group=digest(item['group'])[:12],
            anchors=tr['anchors'],context=tr['context'],rank=tr['value'],
            similarity=support['S'],paths=tr['paths'],guard=guard,
            links=[[ids.index(n['id'])+1,n['layer'],n['weight']] for n in item['neighbors'] if n['id'] in ids]))
    x=dict(at=at,rev=digest([rev,ids]),notes=notes,text=text,recent=recent,mode=mode,
           reason=reason,trigger=gate['reason'])
    graph=Graph(at,x['rev'],notes)
    choice=phase1.judge(x,graph)
    route=choice['route']
    require(route in ('review','plain','direct'), 'untrusted route')
    if route=='direct' and choice['pick']!=1:
        route='review'
    if route!='review':
        release=phase1.release(x,graph,choice)
        if route=='direct':
            require(release['i']==1 and release['revision']==x['rev'] and
                    release['quote'] in pool[0]['text'],'proof changed')
    return dict(gate,route=route,prior_route='review',proof=choice['why'],
                time=time_scope(pool[0]['text']) if route=='direct' else None)
