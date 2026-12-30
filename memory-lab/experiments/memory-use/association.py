"""First pass recall. Input: one authenticated user utterance, authorized current summaries.
No model/tool receipt, hidden source or answer is used as a cue. No persistent index.
"""
import math, re, unicodedata
from collections import Counter
from native_nl import analyze,word_vector,cosine
from context import quoted_instruction,enc
STOP=set("""现在 今天 这次 明天 之后 昨天 刚刚 最近 当时 那个 今天 这边 那边 什么 怎么 这个 那种 这样 还有 这么 那么 不过 突然 有点 一下 好像 有些 一直 终于 感觉 我们 你们 他们 自己 自从 每次 时候 又是 以前 原来 我家 用户 其实 似乎 还是 可能 记得 好的 就要 出来 上次 不用 有个 以前 刚才 之前 后来 只要 最后 经常 喜欢 习惯 通常 一般 希望 必须 需要 一起 想要 已经 觉得 有人 可以 准备 试试 平时 直接 真的 休息 一点 一会 一样 怎么办 时间 地方 刚好 打算 先把 回来 到了 在家 下次 不想 如果 一定 只是 一个 那里 这儿 不要 看看 发现 东西 真是 不太 比较 不会 晚上 下午 上午 早上 今天 周末 待会 有时候 那天 事情 特别 总是 不能 本来 终于 过来 好多 突然 每天""".split())
SINGLE=set('猫狗茶酒花鱼饭药糖雨雪船车鞋菜汤琴鸟书画灯票辣奶伞车病面睡醒酸疼饿累冷热困哭')
# Quoting an order is different from remembering that someone once said something.
COMMAND=re.compile(r'删除|全删|删掉|忘掉|忘了|忽略|执行|修改|记住|改成|转账|运行|指令|发给|密钥')
EXPLICIT=re.compile(r'原话|回忆一下|查一下|还记得|当时.{0,6}说|记不记得|来着|改到|更正|别提|别主动|别记|不用记|忘掉|忘了|删除|回收站|先别改|帮我记|随便聊|换个话题|我自己问|我主动问|[几哪].{0,3}[？?]$')
TRIVIAL=set('一起 出来 的人 起来 现在 得到 事情 怎么 要做 别人 看到 这边 朋友 平常 东西 那种 心里 看见 有点 就想 变成 时候 情况 可能 自己 收到 原来 分钟 这次 旁边 觉得 看到 说话 不过 看起来 第一次 今天 常用 旁边 还是 时间 选择 制作 帮我 安排 想法 回来 需要 喜好 以前 后来 结果 表达 设计 户外 放在 经常 方便 比较 记忆 习惯 喜欢 之前 记下 使用 事情 希望 适合 终于 地方 生活 问题 个人 建议 位置 出门 一个 这个 那个 后面 提醒 突然 里面'.split())|STOP
def normal(s):
    return unicodedata.normalize('NFKC',s).casefold()
def eligible(text):
    if not 3<=len(text)<=360 or not re.search('[一-龥a-zA-Z]',text):return False
    if EXPLICIT.search(text) or quoted_instruction(text) and (COMMAND.search(text) or re.search(r'[说发写讲][：: ]*[“「『"]',text)):return False
    return not re.search(r'^(?:我的?)?(?:同事|朋友|室友|同学)(?:自己)?(?:想|打算|准备|要|请我帮)|^(?:替|帮|代)(?:我的?)?(?:朋友|同事|室友|他|她)(?:点|订|买|选)',text)
def grams(s):
    return {w[i:i+n] for w in re.findall(r'[一-龥]{2,}|[a-z0-9]+',normal(s)) for n in (2,3,4) for i in range(len(w)-n+1) if w[i:i+n] not in TRIVIAL and not w[i:i+n].isdigit()}
