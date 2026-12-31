"""Route authorized candidates only. Evidence scores are local heuristics, never grants."""
import math
import re
from context import require
from facets import extract
from native_nl import tokenize

WEIGHTS = dict(S=.15,O=.20,A=.20,C=.15,G=.15,V=.15)
LIMITS = {'lookup':(.78,.25,.25),'advice':(.85,.35,.20),'ambient':(.92,.55,.12)}
CHANGE = re.compile(r'上次|那次|那天|后来改|改成|改过|换了|更正|不再|最新|最近一次|第一次|最后一次|还有效|还算数|到底|同名|另一[个位家]|从前|已经改|[0-9]{4}年')
TIME = re.compile(r'如果|要是|只要|除非|假如|一旦|之前才|仅限|才可以|才允许|必须先|有效期|截止|过期|到期|下个?月|本月|下周|明年|去年|明早|明天|每周|周[一二三四五六日天]|星期|原定|临时|约好|原计划|[0-9]+[点时]')
REF = re.compile(r'[他她它]们?|那个|那件事|刚才那个|照旧|老地方|这一次|还是那|同一个|那位|那边那个')
CONDITION = re.compile(r'如果|要是|除非|假如|一旦|才能|仅限|只在|只有.+才|情况下|前提|期间|限定|条件')
NEED = re.compile(r'正要|打算|准备|马上|正准备|决定|纠结|犹豫|怎么办|需要|应该|能不能|想不起|不记得|忘了|找不到|卡住|不行|帮我|怎么|好像漏|来不及|必须|提醒|约定|担心|打不[开上]|没法|[?？]')
HABIT = re.compile(r'习惯|通常|一般|平时|每次|一直|喜欢|常用|经常|固定')
PLAN = re.compile(r'打算|准备|计划|将要|预计|约好|预定')
# A label can narrow phrasing. A direct route never promotes past evidence to current fact.
def time_scope(note):
    if CONDITION.search(note):return 'condition'
    if PLAN.search(note):return 'plan'
    if HABIT.search(note):return 'habit'
    return 'past'


def weighted(values):
    valid=[(WEIGHTS[name],val) for name,val in values.items() if val is not None]
    require(bool(valid) and all(math.isfinite(v) and 0<=v<=1 for _,v in valid),'invalid support')
    return sum(w*v for w,v in valid)/sum(w for w,_ in valid)


def decide(text,mode,reason,pool,trace,signals,links):
    if not pool:
        return dict(route='plain',reason='empty',source=reason)
    require(0<len(pool)<=6 and len(trace)==len(pool) and
            [p['id'] for p in pool]==[s['id'] for s in trace] and
            len({p['id'] for p in pool})==len(pool),'unbound shortlist')
    require(mode in LIMITS and all(not signals[r['id']]['degraded'] for r in pool),'invalid signal')
    admit,drop,uncertain=LIMITS[mode]
    q=extract(text,tokenize(text))
    rows=[]
    for item,z in zip(pool,trace):
        note=item['text']
        v=signals[item['id']]
        matched=set(z['paths']) & {'lex','tree','sim'}
        anchors=z['anchors']
        focus=extract(note,tokenize(note))
        obj=q.get('object','')
        obj_shared=bool(obj and (obj in note or v.get('object_match')))
        # An explicit object has priority over the coarser lexical proxy.
        other=bool(obj and focus.get('object') and len(obj)>=2 and not obj_shared and
                   focus['object'] not in text and not (set(obj)&set(focus['object'])))
        act=q.get('action','')
        act_shared=bool(act and (act in note or (focus.get('action') and focus['action'] in text)))
        action_diff=bool(act and focus.get('action') and not act_shared and
                         not (set(act)&set(focus['action'])))
        time_risk=bool(TIME.search(text) or CONDITION.search(note) or PLAN.search(note))
        # Missing details remain unknown. Agreement of two current cues is a
        # proxy for an object, never proof of beneficiary, purpose or time.
        obj_score=1. if obj_shared else (.25 if other else .88 if anchors>=2 else None)
        action_score=1. if act_shared else (.20 if action_diff else None)
        implicit=mode=='ambient'
        value=(.80 if NEED.search(text) else .15) if implicit else (1. if mode=='lookup' else .93)
        support=dict(S=v['sim'],O=obj_score,A=action_score,C=1. if q.get('condition') and q['condition'] in note else None,
                     G=len(matched)/3,V=value)
        # Separation is measured against the closest competing record.
        margin=z['value']-max((t['value'] for t in trace if t['id']!=item['id']),default=z['value']-1)
        danger=bool(z['conflict'] or other or action_diff)
        uncertainty=dict(D=1.-min(1.,max(0.,margin)),M=sum(support[k] is None for k in 'OAC')/3,
                         K=float(danger),H=float(bool(z['context'] or REF.search(text))),P=1.-len(matched)/3)
        u=sum(w*uncertainty[k] for k,w in zip('DMKHP',(.30,.25,.20,.15,.10)))
        rows.append(dict(R=round(weighted(support),5),U=round(u,5),support=support,uncertainty=uncertainty,
                         conflict=danger,time_risk=time_risk,paths=len(matched)))
    top=rows[0]
    def finish(route,why):
        return dict(route=route,reason=why,R=top['R'],U=top['U'],dimensions=rows,
                    time=time_scope(pool[0]['text']) if route=='direct' else None)
    # Non-compensating checks prevent a high similarity from bypassing scope.
    if links or reason in ('linked_detail','bridge') or any(z['gain']>0 for z in trace):
        return finish('review','graph_link')
    if any(z['conflict'] for z in trace) or top['conflict']:
        return finish('review','scope_conflict')
    if CHANGE.search(text) or top['time_risk'] or reason=='time_or_change':
        return finish('review','temporal')
    if mode=='ambient':
        if len(pool)==1 and reason=='indirect' and not NEED.search(text) and not REF.search(text):
            # An isolated, weak topical hit without an actionable cue has low
            # present utility even if its full sentence embedding is close.
            utility=(top['R']+top['support']['V'])/2
            if utility<drop:
                return finish('plain','weak_background')
        # Check the whole permitted list. A weak first match can hide a
        # useful second one, especially when the user relies on prior turns.
        if all(z['context']==0 and z['anchors']<=1 for z in trace):
            return finish('plain','implicit_weak')
        lead=trace[0]
        other=trace[1:]
        # Both the current turn and recent history must independently support
        # the same detail. Keep the existing ranker's 0.53 separation margin.
        if (reason=='unique' and lead['support'] and top['paths']==3
                and lead['anchors']>=2 and lead['context']>=2
                and not any(z['anchors'] and z['context'] for z in other)
                and all(lead['value']-z['value']>=.53 for z in other)):
            return finish('direct','implicit_strong')
        return finish('review','ambient')
    if reason!='unique' or top['uncertainty']['H'] or not trace[0]['support']:
        return finish('review','context_or_rival')
    if trace[0]['anchors']<2 or top['paths']<3:
        return finish('review','limited_support')
    if top['R']<admit or top['U']>uncertain:
        return finish('review','uncertain')
    return finish('direct','corroborated')
