"""Bind a question to one asserted piece of text on a single authorized node.

The checks below deliberately make no use of corpus statistics, record numbers,
reference answers or model responses. Retrieval rank cannot make up for missing
evidence. Failure to parse is a reason to review, not a finding of irrelevance.
"""
from dataclasses import dataclass
import re
from native_nl import tokenize
from .relations import terms, independent, TRIVIAL

# User intent comes first. A request to write something from personal history
# must still have a chance to use that history.
PERSONAL = re.compile(
    r'记得|记忆|回忆|来着|曾经|上次|上回|以前|之前|那次|原来|那天|当时|惯例|习惯|照旧|偏好|'
    r'(?:按|用|结合|参照|按照|写进|根据|参考|带上).{0,7}(?:我|我们|他的|她的|经历|个人|日常|平常|过去|说过)|'
    r'我(?:说|提|讲|写|做|去)过|我的(?:经历|故事|生活|路线|记录|要求)|老规矩|一贯|平时|每次|专属|定制')
EDIT = re.compile(
    r'翻译|译成|翻成|翻成什么|英文怎么|英语怎么|用英语|拼音|怎么读|怎么拼|'
    r'润色|押韵|造句|缩写|改写|措辞|近义词|同义词|字以内|写得.{0,4}点|写顺|换个.{0,5}(?:词|说法)|换成什么.{0,8}词|'
    r'通用.{0,4}(?:标题|文案|介绍|名称|说法)|(?:给|取|起|拟|改|配|当|做|作为|小节|个|段|的|短|写).{0,5}(?:标题|题目|按钮名|文案|旁白|广告语)|'
    r'(?:标题|品名|措辞|地名).{0,7}(?:改|简|短|顺|润色)|(?:写|讲|开).{0,18}(?:玩笑|笑话|小说|诗|短篇)|'
    r'怎么用文字描述|(?:画图|示意|插图|图标|图例).{0,28}(?:示意|怎么画|怎么表达|怎么描|怎么表现)|用哪个.{0,8}名称|'
    r'字面意思|什么意思|如何发音|通用解释|(?:字|词).{0,6}怎么写')