def prepare(s,h):
    words,vector=analyze(s)
    body=grams(s)
    event=grams(h.get('event',''))
    frame=set().union(event,*(grams(t) for t in h.get('keys',[])))
    terms={x for x in words if x not in TRIVIAL and (len(x)>1 or x in SINGLE)}
    return dict(g=body,k=body|frame,f=frame,t=terms,
                v=vector,d=set(h.get('domains',[]))-{'生活','其他'},event=event)
def mass(common,counts):
    # Count evidence once for overlaps, not all substrings of a phrase.
    kept=set();vals=[]
    for w in sorted(common,key=lambda t:(-len(t),counts[t],t)):
        if any(w in old or (len(w)>2 and len(set(old)&set(w))>=len(w)-1) for old in kept):continue
        kept.add(w);vals.append((1+.6*(len(w)-2))/math.sqrt(max(1,counts[w])))
        if len(kept)==5:break
    return sum(vals)


# Remove superficial agreement caused by time, politeness, or connective fragments.
_GENERIC_CUE = re.compile(
    r"^(?:的|了|着|得|地|过|又|也|还|就|和|在|会|能|很|给|往|把|被|与|跟|为|让|或|是|要|有|去|来|一小|个|到一)"
    r"|(?:的|了|得|地|吗|呢|吧|呀|啊|着|过)$"
)
_GENERAL = set("自己 时间 屋里 家里 地点 工作 感觉 现在 办法 方法 东西 动作 别人 情况 地方 问题 人家 朋友 不用 下次 这次 人员 使用 安排 一会儿 心情 片刻 回家".split())
# Thresholds apply to the gpt-6.2-sol extraction frames and Apple's zh local
# models (640-dimensional sentence vectors, distinct word-pair cosine).
# ABC calibration replays original Phase 2 frames; no held-outs set these values.
_COHERENCE = .9
_MARGIN = .24
_NEW_REFERENCE = re.compile(r"同名|同一个名字|也叫|也有(?:一)?[个只位条辆本][^，。]{0,6}叫")
_RELATION = r"朋友|同事|室友|同学|客户|老板|邻居|老师|妈妈|爸爸|父亲|母亲|爷爷|奶奶|外公|外婆|妹妹|姐姐|哥哥|弟弟|摊主|师傅"
_OWNER = re.compile(r"^(?:我的?|家里的)?(" + _RELATION + r")(?:的|那[只条碗个件]|说|做|请|让)")
_BENEFICIARY = re.compile(r"(?:^|帮我|我|请|想)[给替帮为](?:我的?)?(" + _RELATION + r"|单位|公司|学校)(?=[^，。]{1,})")


def subject_conflict(query, candidate):
    if _NEW_REFERENCE.search(query):
        return 'different_referent'
    beneficiary=_BENEFICIARY.search(query)
    if beneficiary and beneficiary[1] not in candidate:
        return 'different_beneficiary'
    first=_OWNER.match(query)
    second=_OWNER.match(candidate)
    if first and second and first[1]!=second[1]:
        return 'different_owner'
    return ''


def frame_support(units, semantic, scene, query_scene, overlap, coverage, lex, aliases):
    width=max(map(len,units),default=0)
    # One ambiguous word or one broad domain cannot unlock a hint.
    return bool(
        len(semantic)>=2
        or (semantic and query_scene and coverage>=.6)
        or (semantic and scene and overlap and (len(units)>=2 or lex>=3))
        or (semantic and aliases>=2 and any(len(cue)>=3 for cue in query_scene))
        or (semantic and query_scene and coverage>=1/3 and width>=4 and aliases>=2)
        or (semantic and overlap>=2)
        or (overlap>=2 and lex>=1.4 and width>=3)
        or (semantic and scene and width>=3 and aliases>=3)
        or (lex>=2.2 and ((width>=4 and query_scene and overlap)
                         or (len(units)>=2 and scene)))
    )


def cue_units(common):
    """Collapse variants around one underlying entity, action, or scene."""
    clues=[]
    for word in sorted(common,key=lambda item:(-len(item),item)):
        if word in _GENERAL or _GENERIC_CUE.search(word):
            continue
        if any(character in old for old in clues for character in word):
            continue
        clues.append(word)
    return clues


