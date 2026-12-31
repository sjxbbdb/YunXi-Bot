"""No model, key, historical response or label enters this module."""
import math,re
from collections import Counter
from native_nl import tokenize
from .frames import extract
from .relations import text_features,independent,terms,OBSTACLE,NORM,PROVISION,when
from .network import Graph,signature
from .focus import track

LOOKUP=re.compile(r'还记得|来着|那次|以前|上回|之前|我说过|原先|过去|上次|按.*习惯|老规矩|惯常|平时|以往')
ENDED=re.compile(r'已经.{0,8}(?:好了|够了|解决|搞定|安排妥|决定)|找到了|找到.{1,16}了|够用|已经不用|不需要了|不再需要|不用.{1,8}了|不用再|没事了|收拾妥了|定好了|已经有了|这事结了')
PENDING=re.compile(r'还没|尚未|没找到|找不到|没有找到|可[是这]|但是|不过|仍然|又[坏丢]|还是.*不|新问题|接下来|却|还要|还得|还差|又得')
TASK=re.compile(r'挑|选|打算|正要|准备|先把|得先|得把|马上|犹豫|正想|临[时近]|怎么|应该|忘了|决定|担心|想.*[做用去拿找买带]|有[两个几]|和.{1,10}(?:都|各|哪)|[哪几谁].{0,8}[？?]|一[会儿]|总觉得|按.{1,6}(?:习惯|方式)|能不能|轮到|正好|要把|要给|要去|该|快要|接下来|眼看|正[准备在]|要[用做走拿送]')
GENERIC=re.compile(r'润色|帮我写|造句|翻译|改成.{0,8}(?:语气|文案|邀请|说法)|起个标题|科普|定义|属于哪|归在|是什么意思|从原理|一般人|通用的|不考虑我|别[再提]|别用.{0,4}记忆')
ADDRESS=re.compile(r'在哪里|在哪儿|搁哪|放哪|哪[个扇道].{0,6}[门口]|哪一[扇个]|哪边|什么位置|哪个位置|放在什么|从哪里')
ORDER=re.compile(r'先.{0,8}(?:什么|怎么|哪)|顺序|第一步|之前.{0,6}做')
RISK=re.compile(r'到期|有效期|更正|另一个|同名|临时|据说|改成|上次.*这次|后来改|取消|不再|取代|纠正|代[取领]|是否.*还|倒过来|相反|只有.*才|除非|如果|假如|换了|变了|(?:过敏|忌口|药物|转账|证件|密码)')
BLOCK=re.compile(r'不要(?:再)?提|别再提|先别提|不要用.*记录|不想回忆|不用回忆|别查记忆|无需回忆|不许提')
WEEK=re.compile('每(?:周|星期)([一二三四五六日天])')
TIME_BOUND=re.compile('曾经|当时|上次|上回|之前|去年|夏[季天]|冬[季天]|仅限|那次|只有|如果|第一次|除非|原定|约好|通常|每周|一旦')
def query_state(recent,text):
    stage=track(recent,text)
    # A preceding statement can establish a subject even when it was not a request.
    active=[]
    if not stage['transition']:
        for s in recent[-3:]:
            old=track([],s)
            if old['state']=='closed' or old['transition']:active=[]
            if old['state']!='closed' and not old['transition']:active.append(s)
    if stage['active']:active=stage['active'][-3:]
    if stage['state']=='closed':active=[]
    stage['anchors']=active
    return stage

def incompatible(q,n):
    # Role and action mismatch are caution signals, not permission denials.
    qd=set(q['actions']);nd=set(n['actions'])
    if q['people'] and n['people'] and q['people'].isdisjoint(n['people']):return '人物不同'
    if ('盛装' in qd and not qd&{'餐饮','购买'} and '餐饮' in nd and '盛装' not in nd):return '当前动作与旧用途不同'
    if qd&{'接人'} and '通行' in nd and not nd&{'接人','调度'}:return '会合与日常路线不同'
    if qd and nd and qd.isdisjoint(nd):return '用途缺少共同依据'
    return ''

def features(text):
    words=tokenize(text)
    return text_features(text,words),extract(text,'',words)