STYLE = re.compile(r'翻译|翻成|译成|英文|英语|拼音|缩写|字以内|通用标题|标题|近义词|同义词|造句|润色|旁白|图例|按钮名|品名|发音')
REFERENCE = re.compile(r'那(?:个|条|段|件)|刚刚|刚才|他(?:的|说)|她(?:的|说)|照着|这些|那种|还要|沿用|继续')
PUBLIC = re.compile(r'(?:一般|通常|通用|普遍).{0,10}(?:怎么定义|哪一?章|原理|是什么意思|怎么分类|学名)')
HIST = re.compile(r'上回|原来|上次|当时|那次|之前|以前|记得|曾经|来着|说过|哪天|那天')
PRESENT = re.compile(r'这回|只(?:做|要|用|想|是|给|看)|这次|改为|改用|换成|转而|现在|如今|这趟|打算|正在|正想|准备|正好|待会|自己|另[一有]')
CANCEL = re.compile(r'不用(?:再|了|去|管|喊|叫|敲|买|带|拿|找|考虑|担心)|不需要|没带|没拿|用不上|没用到|留在家|放家里|算了|已经.{0,5}(?:好|完|解决|确定|决定|定了)|只.{0,14}就走')
EXCEPT = re.compile(r'(?:改期|临时调整|临时变|调整为|提前到|推迟到|改到|新通知|改成几|换成哪天|新的安排)')
ROUTINE = re.compile(r'每(?:天|周|个月|星期|次|逢)|一向|平时|惯例|通常|一般|照常|一直|习惯')
COUNTER = re.compile(r'没(?:有|能|把|在|用|去|找)|从未|不是|并非|不再|不知道|记不清|还没|取消|可能|据说|不确定|听说|如果|要是|计划|准备|打算|改到|原定|预计')
CLAUSE = re.compile(r'[^。？！!?\n；;]+')
PART = re.compile(r'[^。？！!?\n；;，,：:]+')
# A coarse request type is distinct from the evidence expression for its value.
# All value matches are preserved as literal offsets; a location by itself does
# not identify the thing located there.
SLOTS = (
    ('钟点',r'几点|几时|几分开',r'(?:早上|晚上|上午|下午|凌晨|中午|傍晚)?[零一二三四五六七八九十两百半\d]+(?:点(?:半|[零一二三四五六七八九十两\d]+分?)?|时|[:：]\d+)'),
    ('时刻',r'哪(?:一)?天|星期几|周几|什么时候(?:去|到|来|开|关|开始|结束)|几号',
     r'(?:[零一二三四五六七八九十两百半\d]+(?:点|时|号|日|月|[:：]\d+)|[周礼星期]+[一二三四五六日天末]|早上|下午|傍晚|晚上|中午|凌晨|清晨|夜里|前一天|第二天)'),
    ('时长',r'要多久|等多久|多长时间|几分钟|多少分钟|几个小时',r'[零一二三四五六七八九十两百半\d]+(?:分(?:钟)?|刻钟|小时|天|周|秒|钟头)|一会儿'),
    ('颜色',r'什么颜色|哪(?:种|个)颜色|哪种色',r'(?:黑|白|红|粉|紫|蓝|青|绿|黄|橙|棕|灰|褐|金|银|米色|深色|浅色|彩色)'),
    ('数量',r'多少(?:克|升|毫升|钱|份|个|次|米|杯|勺|斤|张|片|块|水)|几(?:斤|两|个|次|杯|勺|张|片|块|层|份)',
     r'[零一二三四五六七八九十两百千半\d]+(?:[.．]\d+)?(?:毫升|厘米|公斤|千克|ml|kg|克|升|份|个|次|米|杯|勺|斤|张|片|块|层|元|排|分|度|倍|两)'),
    ('编号',r'哪个编号|哪.{0,3}(?:代码|编号|号码|序号)|编号是|号码是|几号柜',r'(?:编号|号码|序号|单号|编码|尾号|条码|订单号|货号|票号)|[0-9A-Z]{2,}'),
    ('地点',r'哪[里儿边侧]|(?:在|从|放|到|收|搁|摆|藏|挂|站|坐|放在|存到)哪|什么位置|哪个(?:门|口|地方|架|柜|箱|区|位置|角落)|哪一?[层排站扇]',
     r'左[边侧下上手]?|右[边侧下上手]?|里面|外面|[先后前背上下面]面|旁边|附近|对面|中间|拐角|角落|夹层|[东西南北]门|[上下]楼|[内外]侧|入口|出口|.{1,8}(?:里|内|旁|上方|下方|底部|顶层|深处|号柜|楼|排|站|口|层|区|处)|(?:在|到|放进|沿|从|靠|挂|放|收进|夹|存|装进|塞进).{1,15}(?:上|下|边|侧|门|后|前|间|底|中|架|袋|柜|箱|盒|台|路|桌|厅|墙|包|外)'),
    ('人物',r'找谁|哪位|交给谁|谁来|谁负责|跟谁|谁帮|谁的|哪个人',r'老师|师傅|同事|同学|负责人|经理|前台|店员|工作人员|联系人|主任|找.{1,5}|(?:交给|联系|负责|叫|问|请|托).{1,6}'),
    ('工具',r'(?:用|靠|拿|使)(?:过|了)?什么.{0,9}(?:修|夹|打开|处理|拆|固定|撬|取|粘|清理)|什么工具|用哪.{0,4}工具',
     r'(?:拿|用|靠|借助|换成|换了|装上|找了|工具是)[^，,。！？]{1,14}'),
    ('原因',r'为什么|为啥|什么原因|怎么回事',r'因为|为了|导致|原因|由于|才|就会|原来|所以|结果|不然|否则'),
)
TYPES = tuple((key,re.compile(ask),re.compile(give)) for key,ask,give in SLOTS)
ACTIONS = {
    '修理':r'修(?!饰|养|改|订|课|行|建)|检修|维修',
    '存放':r'收(?:纳|着|在|进|好|到)|(?:存|放|搁|摆|藏|挂)(?:着|在|到|哪|进|回|好|置|过|入|了)|寄存|保管|收起|塞在|夹在',
    '打印':r'打印|复印|印刷|出纸',
    '退换':r'退货|退还|退回|退款|换货|退掉|退一',
    '登记':r'登记|记录|填(?:写|过|上|表|个)|报备|注册|签名|签到',
    '部件移除':r'取下|拆下|拆开|取出|夹出|卸下|挑出|拔出|捞出|拿出来|夹出来|拆除|拆卸',
    '防护':r'防锈|生锈|防潮|防水|防风|隔热|防冻|防盗|防漏|防滑',
    '查找':r'寻找|找到|翻出|找出|寻回|取回|找回来',
    '操作':r'翻页|启动|长按|点按|打开|操作|关机|开启|按下|点击|切换|开机',
    '出行':r'乘车|上车|下车|换乘|乘坐|接人|乘地铁|出发|前往|转车|坐车',
    '取领':r'领取|取货|领到|拿到|领走|取件|去领|代领|领一|提货|领回',
    '通知':r'提醒|发消息|通知|转告|打电话|联系|留言',
    '调味':r'调味|酱料|放盐|加糖|加盐|加辣|放辣|撒上|调料',
}
VERBS={k:re.compile(v) for k,v in ACTIONS.items()}
SKIP=set('东西 什么 哪些 哪个 哪里 多少 那种 这次 那样 这样 什么样 哪种 记得 我们 已经 想起 时候 平时 通常 一次 一下 之前 以后 说过 那次 大概 现在 自己 怎么 这样 还是 上回 当时 上次 哪儿 一个 为啥 为什么 原来 那个 应该 刚刚 以前 到底 今天 正在 刚好 如果 可以 怎么样 关于 准备 需要 帮我 一直 打算 时候 好像 忘了 想想 那么 不能 这样 有点 觉得 只要 具体 问问 好了 看看 还有 这个 一起 刚才 然后 这回 当天 那里 一下子 尤其 最后 又是 几点 选择 什么样子'.split()) | TRIVIAL
def content(text):
    return list(dict.fromkeys(w for w in tokenize(text) if len(w)>=2 and w not in SKIP and not w.isdecimal()))
