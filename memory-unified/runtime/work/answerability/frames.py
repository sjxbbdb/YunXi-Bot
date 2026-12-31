"""Conservative, surface-based extraction of Chinese conversational evidence."""
import re

FIELDS = "actor beneficiary object action purpose condition outcome time status negation attribute resource".split()
SKILL = re.compile(r"(?:擅长|熟悉|会用|能独立|能熟练|可以独立).+|(?<![不学])会(?:修理?|编程|游泳|开车|做饭|弹奏|驾驶|操作).+")
ROLE = r"(?:我们|你们|他们|她们|大家|自己|我|你|您|他|她|同事|朋友|家人|老师|同学|妈妈|爸爸|姐姐|妹妹|哥哥|弟弟|孩子|客户|团队|小[\u4e00-\u9fff]|老[王李张陈刘赵周吴])"
VERBS = (
    "准备好 整理好 收拾好 修好了 解决了 处理完 处理 解决 完成 取消 结束 恢复 修好 "
    "下载 上传 安装 卸载 更新 维修 修理 修 检查 确认 记录 对比 修改 更换 "
    "购买 采购 买来 买下 买 预订 预约 领取 归还 借用 搬运 搬 送到 送给 送 "
    "打印 复印 整理 收拾 清理 收集 保存 备份 复制 携带 带上 带 拿取 拿 "
    "提醒 询问 联系 通知 告诉 教 帮忙 照顾 陪伴 接送 参加 学习 练习 阅读 "
    "打开 关闭 启动 使用 制作 检索 查找 查询 查阅 撰写 写作 写 阅读 读 "
    "拍照 拍摄 录音 开会 上课 做饭 跑步 散步 出发 回家 出差 睡觉 "
    "寄出 寄 发给 发送 发 放回 放在 留下 留 去 看 做 换 还 取"
).split()
ACTION = re.compile("|".join(sorted(set(VERBS), key=len, reverse=True)))
TIME = re.compile(r"(?:大前天|前天|昨天|昨晚|今天|今日|今晚|今早|明天|明早|明晚|后天|刚才|刚刚|以前|之前|上次|下次|最近|当时|现在|平时|每天|每晚|每早|(?:[上下这每]个?)?(?:星期|周|礼拜)[一二三四五六日天末]|[上下这每]个?月|[去今明]年|\d{4}年(?:\d{1,2}月(?:\d{1,2}[日号])?)?|\d{1,2}月\d{1,2}[日号])(?:凌晨|早上|上午|中午|下午|晚上)?|(?:上午|下午|晚上|早上)?(?:[一二三四五六七八九十两]{1,3}|\d{1,2})点(?:半|\d{1,2}分)?")
NEG = re.compile(r"还没有|并没有|没有|并不是|并非|未曾|从不|再也不|不用|不必|无需|没能|不能|无法|不会|不再|尚未|还没|没|未(?!来|知)|不(?!错|过|仅|但)")
PLAN = re.compile(r"打算|计划|准备(?=[去买做把给动出开写])|将要|想要|想(?=[去买做把给学])|明天|下周|下次")
HABIT = re.compile(r"习惯|总是|经常|通常|每次|每天|每周|每晚|平时")
RESULT = re.compile(r"(?:已经|终于|现已|都已|已)?(?:解决了?|修好了?|完成了?|结束了?|恢复(?:正常)?了?|取消了?|搞定了?|办妥了?|处理完(?:毕|了)?|弄好了?|找到了|没事了|好了)")
LEAD = re.compile(r"(?:然后|接着|后来|当时|其实|不过|所以|可是|但是|而且|另外|最后|再|就|先|也|又|还|了|已经|曾经|曾|正在|刚|都|才|一直|打算|计划|准备|想要|想|要|会|能|得|可以|需要|必须)")
COND = re.compile(r"(?:如果|只要|要是|假如|倘若|除非|只有|当(?=.+时)|等到)(.+?)(?=那么|就|才|否则|$)")
PURPOSE = re.compile(r"(?:是为了|为了|以便于?|用来|用于|好让|目的是|为的是)(.+)")


