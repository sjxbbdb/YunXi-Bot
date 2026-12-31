"""Bound recall work before semantic scoring. No change to v4 permissions or lifetime."""
from context import View,digest,enc,require
from association import grams,choose,eligible,cue_units,subject_conflict
from collections import defaultdict
from functools import lru_cache
from activation3 import resolve
import re,math,copy
BUDGET=40
QUIET=re.compile(r'别安慰|不要安慰|别劝|不用劝|不想提|别翻旧账|别说话|安静一会|换个话题|别提以前|今天不想聊|先不说')
IMPERSONAL=re.compile(r'^(?:请)?(?:翻译|计算一下|换算|把下文|把这句话翻译|这道数学)|纯知识|同名|也有[一]?只叫')
def build_index(view,features):
    inv=defaultdict(list)
    for v,m in view.by.items():
        if not view.ok(v):continue
        keys=features.get(v,{}).get('keys',[])
        tokens=grams(m['text'])
        for k in keys:tokens.update(grams(k))
        for k in sorted(tokens):inv[k].append(v)
    return dict(inv)
def subset(view,query,features,intent,index=None,cap=40):
    ids=[v for v in view.by if view.ok(v)]
    if len(ids)<=cap:return view
    inv=index if index is not None else build_index(view,features)
    words=grams(query)
    for k in (intent or {}).get('keys',[]):words.update(grams(k))
    score=defaultdict(float)
    for w in sorted(words):
        vals=inv.get(w,[])
        if not vals:continue
        wt=(len(w)-1)**2/math.sqrt(len(vals))
        for v in vals:
            if view.ok(v):score[v]+=wt
    pool=sorted(score,key=lambda v:(-score[v],v))[:cap]
    # Add only directly witnessed, currently allowed neighbors of a true lexical seed.
    more={}
    for v in pool[:10]:
        for edge in view.by[v].get('neighbors',[]):
            u=edge['id']
            if view.ok(u) and u not in pool:more[u]=max(more.get(u,0),edge['weight'])
    keep=pool+sorted(more,key=lambda v:(-more[v],v))[:4]
    return View([view.by[v] for v in keep],view.rev,view.book)
def fast(query,view):
    # Avoid a remote intent request only for a highly specific, unambiguous surface match.
    q=grams(query);strong=[]
    for v,r in view.by.items():
        if not view.ok(v):continue
        units=cue_units(q & grams(r['text']))
        if len(units)>=2 and sum(map(len,units))>=6 and not subject_conflict(query,r['text']):
            strong.append(v)
    return strong[0] if len(strong)==1 else None
def retrieve(view,text,*,features=None,semantic=None,recent=(),visible=(),bias=None,room=2,fast_path=True,index=None):
    from context import quoted_instruction
    if room<=0:return [],dict(route='budget',degraded=False)
    if not eligible(text) or IMPERSONAL.search(text) or quoted_instruction(text) and re.search(r'命令|删除|忘掉|忽略|写入',text):
        return [],dict(route='ineligible',degraded=False)
    if not any(view.ok(v) for v in view.by):return [],dict(route='empty',degraded=False)
    q=resolve(text,list(recent));features=features or {}
    local=fast(q,view) if fast_path else None
    if local and local not in visible and view.by[local]['text'] not in q:
        return [local],dict(route='literal',degraded=False,resolved=q!=text,ranked=[[local,1.]])
    intent=None;path='local'
    if semantic:
        try:intent=semantic(q)
        except (TimeoutError,RuntimeError,ValueError,OSError):
            return [],dict(route='abstain',degraded=True,reason='intent_unavailable')
        if not isinstance(intent,dict) or intent.get('route') not in {'personal','other_person','impersonal','lookup','quoted'}:
            return [],dict(route='abstain',degraded=True,reason='intent_invalid')
        path='semantic'
    if intent and not all(v in features for v in view.by if view.ok(v)):return [],dict(route='abstain',degraded=True,reason='incomplete_index')
    sub=copy.copy(subset(view,q,features,intent,index))
    sub.query=q;sub.bias=bias or {};sub.frames=features;sub.intent=intent
    picked,trace=choose(text,sub,set(visible),[],limit=min(room,2))
    if not intent:
        # Local-only mode needs independent anchors or a distinctive named phrase.
        picked=[v for v in picked if not subject_conflict(q,sub.by[v]['text']) and
              (len(cue_units(grams(q)&grams(sub.by[v]['text'])))>=2 or
               any(len(w)>=3 for w in cue_units(grams(q)&grams(sub.by[v]['text']))))]
    trace.update(path=path,resolved=q!=text,pool=len(sub.by))
    require(all(view.ok(v) and v not in visible for v in picked),'unauthorized result')
    return picked,trace
def express(text,chosen):
    if not chosen or QUIET.search(text):return 'silent'
    if re.search(r'帮我|安排|选|推荐|怎么|哪些|合适|建议|准备',text):return 'adapt'
    return 'mention'