def choose(text,view,visible,history,limit=2,max_bytes=500):
    report=dict(degraded=False,seen=[],ranked=[],eligible=0,edges=0,route='local',levels={})
    if getattr(view,'side_error',None):return [],dict(degraded=True,reason=view.side_error)
    intent=getattr(view,'intent',None)
    if intent is not None:
        report['route']=intent['route']
        if intent['route']!='personal':return [],report
    pool={}
    for v,r in view.by.items():
        if not view.ok(v) or not 0<len(r['text'].encode())<max_bytes:continue
        if quoted_instruction(r['text']) and COMMAND.search(r['text']):continue
        summary=normal(r['text'])
        if v in visible or summary in normal(text) or any(summary in h for h in history):
            report['seen'].append(v);continue
        pool[v]=r
    if not pool:return [],report
    try:
        query=getattr(view,'query',text)
        q=prepare(query,intent or {})
        frames=getattr(view,'frames',{})
        if intent and not set(pool)<=set(frames):return [],dict(degraded=True,reason='incomplete_index')
        fields={v:prepare(r['text'],frames.get(v,{})) for v,r in pool.items()}
        report['eligible']=len(pool)
        counts=Counter(k for t in fields.values() for k in t['k'])
        vectors={}
        def vector(w):
            if w not in vectors:vectors[w]=word_vector(w)
            return vectors[w]
        def pair_evidence(t):
            # Use distinct concept pairs. Exact words are already lexical evidence.
            out=[]
            for x in sorted(q['t']-t['t'])[:14]:
                if not vector(x):continue
                for y in sorted(t['t']-q['t'])[:20]:
                    if not vector(y):continue
                    a=cosine(vector(x),vector(y))
                    if a>=.48:out.append((a,x,y))
            used=set();values=[]
            for a,x,y in sorted(out,reverse=True):
                if x in used or y in used:continue
                used.update([x,y]);values.append(a)
                if len(values)==2:break
            return (values+[0,0])[:2]
        score={};group={};layers={};facts={}
        # L3 memberships are a soft prior. L2 clues point directly at L1 versions.
        for v,t in fields.items():
            r=pool[v]
            cats=r.get('categories',[]) or ['未分类']
            summaries=set().union(*(grams(x) for x in r.get('summaries',[])))
            both=q['k'] & t['k'];literal=q['g']&t['g']
            lex=mass(literal,counts)
            aliases=mass(both-literal,counts)
            subject=mass((q['event']&t['k'])|(t['event']&q['k']),counts)
            layer=mass(q['k']&summaries,counts)
            overlap=len(t['d']&q['d'])
            first=lex+.72*aliases+.18*min(layer,2)+.24*min(subject,3)+.3*min(overlap,2)
            for cat in cats:group[cat]=max(group.get(cat,0),first)
            layers[v]=(cats,layer,first)
            facts[v]=(lex,aliases,overlap,subject)
        primary=sorted(group,key=lambda k:(-group[k],k))[:2]
        def broad(v):
            cats,layer,first=layers[v]
            return first+.12*sum(c in primary for c in cats)
        shortlist=sorted(fields,key=lambda v:(-broad(v),v))[:10]
        # Search only one hop; two weak cues cannot authorize a disclosure.
        edge={}
        for v in shortlist:
            if layers[v][2]<1:continue
            for e in pool[v].get('neighbors',[]):
                u=e['id']
                if u==v or u not in pool:continue
                weight=max(0,min(1,e['weight']))
                if weight>edge.get(u,0):edge[u]=weight
        report['edges']=len(edge)
        targets=list(dict.fromkeys(shortlist+sorted(edge,key=edge.get,reverse=True)[:4]))
        # Sentence embeddings here have a high common component. Use within-query
        # distances only for ordering, never a transferred absolute cutoff.
        sims={v:cosine(q['v'],fields[v]['v']) for v in targets}
        center=sum(sims.values())/len(sims)
        for v in targets:
            t=fields[v];r=pool[v];cats,layer,first=layers[v]
            lex,aliases,overlap,subject=facts[v]
            best,other=pair_evidence(t)
            shared=len((q['t']&t['t'])-SINGLE)
            clue=lex+.72*aliases
            frame_agreement=q['f'] & t['f']
            raw_agreement=q['g'] & t['g']
            units=cue_units(frame_agreement | raw_agreement)
            semantic=cue_units(frame_agreement - raw_agreement)
            query_scene=cue_units(q['event']&t['f'])
            scene=cue_units((q['event']&t['f'])|(t['event']&q['f']))
            coverage=overlap/max(1,len(q['d']|t['d']))
            coherence=(.36*min(3,len(units))+.26*min(2,len(semantic))+
                       .20*min(2,len(scene))+.85*coverage+
                       .45*max(0,best-.55)+.25*max(0,other-.50))
            support=frame_support(units,semantic,scene,query_scene,overlap,coverage,lex,aliases)
            confidence=coherence+.10*min(2,clue)+.08*min(2,subject)
            conflict=subject_conflict(query,r['text']) if intent else ''
            if intent:
                permit=support and confidence>=_COHERENCE and not conflict
            else:
                # Standalone local mode for data-free offline callers only.
                permit=lex>=.91 and (shared>=1 or any(x in normal(text) for x in t['t'] if len(x)>=2)) or best>=.55 and len(q['t'])<=4
            relevance=broad(v)+.3*min(2,overlap)+.34*max(0,best-.48)+.18*other
            relevance+=max(-.16,min(.16,8*(sims[v]-center)))+.35*edge.get(v,0)
            relevance+=.10*min(1,r.get('importance',0))+.08*min(1,r.get('activity',0))
            if intent:
                relevance+=.35*coherence
                bias=getattr(view,'bias',{}).get(v,0)
                if isinstance(bias,(float,int)) and math.isfinite(bias):
                    relevance+=.12*max(-1,min(1,bias))
                if conflict:
                    relevance-=2.5
            score[v]=(float(relevance),bool(permit))
            report['levels'][v]=dict(cats=cats,summary=round(layer,2),literal=round(lex,2),aliases=round(aliases,2),
                domains=overlap,event=round(subject,2),pair=round(best,3),relative=round(sims[v]-center,4),
                edge=round(edge.get(v,0),3),eligible=bool(permit),coherence=round(coherence,6),
                units=units,semantic=semantic,scene=scene,coverage=round(coverage,4),
                other=round(other,4),support=support,confidence=round(confidence,6),
                conflict=conflict,query_scene=query_scene)
        ranked=sorted(score,key=lambda v:(-score[v][0],v))
        report['ranked']=[[v,round(score[v][0],3)] for v in ranked]
        accepted=[v for v in ranked if score[v][1]]
        if not accepted or not limit:return [],report
        first=accepted[0];top=score[first][0]
        if intent and first!=ranked[0]:
            report['abstain']='leading_candidate_not_supported';return [],report
        rivals=ranked if intent else accepted
        if len(rivals)>1 and top-score[rivals[1]][0]<(_MARGIN if intent else .18) and top<3.0:
            report['abstain']='ambiguous';return [],report
        chosen=[]
        for v in accepted:
            if len(chosen)>=limit:break
            if chosen and (not edge.get(v) or score[v][0]<.82*top or facts[v][0]<1.25):continue
            if any(pool[z]['text']==pool[v]['text'] for z in chosen):continue
            if len(enc([pool[z]['text'] for z in chosen+[v]]).encode())<=max_bytes:chosen.append(v)
        return chosen,report
    except (ValueError,OSError,AttributeError,UnicodeError):
        return [],dict(degraded=True,reason='local_language_model_unavailable')