def extract(text: str, at: str, words: list[str]) -> dict:
    """Return literal evidence and parallel [start, end) Unicode offsets."""
    spans = {field: [] for field in FIELDS}

    def add(field, start, end):
        while start < end and text[start].isspace():
            start += 1
        while end > start and text[end - 1].isspace():
            end -= 1
        if start < end and [start, end] not in spans[field]:
            spans[field].append([start, end])

    for field, pattern in (("time", TIME), ("negation", NEG)):
        for hit in pattern.finditer(text):
            add(field, *hit.span())

    def scan(part, base, hypothetical):
        condition = COND.match(part)
        if condition:
            add("condition", base, base + condition.end())
            if condition.end() == len(part):
                return
            hypothetical = True
            base += condition.end()
            part = part[condition.end():]
        purpose = PURPOSE.search(part)
        if purpose:
            add("purpose", base + purpose.start(1), base + purpose.end(1))
        main = part[:purpose.start()] if purpose else part
        cursor = 0
        while cursor < len(main):
            token = TIME.match(main, cursor) or LEAD.match(main, cursor)
            if not token:
                break
            cursor = token.end()
        actor = re.match(ROLE, main[cursor:])
        if actor and not main[cursor + actor.end():].startswith("的"):
            add("actor", base + cursor, base + cursor + actor.end())

        for hit in re.finditer(r"(?:帮忙给|帮|替|给|为了让|送给|发给)(" + ROLE + r")(?:们)?", main):
            add("beneficiary", base + hit.start(1), base + hit.end(1))
        for hit in re.finditer(r"(?:把|将(?!.{0,1}要))(.+?)(?=" + ACTION.pattern + r")", main):
            add("object", base + hit.start(1), base + hit.end(1))
        for hit in re.finditer(r"(?:手头有|手上有|备有|配有|拥有|自带|有一(?=台|部|套|把|个|辆|支))(.+?)(?=可以|能够|用来|用于|$)", main):
            if hypothetical or PLAN.search(main) or NEG.search(main[max(0, hit.start()-3):hit.start()+1]):
                continue
            start = hit.start(1) - int(hit.group().startswith("有一"))
            add("resource", base + start, base + hit.end(1))
        for hit in SKILL.finditer(main):
            if hypothetical or PLAN.search(main) or NEG.search(main[max(0, hit.start()-3):hit.start()]):
                continue
            add("attribute", base + hit.start(), base + hit.end())
        for hit in RESULT.finditer(main):
            prefix = main[max(0, hit.start()-8):hit.start()]
            if hypothetical or NEG.search(prefix) or PLAN.search(main[:hit.start()]) or re.search(r"想|希望|争取|打算|能否|是否|怎么|如何|要|待|能|会|去|请", prefix):
                continue
            if hit.group() in ("解决", "完成", "恢复", "结束", "取消", "修好") and hit.end() != len(main):
                continue
            if main[hit.end():].startswith(("吗", "么", "没有", "没")):
                continue
            add("outcome", base + hit.start(), base + hit.end())
            add("status", base + hit.start(), base + hit.end())
        for hit in re.finditer(r"正在|尚未|还没有|还没|进行中|待处理|未完成", main):
            add("status", base + hit.start(), base + hit.end())

        hits = list(ACTION.finditer(part))
        for index, hit in enumerate(hits):
            if part[hit.end():].startswith(("机", "器", "仪", "软件", "工具", "系统")):
                continue
            add("action", base + hit.start(), base + hit.end())
            end = hits[index + 1].start() if index+1 < len(hits) else len(part)
            tail = part[hit.end():end]
            obj = re.match(r"(?:了|过|着)?(.+?)$", tail)
            if obj:
                objtext = re.split(r"(?:然后|接着|再|以便|为了|用来|用于|并且|并|顺便|以及|已经|给|才|就)", obj[1])[0].rstrip("了吗呢啊吧和去")
                if objtext and not re.fullmatch(ROLE, objtext) and not NEG.match(objtext):
                    start = base + hit.end() + obj.start(1)
                    add("object", start, start + len(objtext))

    for sentence in re.finditer(r"[^。！？!?；;\n]+[！？!?]?", text):
        content = sentence.group().rstrip("！？!?")
        hypothetical = bool(COND.search(content)) or sentence.group().endswith(("?", "？"))
        for clause in re.finditer(r"[^，,、]+", content):
            scan(clause.group(), sentence.start() + clause.start(), hypothetical)
    for values in spans.values():
        values.sort()
    result = {field: [text[a:b] for a, b in values] for field, values in spans.items()}
    if result["condition"]:
        kind = "condition"
    elif HABIT.search(text):
        kind = "habit"
    elif PLAN.search(text):
        kind = "plan"
    elif result["outcome"] or re.search(r"昨天|前天|昨晚|刚才|刚刚|曾经|当时|以前|上次", text) or any(text[b:b+1] in ("了", "过") for _, b in spans["action"]):
        kind = "past"
    else:
        kind = "fact"
    return dict(result, kind=kind, spans=spans)
