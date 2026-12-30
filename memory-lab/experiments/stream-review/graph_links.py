"""Bounded second path for an unambiguous anchor and a related factual detail."""
import math
from association import grams,subject_conflict
from anchored import blocked
from wake import rank,propagate,features
from context import require

def expand(text,history,view,pool,signals,allowed,*,nodes=None):
    """At most one reciprocal, independently grounded edge, never authority on its own."""
    cues=grams(text);context=grams(' '.join(history))
    choices=[]
    for a,row in view.items():
        if not row['neighbors'] or not allowed(a) or blocked(row['text']):continue
        seed_keys=grams(row['text'])
        common=seed_keys & (cues|context)
        if not common or subject_conflict(text,row['text']):continue
        for e in row['neighbors']:
            b=e['id'];layer=e['layer'];weight=e['weight']
            if layer not in (1,2) or weight<.55 or a==b or b not in view or not allowed(b):continue
            other=view[b]
            if blocked(other['text']) or subject_conflict(text,other['text']):continue
            if max(len(row['text']),len(other['text']))>360:continue
            if not any(z['id']==a and z['layer']==layer and z['weight']==weight for z in other['neighbors']):continue
            extra=(grams(other['text'])&cues)-seed_keys
            if not extra:
                # A second signal is mandatory for separated characters in Chinese.
                hint=signals.get(b,{})
                if hint.get('g',0)<.55 or hint.get('cue',0)<.5:continue
                if nodes is None:
                    fragments=(features(text)[1]&features(other['text'])[1])-features(row['text'])[1]
                else:
                    from wake import pieces
                    letters=lambda s:pieces(s,[],None)[1]
                    fragments=(letters(text)&letters(other['text']))-letters(row['text'])
                if len(fragments)<3:continue
                extra={'fragment'}
            degree=sum(z['layer']==layer and z['id'] in view for z in row['neighbors'])
            gain=propagate(1.,weight,layer,degree)
            if gain<.32:continue
            strength=gain*(math.log1p(len(common))+.75*math.log1p(len(extra)))
            choices.append((strength,a,b,gain))
    if not choices:return pool,signals,[]
    _,a,b,gain=max(choices)
    ids=([a,b]+[x['id'] for x in pool if x['id'] not in (a,b)])[:6]
    scored=dict(signals)
    for k in (a,b):
        if k not in scored:
            _,s=rank(text,history,dict(kind='',cue=''),{k:view[k]},graph=False,nodes=nodes)
            if k not in s:return pool,signals,[]
            scored[k]=s[k]
        require(not scored[k]['degraded'],'unavailable linked detail')
    scored[b]=dict(scored[b],g=max(gain,scored[b]['g']),routes=sorted(set(scored[b]['routes'])|{'edge'}))
    return [view[k] for k in ids],{k:scored[k] for k in ids},[(a,b)]
