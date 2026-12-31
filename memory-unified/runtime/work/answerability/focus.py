"""Track the current event in a short sequence of Chinese conversation turns."""

from dataclasses import dataclass, field
import re


_SWITCH = re.compile(
    r"换个(?:话题|问题)|聊点别的|转个话题|回到(?:刚才|之前|那个)|"
    r"说回(?:刚才|之前|那个)|(?:另一个|另外一个|新的|第二个)问题"
)
_REOPEN = re.compile(
    r"再(?:问|确认|看看|试)(?:一次|一下)|重新(?:问|确认|处理|试|打开)|"
    r"(?:再|还)想问|(?:想|要)(?:继续|接着)(?:刚才|之前|那件|这件|上次)|"
    r"又(?:出现|不行|坏了|出问题|报错|连不上|打不开)|"
    r"(?:还是|仍然|依然)(?:不行|没好|连不上|打不开|报错)"
)
_REFERENCE = re.compile(
    r"^(?:但是|不过|还是|那(?:就|么|个|要|能|如果|怎么办)|所以|然后|其实|可是|"
    r"刚才|之前|这(?:个|件|样|里|一步)|它|那个|同样|目前|仍然|依然|也|"
    r"另外|还有|已经|预算|只要|前提是|需要(?:再|先)|我(?:还是|又|刚|已经)|"
    r"(?:接下来|下一步|那)?(?:该|要)?(?:怎么办|怎么做|怎么修|如何处理|为什么)[？?。！! ]*$)"
)
_CLOSURE = re.compile(
    r"(?:解决|搞定|修好|弄好|恢复正常|已经可以用|能正常用了|"
    r"做完|办完|处理完|改完|完成|结束|取消|放弃|敲定|定下[来了]*|"
    r"决定了|(?:决定|确定)(?:就|用|选|走|买|按|改用|先用)|"
    r"确定了|定了这(?:个|家|款)|就这么办|就按.{1,16}(?:来|办|做)|就(?:选|用|买).{1,16}(?:了|吧)$|"
    r"(?:这事|这个|这件事)到此为止|翻篇了|算了|不(?:做|管|问|弄|追|考虑|折腾|处理|买|改|继续)(?:了|啦)|"
    r"不用(?:再)?(?:问|管|弄|做|处理|帮忙|继续|查)了|"
    r"(?:不要|别)(?:做|弄|问|继续|处理)了$|不需要了|"
    r"(?:已经|现在|终于)?(?:可以用了|能用了|恢复了|正常了)(?=$|[。！!])|"
    r"(?:已经|现在|终于)?(?:可以|没问题|好了)(?:了|啦)?(?=$|[。！!])|"
    r"(?:不再|没有再)(?:报错|闪退|卡住)了|"
    r"(?:已经|终于).{0,12}(?:完毕|办妥|通过了))"
)
_NONFINAL = re.compile(
    r"(?:还没|尚未|没有|并未|不(?:算|能|敢|会|是|一定|太)|未必|没|"
    r"要(?:是|想)?|想(?:要)?|打算|等(?:到)?|直到|"
    r"如果|假如|假设|是否|能否|能不能|怎么|如何|可以|有望|才|"
    r"以为|据说|说(?:已经)?|希望|准备|先)(?:已经|彻底|真正|完全|顺利|基本)?$"
)
_TRAILING_CONDITIONAL = re.compile(
    r"^(?:了?(?:之后|以后|后|之前|时|的话|再|就|才|了一半|一半)|"
    r"不了|不成|不动|不起|没有|了吗|吗|没|一下|看看)"
)
_STEP = re.compile(
    r"(?:重启|启动|安装|配置|更新|升级|刷机|复位|部署|提交|修改|换线|测试|改动|申请)"
    r"(?:已|已经|刚|刚刚|也|都|全部|顺利)*$"
)
_STEP_RESULT = {"完成", "处理完", "办完", "改完", "做完"}

