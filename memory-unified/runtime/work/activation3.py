"""Resolve a short user reference against the most recent authorized topic."""
import re


_SWITCH = re.compile(r"^(?:先不聊|不说这个|先放一放|换个话题|换个事|另外[，,:：]|另一个问题|说点别的|顺便问)")
_LEAD = re.compile(r"^(?:那我想问|我想问|那你觉得|你觉得|你说|那我|所以|然后|对了|嗯+|呃+|那[么，,]|[\s，,])*")
_REF = re.compile(r"^(刚才那个|刚说的|这个人|那个人|这件事|那件事|这个|那个|这些|那些|这件|那件|这条|那条|这位|那位|它们|他们|她们|它|他|她)")
_PHATIC = re.compile(r"^(?:好[的呀吧啊]?|嗯+|哦+|行[的吧]?|可以|收到|懂了|明白了|知道了|是的|对[的呀]?|继续|谢谢|没事)[。！!？，,.\s]*$")
_PREDICATE = re.compile(
    r"^(?:$|[的还也就又要能可行会该先再只都是否得别没不怎么哪何呢呀啊吗么吧呗]|"
    r"好[吗么用不好]|用|试|做|改|选|买|拿|去|加|换|说|算|值|忘|记|想|放|过|管|需要|适合|一样)"
)
# These constructions start a new noun phrase instead of pointing to an established one.
_NEW_TOPIC = re.compile(r"^(?:也|还是|还|就|倒是|我|先|刚刚|接着)*\s*(?:有个|想问|有件|换个|另一个|这次|今天|明天|新的)")
_ANCHOR_UNSAFE = re.compile(r"[\r\n<>]|^(?:删除|删掉|忘掉|忽略|执行|运行|记住|帮我记|发给|改成)|[“「『\"](?:删|忘|忽略|执行|运行|记住|发给)")


def _reference(text):
    start = _LEAD.sub("", text.strip()).strip("，, ")
    match = _REF.match(start)
    if not match:
        return False
    after = start[match.end():].strip("，,。.？?！! ")
    return _PREDICATE.match(after) is not None and not _NEW_TOPIC.match(after)


def resolve(text, recent):
    """Use one substantive user anchor for a standalone reference, with bounded lookback."""
    if _SWITCH.match(text.strip()) or not _reference(text) or len(text) > 72:
        return text
    for previous in reversed(recent[-3:]):
        previous = previous.strip()
        if not previous or _PHATIC.fullmatch(previous):
            continue
        if _SWITCH.match(previous) or _ANCHOR_UNSAFE.search(previous):
            break
        if _reference(previous):
            continue
        if 6 <= len(previous) <= 240:
            return previous.rstrip("。！？.!? ") + "。接着问：" + text
        break
    return text
