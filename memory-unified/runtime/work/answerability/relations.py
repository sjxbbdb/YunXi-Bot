"""Predicate cues and deterministic graph evidence. Associations never grant visibility."""
from collections import defaultdict
import re, math, unicodedata
from datetime import datetime, timedelta

TRIVIAL=set("""那个 今天 明天 所以 原来 上次 时候 之前 以后 他们 我们 一起 一下 这个 一个 可能 那个 什么 还是 但是 怎么 好了 已经 就是 出去 回来 现在 今天 这次 需要 准备 以前 开始 出来 打算 拿到 事情 自己 知道 那么 我想 刚才 时候 这边 里面 东西 这回 平时 习惯 当时 记得 这次 以往 我家 之前 下次 晚上 想要 我去 正在 朋友 觉得 刚好 还有 以后 上回 直接 总是 经常 每次 以前 当时 那次 可以 一直 看到 之前 过去 最近 刚刚 那里 发现 通常 每天 想起 来着 手里 到了 哪个 如何 合适 现在 还有 要是 今天 我在 你说 上面 那边 先把 忘了 家里 平常 旁边 看看 帮我 你还 这两 刚刚 正好 应该 有点 说过 有没有 两个 听说 终于 让我 我把 说好 什么时候 后来 这里 时间 第一次 这件 其他 一般 之前 这件 一会 暂时""".split())
NOISE=set('了和但又的我在在那他是你我她它跟还有没自己现在出就又只后个上下到时候想太会呢时些挺正着得也让嗯把有着一去天于还刚都要来不去给问拿好能了就怎么先点里过得再可已之前还从说对种有家外有那才没为用帮知啥会只这记得们是也而着想你要去该也上那先可把的第今之每')
# These are lexical hints, not assertions about who did what.
DOMAINS={
  '交接':r'交给|取件|领取|代领|递给|寄出|收件|签收|取货|寄件|归还|交还|提交|领走|退还|交接|还给|移交|包裹|快递|发货|包好|寄给|送给',
  '通行':r'换乘|乘车|出发|到达|绕行|[出入]口|过道|坡道|台阶|通道|[东西南北]门|哪条路|公交|站台|地铁|渡口|进站|检票|走[哪哪进出]|下车|上车|乘坐|步行|推车|路线',
  '接人':r'接人|接她|接他|接我|会合|见面|碰头|集合|等[她他我你]|接送|去接|接孩子|送到家',
  '调度':r'周[一二三四五六日天]|星期|几点|[一二三四五六七八九十0-9]点|下班|上班|回程|到家|开门|闭馆|关门|值班|[早晚]班|改期|取消|排班|提前|预约|准时|赶不上|时间',
  '收纳':r'放在|收[到好进纳藏]|放哪|藏在|塞在|装[进到入]|放回|位置|存放|放进|收起来|收好|搁在|放到|夹在|放置|挂在|别在|放上|收进|归位|装好|放着|存起来|放哪里',
  '查找':r'找[到过不着]|没找到|找了|哪儿|放在哪|放哪|取出|翻[遍找]|不见了|放到哪|在哪|去哪里|搁哪|落在|遗失|丢了|收哪',
  '餐饮':r'做饭|煮|蒸|拌|烤|味道|口味|咸|辣|食材|下锅|面锅|吃[掉饭完下]|喝[水了]|配料|过敏|调味|食用|点菜|忌口|用餐|入口的|一锅|不吃|饭菜|吃的|点单|加[糖盐]|上菜|盛[饭菜汤]|菜谱|饮食|餐具',
  '盛装':r'容器|倒入|倒进|装进|罐[子里]|空瓶|瓶[子里]|腾[出个]|分装|换装|空盒|袋子|封口',
  '清理':r'清理|洗[过完净好掉衣去]|清洗|晾|晒干|清洁|洗涤|擦[干净洗]|污渍|水洗|冲洗|刷洗|弄脏|浸泡|打扫|擦掉',
  '连接':r'固定|连接|装订|拆订|订书|扣住|粘住|贴[住好上]|夹住|绑|系[上紧]|卡[紧住扣]|安[装上]|压住|松动|锁紧|滑落|滑掉|挂上|粘[合牢]',
  '维修':r'修[理好复]|坏了|排查|恢复|故障|不[转亮响动通]|失灵|断[电线]|[卡堵]住|漏[水气]|报错|失效|拆[下掉开]|替换|打不开|装不上|无法|够不着|动不了|蹭|磨损',
  '通信':r'打电话|通话|拨打|拨视频|视频聊天|发消息|短信|通知|联系|发给|微信|问候|写信|落款|签名|称呼|回信',
  '成像':r'拍摄|录制|录音|录像|拍照|镜头|相册|照片|合照|打印|冲印|镜头|滤镜|相机|截图|画面|屏幕',
  '购买':r'订购|下单|购买|挑选|结账|付款|付钱|买[过到什哪]|退货|支付|花费|报销|[价金]格|预算|打折|优惠',
  '参加':r'参加|报名|入场|课程|上课|训练|课表|排练|比赛|小组|同学|签到|练习|队友|社团|聚会|活动',
  '出行准备':r'出门|携带|带上|行李|收拾|背包|打包|装箱|过夜|出差|出发前|带哪|带什么|落下|忘带|带去|随身|放进包|装进包',
  '操作':r'按钮|长按|按下|按键|调节|设置|调[低高小大整到]|音量|亮度|开关|启动|关掉|旋钮|调到|遥控|插座|电源',
  '标识':r'记号|标签|编号|数字|号码|标识|代码|区分|分辨|颜色|辨认|认出|哪[盘只个张条本]|标记|认得|做个标|命名|文件名|后缀|密码',
  '防护':r'防止|小心|避免|别让|保护|弄坏|压坏|容易|磨[坏掉]|破损|压出|摔|磕碰|沾[上到]|受潮|刮花|淋湿|弄湿|变形|担心|怕|不伤|遮挡|夹手',
}
PATTERNS={key:re.compile(v) for key,v in DOMAINS.items()}
OBSTACLE=re.compile(r'不[到动起稳够行开]|没(?:带|有|找到)|[不没]能|不足|缺少|卡|堵|难|不下|拿不|没法|无法|怕|担心|犹豫|不知|不太|麻烦|够不着|犯愁|发愁|容易|磨|蹭|太[紧长短小大高低]|怎么|一.{0,6}就|忘|掉|晃|翻|不便')
PROVISION=re.compile(r'能[够把让在用装]|可以|可供|有.{0,8}[处台格个]|提供|专门|可[以拆用]|只要|才[能会]|方便|避免|会[给把用]|解决|不用|换成|装得下|放得下|得先|就好|就能|恢复|只[选用]|会先|不会|结果|就没|没再')
NORM=re.compile(r'通常|平时|习惯|一直|从不|固定|总[会是]|每[回次周]|必须|务必|记得|只[有把用去放选]|不能|一定|不要|不用|才能|才会|别[把用让]|注意|规定|要求|约[好定]|答应|交代|嘱咐|只想|不喜欢|不肯|不吃|喜欢|说好|一律|只要|需要|得[先用带把]|怕|上回|上次')
PEOPLE=re.compile(r'(?:外婆|外公|爷爷|奶奶|父母|爸妈|爸爸|妈妈|姐姐|妹妹|哥哥|弟弟|同事|同学|室友|表妹|表姐|老师|朋友|女儿|儿子|我[爸妈哥姐弟妹]|舅舅|叔叔|阿姨|丈夫|妻子|客户|领导)')
def terms(s):
    hits=re.findall(r'[一-龥]+|[a-zA-Z0-9]+',unicodedata.normalize('NFKC',s).lower())
    return {part for h in hits for n in range(2,min(5,len(h))+1) for j in range(len(h)-n+1)
            if (part:=h[j:j+n]) not in TRIVIAL and not part.isdecimal() and set(part)-NOISE}

def independent(features):
    out=[];used=set()
    for w in sorted(features,key=lambda w:(-len(w),w)):
        if not used.intersection(w):
            used.update(w);out.append(w)
    return out

def text_features(text,words):
    spans={k:[m.span() for m in pat.finditer(text)] for k,pat in PATTERNS.items()}
    return {'terms':terms(text),'words':{w for w in words if len(w)>=2 and w not in TRIVIAL and not w.isnumeric()},
            'actions':{k:v for k,v in spans.items() if v},'people':{s.lstrip('我').replace('爸爸','爸').replace('妈妈','妈') for s in PEOPLE.findall(text)}}

def when(text,clock):
    now=datetime.fromisoformat(clock)
    if now.tzinfo is None:raise ValueError('missing timezone')
    shift=2 if '后天' in text else 1 if re.search('明天|明早|明晚',text) else -1 if '昨天' in text else 0
    selected=(now+timedelta(days=shift)).weekday()
    explicit=re.search(r'(?:星期|周)([一二三四五六日天])',text)
    return ('一二三四五六日天'.index(explicit[1])%7 if explicit and explicit[1]!='天' else 6 if explicit else selected)
