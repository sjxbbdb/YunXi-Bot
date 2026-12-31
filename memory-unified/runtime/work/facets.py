"""Extract separate retrieval phrases from Chinese text using ordered word tokens.

These are surface cues, not part-of-speech tags or a record of verified facts.
Every value is a contiguous substring of the input. Ambiguous dimensions can
be absent, and the same phrase is only returned once.
"""

from __future__ import annotations

import re
from collections import defaultdict


CLAUSE = re.compile(r"[^，。！？；：、,.!?;:\r\n]+")
PRONOUNS = {"我", "你", "您", "他", "她", "它", "我们", "你们", "他们", "大家"}
QUESTIONS = {"怎么", "怎样", "如何", "为啥", "为何", "为什么", "吗", "呢"}
FILLER = {"嗯", "啊", "哦", "吧", "好的", "好", "谢谢", "的", "了", "过"}
NEGATION = {"不", "没", "没有", "别", "不要", "不用", "未", "不会", "未能", "无需"}
PAST = re.compile(r"上次|那次|以前|之前|过去|曾经|当时|前几天|昨晚|昨天")
TIME = re.compile(r"今天|今晚|明天|明晚|现在|早上|上午|中午|下午|晚上|周末|\d{1,2}点")
IF = re.compile(r"^(?:如果|要是|假如|假设|只要|除非|一旦|倘若|即使|哪怕|当(?=.+(?:时|的时候)))")
WHEN = re.compile(r"(?:之前|之后|以前|以后|的时候|的情况下)$")
RESULT = re.compile(r"^(?:结果(?:是)?|最终|后来|因此|所以|导致|于是|从而|不料|不过|可是|但是|但|却|就|才)")
STATUS = re.compile(r"一直|仍然|始终|老是|总是|终于|还是|变得|变成|恢复")
EXPLICIT_FAILURE = re.compile(r"^(?:失败|报错|出错|成功|无法|不能|并不|根本不|还没|仍未)")
RESULT_STATE = re.compile(r"(?:成功|失败|损坏|坏掉|坏|正常|稳定|上升|下降)(?:了)?$")
OBJECT_FRAME = re.compile(r"^(?:这|那|哪)(?:一)?(?:款|种|台|块|个|部|本|辆|套|份|批|把|只|条|件|张|家|位|间)")
PLACE = re.compile(r"^(?:在|于|从|到|往)(?:家|外面|里面|楼上|楼下|现场|当地)$")
PLACE_END = re.compile(r"(?:里|内|外|上|下|处|旁|室|厅|站|店|场|园|楼|库|区|间)$")
LOCATION_NOUN_END = re.compile(r"(?:室|厅|站|店|场|园|库|区|间)$")
ACTION = frozenset(
    """做 用 使用 选 选择 换 更换 加 添加 拿 放 装 安装 拆 拆下 调 调低 调高 调整
    改 修改 开 打开 关闭 关 按 点击 取 领取 走 去 启动 启用 停用 保存 删除 重启
    清洗 清理 检查 联系 处理 修 修理 修复 测 测试 试 尝试 执行 组装 连接 断开
    写 写入 读 读取 导入 导出 上传 下载 购买 买 发送 提交 推迟 比较 排除 确认 观察""".split()
)
NOUN_SUFFIX = frozenset("卡 单 码 表 券 证 牌 器 袋 盒 包 机 键 口 票 站 车 箱 工具 记录".split())
ACTION_PREFIX = NEGATION | {"想", "要", "先", "再", "可以", "能", "不能", "并不", "也", "都", "还", "从没", "从未"}
STRUCTURAL = QUESTIONS | PRONOUNS | FILLER | ACTION_PREFIX | {"就", "才", "然后", "和", "或", "把", "将"}
DIRECTIVES = {"别", "不要", "请", "务必", "禁止"}