def predicates(text):
    return {k for k,rule in VERBS.items() if rule.search(text)}
def subject(text):
    # Nearby complements carry the target, even when a place/name is repeated.
    parts=[m[0] for m in PART.finditer(text)]
    parts=[part for part in parts if content(part) or predicates(part)]
    return '，'.join(parts[-2:]) if parts else text

@dataclass(frozen=True)
class Need:
    text:str
    focus:str
    mode:str
    slot:str
    predicates:frozenset
    words:tuple
    task:bool
    general:bool

def read_need(x):
    t=x['text'].strip()
    focus=subject(t)
    task=bool(EDIT.search(t) and not PERSONAL.search(t) and
              not (x.get('recent') and REFERENCE.search(t)))
    slot=next((name for name,pattern,_ in TYPES if pattern.search(focus)),'')
    mode=x.get('mode') or ('lookup' if HIST.search(t) else 'advice' if re.search('[?？]',t) else 'ambient')
    return Need(t,focus,mode,slot,frozenset(predicates(focus)),tuple(content(focus)),task,
                bool(PUBLIC.search(t) and not PERSONAL.search(t)))

def relation_mismatch(n, note):
    # The other person's own preference cannot be transferred through kinship.
    relatives='爸爸|妈妈|父亲|母亲|哥哥|姐姐|妹妹|弟弟|儿子|女儿|丈夫|妻子|同事|同学|伴侣'
    for m in re.finditer(r'([一-龥]{2,5})的('+relatives+')',note):
        if m[0] not in n.text and m[1][-2:] in n.text and not re.search(relatives,n.text):
            return '对象是亲属或同伴，本轮未指定此人'
    if EXCEPT.search(n.text) and ROUTINE.search(note) and not EXCEPT.search(note):
        return '旧惯例无法确定例外安排'
    return ''

def location_object(n):
    # Adjacent subject of an explicit storage question, excluding interrogatives.
    if n.slot!='地点':return ''
    part=re.search(r'的([一-龥]{2,6})(?:在|装在|设在|位于)哪',n.text)
    if part and part[1] not in ('位置','东西','地方'):
        return part[1]
    if '存放' not in n.predicates:return ''
    for m in re.finditer(r'([一-龥]{2,12})(?:放在|放|存到|搁在|收在|摆在|放到)哪',n.text):
        w=content(m[1])
        if w:return w[-1]
    return ''

def value_span(n,note):
    """Match a value and the relevant arguments in the same sentence."""
    rule=next((p for name,_,p in TYPES if name==n.slot),None)
    hits=[]
    for part in CLAUSE.finditer(note):
        v=part[0];match=rule.search(v) if rule else None
        if rule and not match:continue
        common=independent(terms(n.focus)&terms(v))
        action=n.predicates & predicates(v)
        words=[w for w in n.words if w in v.lower()]
        if not (words or common or action):continue
        if n.slot=='工具' and n.predicates:
            local=[c[0] for c in PART.finditer(v) if rule.search(c[0]) and n.predicates & predicates(c[0])]
            if not local:continue
            match=next((m for m in rule.finditer(v) if any(m[0] in c for c in local)),None)
            if not match:continue
        if n.slot=='地点' and location_object(n) and location_object(n) not in v:continue
        if n.slot=='人物' and n.predicates and not action:continue
        if n.slot=='编号' and n.predicates and not action:continue
        literal=[part.start()+match.start(),part.start()+match.end()] if match else []
        hits.append(((len(action),len(words),len(common)),list(part.span()),literal))
    return max(hits,default=((),[],[]))[1:]

