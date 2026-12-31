"""Single host decision for the first stage of answerability checks.

judge.py is a byte-identical baseline, used only to recover retrieval features.
No baseline release, prompt or answer is called on this path.
"""
import math
from .network import Graph,signature
from .judge import judge as baseline
from .evidence import assess,read_need,STYLE

FLAGS={'conflict','trace_conflict','time_risk'}
VALUES={'object_score','action_score','condition_score'}

def validate_guard(note):
    g=note.get('guard')
    if g is None:return None
    if not isinstance(g,dict) or set(g)!=FLAGS|VALUES:
        raise ValueError('incomplete guard')
    if any(type(g[f]) is not bool for f in FLAGS):
        raise ValueError('guard flag missing')
    if any(g[k] is not None and (type(g[k]) not in (float,int)
            or not math.isfinite(g[k]) or not 0<=g[k]<=1) for k in VALUES):
        raise ValueError('invalid support')
    return g

def risks(x,s,g):
    flags=[]
    if g is None or not x.get('trigger'):return ['缺少上游核对信息']
    # Neither a high similarity nor a reranker can undo upstream uncertainty.
    if x['trigger']=='scope_conflict':flags.append('上游范围冲突')
    if g['conflict'] or g['trace_conflict']:flags.append('候选冲突')
    if g['object_score'] is not None and g['object_score']<=.25:flags.append('对象冲突')
    if g['action_score'] is not None and g['action_score']<=.20:flags.append('动作冲突')
    if x['trigger']=='temporal' or g['time_risk']:flags.append('时间或条件待核对')
    if x['trigger'] not in {'scope_conflict','temporal','context_or_rival','limited_support','uncertain','ambient'}:
        flags.append('未支持的上游分支')
    return flags+list(s['risk'])

def judge(x,graph=None):
    if graph is None:graph=Graph(x['at'],x['rev'],x['notes'])
    graph.check(x['at'],x['rev'],x['notes'])
    guards=[validate_guard(note) for note in x['notes']]
    need=read_need(x)
    old=baseline(x,graph)
    proof=[]
    for s in old['stats']:
        i=s['i']
        e=assess(need,graph.nodes[i],s)
        e['risk']=risks(x,s,guards[i-1])
        proof.append(e)
    first=proof[0] if proof else None
    before=old['pick']
    control=old['route']
    if control=='direct':
        g=guards[before-1]
        if not g or x.get('trigger')=='scope_conflict' or g['conflict'] or g['trace_conflict']:
            control='review'
    def finish(pick,route,why):
        if route=='direct' and not (first and first['state']=='answer' and not first['risk'] and
                                    first['span'] and first['i']==pick==before):
            raise ValueError('no supported direct evidence')
        if route=='plain' and pick:raise ValueError('plain with evidence')
        return dict(bound=signature(x),pick=pick,route=route,why=why,guard_route=control,
                    old_pick=before,old_route=old['route'],slot=need.slot,mode=need.mode,
                    evidence=proof)
    if not first:return finish(0,'plain','当前不允许引用或无授权候选')
    if need.task or need.general:
        # An instruction to translate or rephrase current input is self-contained.
        clear=need.general or bool(STYLE.search(need.text)) or not need.slot
        return finish(0,'plain' if clear else 'review','通用任务无需注入个人记忆')
    if not before:
        if old['strict'] and old['route']=='plain' and x.get('reason')=='indirect':
            return finish(0,'plain','间接联想，沿用保守静默')
        return finish(0,'review','未主动选取，保留复核')
    if first['i']!=before:raise ValueError('first-stage ranking drift')
    if first['state'] in ('irrelevant','unknown'):
        return finish(0,'review',first['why'])
    if first['risk']:
        return finish(before,'review','待核实 '+ '、'.join(first['risk']))
    if first['state']!='answer':
        return finish(before,'review',first['why'])
    if any(e['state']=='answer' for e in proof[1:]):
        return finish(before,'review','多条原文可能回答，不按分数自动放行')
    if old['route']=='direct' and control=='direct':
        return finish(before,'direct',first['why'])
    return finish(before,'review','存在原文支持，原排序仍需复核')

def release(x,graph,decision):
    graph.check(x['at'],x['rev'],x['notes'])
    if signature(decision)!=signature(judge(x,graph)):
        raise ValueError('stale or forged choice')
    if decision['route']=='plain':return None
    if decision['route']!='direct':raise ValueError('review required')
    i=decision['pick'];node=graph.nodes[i];first=decision['evidence'][0]
    a,b=first['span']
    if not 0<=a<b<=len(node.text):raise ValueError('invalid support offsets')
    return dict(i=i,quote=node.text[a:b],span=[a,b],at=node.at,
                scope=node.frame['kind'],revision=graph.rev,source_digest=signature(x['notes'][i-1]))