_CHOICE = re.compile(
    r"(?:选|挑|用|买|走|换|做)(?:哪|哪个|哪一个|谁)|(?:哪|哪一个|哪个|哪种|哪款|哪台)(?:个|种|款|台)?.{0,10}(?:合适|更好|划算|好用|方便|合算)|"
    r"二选一|选不定|难以选择|拿不定主意|还没决定|没想好(?:选|用|买|走)|"
    r"(?:选|用|买|走)(?:什么|哪.{0,8})好|还是.{1,20}(?:更好|更合适|好一点)|"
    r"(?:要不要|该不该|值不值得|是否该)|.{1,16}还是.{1,16}(?=[？?]|比较好|更合适)"
)
_REPAIR = re.compile(
    r"(?:还|仍|依然)?没(?:好|修好|解决|搞定|成功|恢复|弄明白)|"
    r"(?:还是|仍然|依旧|依然|一直|又)(?:会)?(?:卡(?:住|在)|报错|失败|不行|"
    r"不(?:亮|通|工作|动|灵|对)|出错|黑屏|红灯|报同样的错|连不上|没反应|启动不了)|"
    r"怎么(?:修|恢复|排查|解决|修复|救)|(?:故障|坏了|不工作|打不开|进不去|找不到|收不到|登不上|"
    r"跑不起来|跑不了|跑不通|装不上|装不了|上不去|挂了|卡死|死机|"
    r"报错|出错|失败了|卡住|卡在|黑屏|亮红灯|连不上|没反应|没声音|断开了|"
    r"无法(?:使用|启动|打开|连接|完成|登录|继续)|不成功|启动不了|没效果|"
    r"没跑通|不能用|无效)"
)
_CONSTRAINT = re.compile(
    r"(?:先|暂时|今天|这次)(?:别|不要|不许|不急着|不打算|不)(?:动|删|改|训|做|"
    r"跑|用|买|开|发|提交|部署|升级|合并|启动|继续|处理|联系|下单|定|去|看|碰)|"
    r"(?:不要|别|不能|禁止)(?:动|删|改|训|做|跑|用|买|开|发|提交|部署|升级|"
    r"合并|启动|接触|联系|下单|定|超过)|"
    r"(?:必须|务必|限定|预算|只允许|只能|只用|仅用|只读|前提是|上限|截止|(?:不能|不)超过)|"
    r"(?:等|待|等到|等我|等你).{1,28}(?:再|才|之后|回复|通知|确认|结果|消息|批复)|"
    r"(?:明天|后天|下周|下个月|晚点|稍后|有空|下次|过几天)(?:再|才|(?:就)?(?:提交|上线|处理|发给))|"
    r"(?:今天|明天|后天|下周|周[一二三四五六日天])(?:(?:上|下)午|晚上|中午|早上)?(?:再|才|就)?(?:交|发|上线|部署|出发|动手|开始|送到)(?!了)|"
    r"(?:先|暂时)(?:等等|等一下|搁置|缓一缓|放一放)|(?:晚点|稍后|明天|下周|下次)再(?:说|聊|看)|"
    r"(?:修好|做好|弄好|搞定|好了|完了|确认|通过|到账)了?(?:以后|之后|再|就|才).{1,16}"
)
_ANSWER = re.compile(
    r"[？?]|(?:吗|么|呢)(?=$|[。！!])|(?:为什么|咋回事|怎么回事|如何|怎么|何时|何处|"
    r"什么时候|什么原因|能否|是否|能不能|是不是|为啥|在哪(?:里|儿)|多少|"
    r"(?:多|还要等多)久|具体是(?:什么|谁|哪)|告诉我|"
    r"(?:还|仍|依然)?不(?:太)?(?:知道|清楚|确定|明白)|没(?:弄明白|想明白|看懂)|"
    r"有点(?:疑惑|拿不准)|想(?:问|请教|知道)|需要确认|待确认)"
)
_PENDING = re.compile(
    r"还(?:没有|没).{1,16}|还(?:差|缺|得|需要|剩下).{1,20}|(?:尚未|仍未).{1,16}|"
    r"(?:只|才)(?:做完|完成|做好|做了)(?:了)?一半|(?:完成|做完)(?:了)?一半|"
    r"有待.{1,16}|没法(?:继续|往下|推进)|(?:不知道|不清楚)怎么办|还有(?:疑问|问题)|"
    r"(?:接下来|下一步)(?:要|得|需要)|(?:能|可以|麻烦|请)(?:帮我|帮忙)|帮我|麻烦你"
)
_CLAUSES = re.compile(r"[^，,；;。！!？?\n]+[？?]?")
_TOKENS = re.compile(r"[A-Za-z][A-Za-z0-9_-]*|[\u3400-\u9fff]+")
_STOP = {
    "一个", "一下", "之前", "之后", "刚才", "可以", "哪个", "问题", "已经", "帮我",
    "应该", "怎么", "明天", "没有", "现在", "真的", "知道", "还是", "这个", "那个",
    "这样", "还没", "重新", "什么", "解决", "修好", "决定", "再问", "感觉", "目前",
    "想问", "完成", "搞定", "弄好", "谢谢", "做好", "用了", "不了", "行了",
}
_BARE_RESULT = re.compile(r"^(?:我|这边|已经|终于|刚刚|确实|现已|是的|嗯|好|行|了|啦|呀|啊|吧|[，,。！!\s])*$")