def match(graph,x,i,f,query,qframe,prior,weights,paths,df,mode,reason,structured):
    item=x['notes'][i-1];node=graph.nodes[i];note=node.text;t=x['text'];nf=node.features
    shared=independent(nf['terms']&query['terms'])
    history=independent((nf['terms']&prior['terms'])-query['terms'])
    words=sorted(nf['words']&query['words'])
    anchors=max(item.get('anchors',0),len(shared));prev=max(item.get('context',0) if f['anchors'] else 0,len(history))
    rarity=sum((1. if len(s)==2 else 1.35 if len(s)==3 else 1.65)/math.sqrt(df[s]) for s in shared[:5])
    shared_act=set(query['actions']).intersection(nf['actions'])
    both=set(prior['actions']).intersection(nf['actions'])
    # Correlated indicators receive capped contributions, not independent votes.
    score=.56*min(4,anchors)+.48*min(3.6,rarity)+.22*min(3,len(words))
    score+=.39*min(4,prev)+.17*min(3,len(history))
    score+=.19*min(4,max(0,item.get('rank',0)))+.10*min(3,len(item.get('paths',[])))
    if reason=='unique' and i==1:score+=.57
    if not anchors and not prev:score-=.6
    cue=None;limits=[];risks=[]
    if structured:
        cue=incompatible(query,nf)
        if cue:risks.append(cue)
        score+=min(1.22,weights[i])
        if cue and cue!='用途缺少共同依据':score-=1.7
        elif cue and not both:score-=.4
        if node.frame['condition'] or node.frame['negation'] or TIME_BOUND.search(note):
            limits.append('保留原文条件、否定及时间')
        week=WEEK.search(note)
        if week and re.search('今天|明天|今晚|星期|周[一二三四五六日天]',t):
            same=when(t,x['at'])=='一二三四五六日天'.index(week[1])%7 if week[1]!='天' else when(t,x['at'])==6
            if same:
                score+=.48;limits.append('星期吻合，日程仍非保证')
            else:
                score-=.55 if mode=='lookup' else 1.1;risks.append('周期不同')
        if NORM.search(note):score+=.28
        if OBSTACLE.search(t) and PROVISION.search(note) and (anchors or prev):
            score+=.36
        if ADDRESS.search(t) and re.search('门|口|在|路|里面|上面|底|柜|旁|位置|放|收|里|侧|箱',note):score+=.27
        if ORDER.search(t) and re.search('先|再|然后|才|到时|之前',note):score+=.25
        if len(query['people'])>1 or len(nf['people'])>1:risks.append('角色需核对')
        if RISK.search(note) or RISK.search(t):risks.append('条件或状态变化')
        if graph.follow(('note',i),'possible_revision'):risks.append('可能更正')
        if node.frame['beneficiary'] and qframe['beneficiary']:
            if set(qframe['beneficiary'])&set(node.frame['beneficiary']):score+=.35
            elif not (set(qframe['beneficiary'])|set(node.frame['beneficiary']))&set('我他她你您'):
                score-=.6;risks.append('受益人待核实')
        if node.frame['kind'] in ('past','plan','condition','habit'):
            limits.append(node.frame['kind'])
    if not structured:score+=min(1.22,weights[i])
    if anchors and prev:score+=.25
    if not shared and not anchors and prev and mode=='ambient' and not TASK.search(t) and not OBSTACLE.search(t):score-=.32
    return dict(i=i,score=round(score,5),now=anchors,context=prev,shared=shared,old=history,terms=words,
                same_action=sorted(shared_act),context_action=sorted(both),risk=risks,limits=limits,paths=paths[i],
                kind=node.frame['kind'],relation_score=round(weights[i],4))