def scope_terms(t):
    return {w for w in content(t) if not re.fullmatch('地方|问题|想法|注意|叫做|那个|时间|记忆|当年|不用|位置|办法|方法|打算|明天|不好|担心|那边|好像|提醒|今天|东西|哪里|来的|现在|帮忙|晚上|一般|也是|用来|东西|正常|一下|每次|能不能|哪个|目前|一下子|旁边|第一次|刚才|找到|后来|什么',w)}

def assess(n,node,stat):
    note=node.text
    def verdict(state,why,span=None,value=None):
        return dict(i=stat['i'],state=state,why=why,span=span or [],value=value or [])
    if n.task or n.general:
        return verdict('irrelevant','当前是独立表达或通用任务')
    mismatch=relation_mismatch(n,note)
    if mismatch:return verdict('irrelevant',mismatch)
    span,val=value_span(n,note)
    # Topic matches at the beginning of the message cannot stand in for the
    # predicate of the final request or for the object of a follow-up.
    focus=scope_terms(n.focus)
    whole=scope_terms(n.text)
    matched={w for w in focus if w in note.lower()}
    parts=[m[0] for m in PART.finditer(n.text)]
    goal=scope_terms(parts[-1]) if parts else set()
    late={w for w in goal if w in note.lower()}
    shared_pred=n.predicates & predicates(note)
    mismatch_action=n.predicates - predicates(note)
    broad=stat['same_action']
    explicit=bool(HIST.search(n.text))
    if n.slot and not span:
        return verdict('unknown','所问的'+n.slot+'未在同一事实中找到')
    if n.slot and len(focus)==1 and not matched and not shared_pred and not stat['context']:
        return verdict('unknown','原文中的值缺少所问对象')
    if n.mode=='lookup' and explicit and mismatch_action and not shared_pred and len(matched)<3:
        return verdict('unknown','找到了话题，但原文缺少所问动作')
    if (n.mode=='lookup' and explicit and len(goal)>=2 and not late and not shared_pred
            and not stat['context_action'] and not (val and len(matched)>=2)):
        return verdict('unknown','所问细节缺乏支持')
    if n.mode=='ambient' and CANCEL.search(n.text) and not explicit and not late and not shared_pred:
        return verdict('unknown','已更改安排，未确认旧前提仍适用')
    # Weak overlap in the current action is meaningful only together with an
    # unresolved need. Avoid a blanket "same action" requirement for reminders.
    if not explicit and len(goal)>=2 and not late and not shared_pred:
        if not stat['context'] and len(whole)>=4 and not broad and not val and len(matched)<=2:
            return verdict('unknown','本轮目标缺乏依据，只有背景相近')
        if stat['context'] and PRESENT.search(n.text) and not broad and len(matched)<=1 and not val:
            return verdict('unknown','旧事只对应前文，本轮另有用途')
    if not explicit and len(whole)>=4 and len(matched)<=1 and not broad and not shared_pred and not val:
        if not stat['context'] and len(stat['shared'])<=2 and not stat['context_action']:
            return verdict('unknown','只有个别词语重合，不能确定对当前行动有帮助')
    if not span:
        return verdict('partial','有间接线索，需核对当前需要')
    proof=note[slice(*span)]
    if COUNTER.search(proof) or node.frame['condition'] or node.frame['negation']:
        return verdict('partial','否定、推测、计划或限制需复核',span,val)
    if n.mode=='ambient':
        return verdict('partial','可能影响下一步，交由原复核判断',span,val)
    if n.slot:
        if not val or not matched or (n.predicates and not shared_pred):
            return verdict('partial','有候选值，需核实对象或动作',span,val)
        if n.slot=='地点' and location_object(n) and location_object(n) not in proof:
            return verdict('unknown','地点没有绑定到所问对象')
        # A typed value has to occur in a sentence supporting the subject.
        anchored=bool(any(w in proof for w in matched) and
                      (len(matched)>=2 or bool(shared_pred) or bool(location_object(n))))
    else:
        # Open-ended recall has no single token answer. Require action or
        # constraint evidence and multiple joint anchors in a single sentence.
        words=[w for w in matched if w in proof]
        grounded=bool(shared_pred or broad or node.frame['action'] or node.frame['outcome']
                      or node.frame['attribute'] or node.frame['resource'] or
                      re.search('只用|总是|喜欢|通常|习惯|每次|固定|一定|要先|会先|一直|才能|才会|适合|放在|可以',proof))
        anchored=(len(words)>=2 and grounded and (not goal or bool(late) or bool(shared_pred))
                  and (not mismatch_action or bool(shared_pred)))
    if anchored:
        return verdict('answer','原文可定位到所问对象和回答线索',span,val)
    return verdict('partial','有相关事实，无法独立确认能回答',span,val)