def _tokens(text: str) -> set[str]:
    tokens = set()
    for part in _TOKENS.findall(text.lower()):
        if part.isascii():
            tokens.add(part)
        else:
            tokens.update(part[index:index + 2] for index in range(len(part) - 1))
    return tokens - _STOP


def _matches(pattern: re.Pattern, clause: str):
    return list(pattern.finditer(clause))


def _has_closure(clause: str):
    if _ANSWER.search(clause) and re.search(r"[？?]$|(?:吗|么)[。！!]?$", clause):
        return []
    matches = []
    for match in _CLOSURE.finditer(clause):
        prefix = clause[:match.start()].rstrip()
        suffix = clause[match.end():].strip()
        if _NONFINAL.search(prefix):
            continue
        if _TRAILING_CONDITIONAL.match(suffix) or suffix.startswith(("一起", "待定")):
            continue
        if re.search(r"等(?:到)?[^，,；;。！!？?]*$", prefix) and "再" in suffix:
            continue
        matches.append(match)
    return matches


def _need_signals(clause: str) -> dict[str, list]:
    # Do not turn fixed mentions like “没有报错” into a live fault.
    repairs = [
        match for match in _matches(_REPAIR, clause)
        if not re.search(r"(?:没有再?|没再|未再|从未|不再|避免|防止|担心|如果|是否|不会|别|没有任何)$", clause[:match.start()])
        and not (match.group() == "不能用" and re.match(r"[\w\u3400-\u9fff]", clause[match.end():]))
    ]
    choices = _matches(_CHOICE, clause)
    constraints = [
        match for match in _matches(_CONSTRAINT, clause)
        if match.group() != "不能用" or re.match(r"[\w\u3400-\u9fff]", clause[match.end():])
    ]
    answers = _matches(_ANSWER, clause)
    pending = _matches(_PENDING, clause)
    if (repairs or choices or constraints) and all(match.group() in {"？", "?", "吗", "么", "呢", "怎么", "如何", "是否"} for match in answers):
        answers = []
    if pending and not (repairs or choices or answers or constraints):
        answers = pending
    return {
        kind: matches for kind, matches in (
            ("answer", answers), ("choice", choices), ("repair", repairs), ("constraint", constraints),
        ) if matches
    }


@dataclass
class _Turn:
    state: str = "unknown"
    needs: list[str] = field(default_factory=list)
    signals: list[str] = field(default_factory=list)
    transition: bool = False
    reopen: bool = False
    step_done: bool = False