def judge(x,graph=None,variant='full'):
    if not x['text'].strip() or len(x['notes'])>6:raise ValueError('invalid query')
    if graph is None:graph=Graph(x['at'],x['rev'],x['notes'])
    graph.check(x['at'],x['rev'],x['notes'])
    structured=variant not in ('lexical','no_frame')
    stateful=variant not in ('lexical','no_focus')
    links=variant not in ('lexical','no_edges')
    text=x['text'];reason=x.get('reason','unranked')
    f=query_state(x['recent'],text) if stateful else dict(state='unknown',needs=[],anchors=x['recent'],signals=[],reopened=False)
    mode=x.get('mode') or ('lookup' if LOOKUP.search(text) else 'advice' if 'answer' in f['needs'] or re.search('[？?]',text) else 'ambient')
    q,qf=features(text)
    prior,_=features('，'.join(f['anchors']))
    weight,paths=graph.bind(q,prior['terms'],links)
    df=Counter(s for n in graph.nodes.values() for s in n.features['terms'])
    stats=[match(graph,x,i,f,q,qf,prior,weight,paths,df,mode,reason,structured) for i in graph.candidates()]
    by_rank=sorted(stats,key=lambda z:(-z['score'],z['i']))
    if not by_rank or BLOCK.search(text):
        return dict(bound=signature(x),pick=0,why='无权使用或本轮无候选',route='plain',strict=True,stats=[],focus=f)
    h=by_rank[0];gap=h['score']-(by_rank[1]['score'] if len(by_rank)>1 else 0)
    n=h['now'];p=h['context'];score=h['score']
    # Need gates differ for explicit recall, help and unsolicited reminders.
    obstacle=bool(OBSTACLE.search(text))
    acting=bool(TASK.search(text) or obstacle or f['needs'])
    completed=stateful and not f['reopened'] and (f['state']=='closed' or (ENDED.search(text) and not PENDING.search(text) and not re.search('？|[?]',text)))
    supplied=bool(GENERIC.search(text)) and not LOOKUP.search(text)
    unique=reason=='unique'
    threshold={'lookup':2.05,'advice':2.9,'ambient':3.55}[mode]
    if mode=='ambient' and not acting:threshold+=.6
    if mode=='ambient' and p and n:threshold-=.43
    if mode=='ambient' and not n:threshold+=.35
    if reason=='resource':threshold+=.15
    if mode=='lookup' and unique:threshold-=.28
    if reason=='indirect':threshold+=1.65
    if reason=='unranked':threshold-=.63
    if mode=='ambient' and reason in ('rivals','separate_anchors') and p and not n:threshold+=.45
    if structured and h['risk'] and h['risk'][0] in ('当前动作与旧用途不同','会合与日常路线不同'):threshold+=1.5
    pick=h['i'] if score>=threshold and n+p>0 else 0
    why='线索支持当前需要' if pick else '未达到当前用途的证据要求'
    if stateful and completed and mode=='ambient':
        pick=0;why='事项已经结束'
    if supplied and stateful:
        pick=0;why='当前另有任务'
    if reason=='indirect' and mode=='ambient' and not (h['same_action'] and acting and n>=2):
        pick=0;why='仅间接关联'
    # Keep a predeclared narrow path for comparison with the wider evidence policy.
    narrow_none=not pick and mode=='ambient' and reason=='indirect'
    narrow_one=pick==1 and unique and mode=='lookup' and x.get('trigger')=='context_or_rival'
    strict=bool(narrow_one or narrow_none)
    uncertain=bool(h['risk'] or gap<.85 or (not n and p))
    strong=bool(pick and not uncertain and n>=3 and score>=threshold+1.6
                and (unique or gap>=1.85) and (mode=='lookup' or (mode=='advice' and h['same_action'] and n>=4)))
    weak=bool(not pick and mode=='ambient' and (completed or
              (score<=threshold-1.5 and max(r['now'] for r in stats)<=1 and not p and not acting)))
    permitted=strict or strong or weak
    route=('direct' if pick else 'plain') if permitted else 'review'
    graph.check(x['at'],x['rev'],x['notes'])
    return dict(bound=signature(x),pick=pick,route=route,strict=strict,why=why,focus=f,stats=by_rank,threshold=round(threshold,3),
                margin=round(gap,5),signals=dict(strong=strong,weak=weak,closed=bool(completed),mode=mode))

def release(x,graph,decision):
    """No unselected text goes to the mock answerer. Escalation cannot be accepted here."""
    graph.check(x['at'],x['rev'],x['notes'])
    if decision.get('bound')!=signature(x) or decision!=judge(x,graph):
        raise ValueError('altered choice or context')
    if decision.get('route')=='plain' and decision.get('pick')==0:return None
    if decision.get('route')!='direct' or type(decision.get('pick'))!=int or decision['pick'] not in graph.nodes:
        raise ValueError('separate review or invalid decision')
    node=graph.nodes[decision['pick']]
    return dict(quote=node.text,at=node.at,scope=node.frame['kind'],limits=decision['stats'][0]['limits'])