def _locate_words(text: str, words: list[str]) -> list[tuple[int, int]]:
    """Map the tokenizer's case-folded words back to original offsets."""
    spans = []
    offset = 0
    for word in words:
        if not isinstance(word, str) or not word.strip():
            continue
        match = re.compile(re.escape(word), re.IGNORECASE).search(text, offset)
        if match is not None:
            spans.append(match.span())
            offset = match.end()
    return spans


def extract(text: str, words: list[str]) -> dict[str, str]:
    """Return grounded phrases for object, action, scene, condition, outcome and experience."""
    candidates = defaultdict(list)

    def add(facet: str, phrase: str, confidence: int) -> None:
        phrase = phrase.strip()
        if 0 < len(phrase) <= 72 and any(character.isalnum() for character in phrase) and phrase not in STRUCTURAL:
            candidates[facet].append((confidence, phrase))

    spans = _locate_words(text, words)
    span_index = 0
    pending_condition = False
    previous_end = 0
    for clause in CLAUSE.finditer(text):
        if re.search(r"[。！？.!?；;\r\n]", text[previous_end:clause.start()]):
            pending_condition = False
        previous_end = clause.end()
        offsets = []
        while span_index < len(spans) and spans[span_index][0] < clause.end():
            begin, end = spans[span_index]
            if clause.start() <= begin and end <= clause.end():
                offsets.append((begin, end))
            span_index += 1
        if not offsets:
            continue
        # An unaccounted word can hide negation or a clause boundary. Skip
        # that clause instead of using its other tokens as positive evidence.
        gaps = zip([clause.start(), *(end for _, end in offsets)],
                   [*(begin for begin, _ in offsets), clause.end()])
        if any(character.isalnum() for start, end in gaps for character in text[start:end]):
            continue
        tokens = [text[begin:end] for begin, end in offsets]

        def part(start: int, end: int) -> str:
            if start >= end:
                return ""
            return text[offsets[start][0]:offsets[end - 1][1]]

        size = len(tokens)
        surface = part(0, size)
        # Conditional clauses are evidence for the condition, not for a
        # history of the condition actually holding.
        conditional = IF.match(surface)
        if conditional:
            clause_start = next(
                (i for i in range(1, size - 1) if tokens[i] in {"那么", "否则", "才", "就"}), size
            )
            condition = part(0, clause_start)
            if len(condition) > conditional.end():
                add("condition", condition, 4)
                pending_condition = clause_start == size
            if clause_start == size:
                continue
        else:
            clause_start = 0
        context = part(clause_start, size)
        follows_condition = bool(conditional or pending_condition)
        pending_condition = False

        past = PAST.search(context)
        temporal_end = next(
            (i + 1 for i in range(clause_start + 1, size) if WHEN.search(part(clause_start, i + 1))), None
        )
        if temporal_end:
            temporal = part(clause_start, temporal_end)
            when = WHEN.search(temporal)
            if when and temporal[:when.start()].strip() not in PRONOUNS | {""}:
                add("condition", temporal, 2)
        report_only = re.fullmatch(r"(?:我|你|我们)?(?:上次|那次|以前|之前|过去|曾经|当时)(?:提|讲|说|聊|问)(?:到|过)?", context)
        if past and not report_only and not follows_condition and len(context) > len(past.group()):
            add("experience", context, 3)
        for index in range(clause_start, size):
            token = tokens[index]
            if TIME.fullmatch(token):
                add("scene", token, 2)
            if PLACE.fullmatch(token):
                add("scene", token, 4)
            elif token in {"在", "于", "从", "到", "往"} and index + 1 < size:
                next_boundary = next(
                    (i for i in range(index + 1, size) if tokens[i] in ACTION | STRUCTURAL), size
                )
                place_end = next(
                    (i + 1 for i in range(index + 1, next_boundary) if LOCATION_NOUN_END.search(tokens[i])),
                    None,
                )
                if place_end is not None:
                    next_boundary = place_end
                location = part(index + 1, next_boundary)
                if location and (next_boundary < size or PLACE_END.search(location)):
                    add("scene", part(index, next_boundary), 4)

        result = RESULT.match(context)
        outcome_start = result.end() if result else 0
        outcome = context[outcome_start:].strip()
        explicit_outcome = bool(
            STATUS.search(outcome)
            or EXPLICIT_FAILURE.match(outcome)
            or re.search(r"(?:没有|没|未|不)(?:太|那么|怎么)?.+了$", outcome)
            or RESULT_STATE.search(outcome)
        )
        if outcome and (explicit_outcome or (result and not follows_condition)):
            if past and past.end() < len(context) and STATUS.search(context[past.end():]):
                outcome = context[past.end():].strip()
            add("outcome", outcome, 5 if result else 3)

        for index in range(clause_start, size):
            token = tokens[index]
            # Bound noun phrases by grammar instead of promoting generic
            # shared wording such as "I used to say" to an event.
            if clause_start < index < size-1 and 2 <= len(token) <= 12:
                left, right = tokens[index-1], tokens[index+1]
                if token not in STRUCTURAL | ACTION and not TIME.fullmatch(token):
                    if left == "的" and right in PRONOUNS | {"我会","在哪","在哪儿","怎么","如何","该","应该"}:
                        add("object", token, 6)
                    elif left in ACTION and right in {"时","前","后","的时候","之前","以后","之后"}:
                        add("object", token, 4)
            if token in DIRECTIVES and index + 1 < size:
                add("action", part(index, size), 4)
            if token in QUESTIONS and index > clause_start:
                prior = part(clause_start, index)
                if not any(word in ACTION | ACTION_PREFIX for word in tokens[clause_start:index]):
                    add("object", prior, 3)
            if token not in ACTION and not (index > clause_start and tokens[index - 1] in QUESTIONS):
                continue
            if token in STRUCTURAL:
                continue
            start = index
            while start > clause_start and tokens[start - 1] in ACTION_PREFIX:
                start -= 1
            end = index + 1
            while end < size and tokens[end] not in PRONOUNS | QUESTIONS:
                # A verb inside a noun like 领取卡 does not start another action.
                compound = end + 1 < size and tokens[end + 1] in NOUN_SUFFIX
                if tokens[end] in ACTION and not compound:
                    break
                if tokens[end] == "时" and end > index + 1:
                    break
                if tokens[end] in ACTION_PREFIX or WHEN.search(part(index, end + 1)):
                    break
                end += 1
            phrase = part(start, end)
            # A direct instruction after "如何" is stronger evidence than the
            # vocabulary alone, while a bare common verb is a weak fallback.
            directed = index > clause_start and tokens[index - 1] in QUESTIONS
            if not result or follows_condition:
                confidence = 4 if directed else 2
                if start < index or token in {"用", "使用"}:
                    confidence += 1
                add("action", phrase, confidence)

            object_start = index + 1
            while object_start < end and tokens[object_start] in {"了", "过", "着"}:
                object_start += 1
            if tokens[object_start:object_start + 2] == ["的", "是"]:
                object_start += 2
            target = part(object_start, end)
            if target and not any(word in NEGATION for word in tokens[object_start:end]):
                if OBJECT_FRAME.match(target):
                    add("object", target, 5)
                elif token in {"做", "用", "使用", "选", "选择", "换", "更换", "清洗", "取", "组装"}:
                    add("object", target, 2)

        if not follows_condition:
            # A classifier phrase can stand alone as a lookup, e.g. "那本书".
            if OBJECT_FRAME.match(context) and not any(
                word in ACTION | ACTION_PREFIX for word in tokens[clause_start:]
            ):
                add("object", context, 2)

    facets = {}
    for facet in ("condition", "scene", "outcome", "experience", "object", "action"):
        options = sorted(candidates[facet], key=lambda option: option[0], reverse=True)
        for _, phrase in options:
            if phrase not in facets.values():
                facets[facet] = phrase
                break
    return facets