def _read(text: str) -> _Turn:
    turn = _Turn()
    for match in _CLAUSES.finditer(text):
        clause = match.group().strip()
        if not clause:
            continue
        switch = _SWITCH.search(clause)
        if switch:
            turn = _Turn(transition=True, signals=[switch.group()])
            clause = clause[switch.end():].lstrip(" ：:、")
        reopen = _REOPEN.search(clause)
        if reopen and not re.search(r"(?:不(?:用|必|再)?|别|无需)$", clause[:reopen.start()]):
            turn.reopen = True
            turn.signals.append(reopen.group())
        closure = _has_closure(clause)
        needs = _need_signals(clause)
        if closure:
            last_closure = closure[-1]
            step_done = last_closure.group() in _STEP_RESULT and bool(_STEP.search(clause[:last_closure.start()]))
            # A reported result supersedes earlier faults unless it only
            # describes finishing an intermediate step such as rebooting.
            if not (step_done and "repair" in turn.needs):
                turn.state = "closed"
                turn.needs.clear()
            turn.step_done = step_done
            needs = {
                kind: [item for item in matches if item.start() >= last_closure.end()]
                for kind, matches in needs.items()
            }
            needs = {kind: matches for kind, matches in needs.items() if matches}
            turn.signals.extend(item.group() for item in closure)
        if needs or (reopen and turn.reopen and turn.state != "closed"):
            if turn.state != "open":
                turn.state = "open"
            turn.needs.extend(kind for kind in needs if kind not in turn.needs)
            signals = [item for matches in needs.values() for item in matches]
            turn.signals.extend(item.group() for item in sorted(signals, key=lambda item: item.start()))
    turn.signals = list(dict.fromkeys(turn.signals))
    return turn


@dataclass
class Focus:
    """Maintain event context as conversation turns arrive in order."""

    history: list[str] = field(default_factory=list)
    needs: list[str] = field(default_factory=list)
    last_closed: str | None = None
    closed_tokens: set[str] = field(default_factory=set)
    state: str = "unknown"

    def advance(self, text: str) -> dict:
        turn = _read(text)
        tokens = _tokens(text)
        explicit_reference = bool(_REFERENCE.match(text.lstrip())) or turn.reopen
        shared_topic = any(tokens & _tokens(earlier) for earlier in self.history)
        relates = not turn.transition and (explicit_reference or shared_topic)
        active = self.history.copy() if relates and self.state == "open" else []
        reopened = (
            turn.state == "open" and self.last_closed is not None and
            (turn.reopen or (not turn.transition and bool(tokens & self.closed_tokens)))
        )

        if turn.state == "closed" and turn.step_done and active and "repair" in self.needs:
            self.history.append(text)
        elif turn.state == "closed":
            bare_result = text
            for signal in turn.signals:
                bare_result = bare_result.replace(signal, "", 1)
            closing_history = self.history if _BARE_RESULT.fullmatch(bare_result) else active
            self.closed_tokens = tokens | set().union(*(_tokens(earlier) for earlier in closing_history))
            self.last_closed = text
            self.history.clear()
            self.needs.clear()
            self.state = "closed"
            active = []
        elif turn.state == "open":
            self.history = [*active, text] if text.strip() else active
            self.needs = list(dict.fromkeys([*(self.needs if active else []), *turn.needs]))
            self.state = "open"
            self.last_closed = None
            self.closed_tokens.clear()
        elif active:
            if text.strip():
                self.history.append(text)
        else:
            self.history.clear()
            self.needs.clear()
            self.state = "unknown"
            if turn.transition:
                self.last_closed = None
                self.closed_tokens.clear()

        return {
            "state": self.state,
            "needs": self.needs.copy(),
            "active": active,
            "signals": turn.signals,
            "reopened": reopened,
            "transition": turn.transition,
        }


def track(recent: list[str], text: str) -> dict:
    """Replay recent turns and inspect the event after the current turn."""
    focus = Focus()
    for earlier in recent:
        focus.advance(earlier)
    return focus.advance(text)
