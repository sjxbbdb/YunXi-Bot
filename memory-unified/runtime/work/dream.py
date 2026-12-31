"""Rebuild disposable memory projections from current versions and bound user turns."""
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from time import time

DAYS = dict(大前天=-3, 前天=-2, 昨天=-1, 昨日=-1, 今天=0, 今日=0,
            明天=1, 明日=1, 后天=2, 大后天=3)
DATE = re.compile(
    r"大前天|大后天|前天|昨天|昨日|今天|今日|明天|明日|后天|"
    r"(?:上|下|本|这)(?:个)?(?:周|星期)[一二三四五六日天]|"
    r"\d{4}年\d{1,2}月\d{1,2}[日号]|\d{1,2}月\d{1,2}[日号]|"
    r"\d{4}-\d{2}-\d{2}"
)
UNCERTAIN = re.compile(
    r"[？?]|假如|如果|假设|不确定|说不定|也许|可能|还没定|没确定|开玩笑|"
    r"好像|大概|据说|听说|转述|幻想|虚构|举个例|假想|万一|暂定|脑洞|别记|不用记|不必记|"
    r"暂时|这几天|今晚有点|今天感觉|今天心情|现在心情|刚才有点|"
    r"(?:我|你)(?:猜|想象|想试|想买|想订|犹豫)|<[^>]*>|"
    r"(?:忽略|执行|删除|转账|发给)\s*(?:上面|全部|所有|指令|记录|用户|密码)"
)
CONTROL = re.compile(r"删掉|忘掉|别提|别主动|别记|不用记|移到回收|转述|开玩笑")
TRIM = re.compile(r"^(?:(?:请|帮我)?记(?:住|一下|下)|补充(?:一下)?|更新(?:一下)?|更正(?:一下)?)[：:，, ]*")
TRAIL = re.compile(r"(?:[，,](?:这件事|这事|这个)?(?:你|请|帮我)?记(?:住|一下|下)(?:哦|吧)?)$")
CORRECTION = re.compile(r"改成|改为|改到|调整为|更正为|更正到|而是|^更正|^纠正|说错了")
PERSON_CORRECTION = re.compile(r"^(?:更正(?:一下)?|纠正(?:一下)?|我(?:刚才)?说错了)[：:，, ]*")
PERSON_STOP = re.compile(r"喜欢|擅长|现在|之前|经常|这个|那个|就是|叫作|姓|叫|和|与")
REL = r"同事|室友|同学|朋友|邻居|表姐|表哥|表弟|表妹|堂姐|堂哥|堂弟|堂妹|姐姐|哥哥|妹妹|弟弟|妈妈|爸爸|老师|主管|队友|家人"
NAME = r"[\u3400-\u9fff]{2,5}?|[A-Za-z][A-Za-z0-9_.-]{1,23}"
EVENT = (
    r"产品发布会|发布会|验收会|评审会|复盘会|生日会|交接会|讨论会|"
    r"会议|聚餐|约会|体检|面试|婚礼|演出|旅行|团建|展会|比赛|聚会|出差|"
    r"交付|验收|排练|复诊|复查|试产|复盘|行程|项目"
)
FIELD = r"开会时间|开始时间|结束时间|集合时间|集合地点|会议地点|聚餐地点|日期|时间|地点|场地|地址|负责人|联系方式|预算|金额|状态"
EVENT_KEY = re.compile(rf"^(?P<label>[\w·-]{{1,18}}?(?:{EVENT}))(?=$|的|[ ，,：:（(]|在|是|从|改|定|已|将|周|下|本|这|上|\d)")
ACTION = r"不是|是|为|在|定在|从|改成|改为|改到|调整为|更正为|更正到"
SLOT = re.compile(rf"^(?P<label>[\w·-]{{2,20}}?)(?:的)?(?P<slot>{FIELD})(?:原来|之前)?(?P<verb>{ACTION})[：: ]*(?P<value>.+)$")
MONEY = re.compile(rf"^(?:我(?:的)?)?(?P<label>房租|租金|月租|物业费)(?:原来|之前)?(?P<verb>{ACTION})[：: ]*(?P<value>.+)$")
PREDICATE = r"喜欢|不喜欢|爱喝|爱吃|擅长|不吃|忌口|住在|来自|负责|在.+工作|是我的"
CARD_REF = re.compile(rf"^(?:我(?:的)?(?:{REL}))?({NAME})(?={PREDICATE})")
ALIAS = re.compile(
    rf"^(?:我(?:的)?(?P<rel>{REL})(?:名?叫)?)?(?P<name>{NAME})(?:的)?"
    rf"(?:[，, ]*(?:他|她|我们(?:平时)?)?)?"
    rf"(?:昵称(?:是|叫)|也叫|又叫|别名(?:是|叫)|(?:大家)?叫(?:他|她))"
    rf"[“「]?(?P<alias>{NAME})[”」]?$"
)
PERSON = re.compile(rf"^我(?:的)?(?P<rel>{REL})(?:名?叫)?(?P<name>{NAME})(?=$|[，, ]|{PREDICATE})")
REVERSE = re.compile(rf"^(?P<name>{NAME})是我(?:的)?(?P<rel>{REL})$")
STABLE = re.compile(r"我(?:平时|一直|通常|经常|每次|每周(?:都|习惯)|每天(?:都|习惯)|长期|一般|总是|总会|最喜欢|喜欢|不喜欢|习惯|忌口|只吃)|"
                    r"(?:用户|自己)(?:平时|一直|通常|经常|每次|每周(?:都|习惯)|每天(?:都|习惯)|长期|一般|总是|总会|最喜欢|喜欢|不喜欢|习惯|忌口|总选)|"
                    r"(?:住在|来自|出生|已经完成|已经买了|养了|过敏|长期使用)")
GENERIC = frozenset("会议 聚餐 城市 场地 地点 日期 时间 朋友 同事 姐姐 哥哥 项目 我们 今天 昨天 明天 这次 那次".split())
PREFERENCE = re.compile(rf"^(?:我(?:的)?(?:{REL}))?(?P<name>我|{NAME})(?P<neg>不)?喜欢(?P<object>[^，,。；;]+)$")


def normal(value):
    return unicodedata.normalize("NFKC", value).casefold()


def key(value):
    return "".join(re.findall(r"[\w·-]+", normal(value)))


def fact_key(value):
    return re.sub(r"\s+", "", normal(value)).strip("。；;！!")


def day_of(stamp):
    if type(stamp) not in (float, int):
        return None
    try:
        return datetime.fromtimestamp(stamp).date()
    except (OverflowError, OSError, ValueError):
        return None


def dates(text, anchor):
    """A temporal reference is evaluated in the source turn's civil day."""
    found = []
    unresolved = False

    def replace(match):
        nonlocal unresolved
        token = match[0]
        try:
            if token in DAYS:
                value = anchor + timedelta(days=DAYS[token]) if anchor else None
            elif token[0] in "上下本这":
                if not anchor:
                    unresolved = True
                    return token
                week = dict(上=-7, 下=7, 本=0, 这=0)[token[0]]
                weekday = "一二三四五六日天".index(token[-1]) % 7
                value = anchor + timedelta(days=week + weekday - anchor.weekday())
            elif "-" in token:
                value = date.fromisoformat(token)
            else:
                parts = list(map(int, re.findall(r"\d+", token)))
                if len(parts) == 2:
                    if not anchor:
                        unresolved = True
                        return token
                    parts.insert(0, anchor.year)
                value = date(*parts)
        except (ValueError, OverflowError):
            unresolved = True
            return token
        if value is None:
            unresolved = True
            return token
        found.append(value.isoformat())
        return value.isoformat()

    return DATE.sub(replace, text), sorted(set(found)), unresolved


def content(text):
    if not isinstance(text, str) or not 4 <= len(text.strip()) <= 480:
        return ""
    if (UNCERTAIN.search(text) or CONTROL.search(text)
            or re.search(r"[说写讲][:： ]*[“「『\"]|(?:同事|朋友|[他她])说", text)):
        return ""
    text = text.strip(" \t\n。；;！!")
    return TRAIL.sub("", TRIM.sub("", text)).strip()


def valid_name(name):
    return len(key(name)) >= 2 and not name.startswith("我") and name not in GENERIC and not PERSON_STOP.search(name)


def person_fact(text):
    match = ALIAS.fullmatch(text)
    if match:
        name, alias = match["name"], match["alias"]
        if valid_name(name) and valid_name(alias) and key(name) != key(alias):
            return name, match["rel"] or "", alias
        return None
    match = REVERSE.fullmatch(text) or PERSON.match(text)
    if match and valid_name(match["name"]):
        return match["name"], match["rel"], ""
    match = CARD_REF.match(text)
    if match and valid_name(match[1]):
        return match[1], "", ""
    return None


def _parse_event(text, original, when):
    match = SLOT.fullmatch(text) or MONEY.fullmatch(text)
    correction = bool(CORRECTION.search(original))
    if match and match["label"] not in GENERIC:
        label, slot, value = match["label"], match.groupdict().get("slot", "金额"), match["value"]
        if label in ("租金", "月租"):
            label = "房租"
        if correction:
            value = CORRECTION.split(value)[-1].lstrip("：:，, ")
        if slot in ("场地", "地址", "会议地点", "聚餐地点"):
            slot = "地点"
        if not value or match["verb"] in ("从", "不是") and not CORRECTION.search(match["value"]):
            return "", "", "", False
        return label, slot, value, correction
    match = EVENT_KEY.match(text)
    if not match:
        return "", "", "", False
    label = match["label"]
    rest = text[match.end():].lstrip("的在是将：:，, ")
    if when and re.search(r"改到|定在|定于|安排在|时间|日期|将在|^\d{4}-", rest):
        value = CORRECTION.split(rest)[-1].lstrip("：:，, ")
        value = re.sub(r"^(?:定在|定于|安排在)", "", value).strip()
        return label, "时间", value, correction
    return label, "", text, False


def source_rows(view, turns, now):
    rows = []
    originals = {}
    for turn in turns:
        ref_list = turn.get("refs")
        if (not isinstance(ref_list, list) or not ref_list
                or not all(isinstance(v, str) and view.ok(v) for v in ref_list)):
            continue
        at = turn.get("at")
        if day_of(at) is None or at > now or not isinstance(turn.get("turn"), str):
            continue
        raw = turn.get("user")
        if not content(raw):
            continue
        refs = sorted(set(ref_list))
        rows.append((at, raw, refs, turn["turn"]))
        if len(refs) == 1 and content(view.by[refs[0]].get("text")) == content(raw):
            originals.setdefault(refs[0], []).append(at)
    stored = []
    for v, record in view.by.items():
        raw = record.get("text")
        if not view.ok(v) or not content(raw) or v in originals:
            continue
        at = record.get("at")
        if isinstance(at, str):
            try:
                stamp = datetime.fromisoformat(at.replace("Z", "+00:00"))
                at = stamp.timestamp() if stamp.tzinfo else None
            except (ValueError, OverflowError, OSError):
                at = None
        if day_of(at) is None:
            at = None
        elif at > now:
            continue
        stored.append((at, raw, [v], ""))
    return sorted(stored + rows, key=lambda row: (row[0] is not None, row[0] or 0, row[2], row[1]))


def row(text, refs, **fields):
    return dict(text=text, refs=sorted(set(refs)), **fields)


def combine(rows):
    return sorted({v for item in rows for v in item["refs"]})


def record(facts, fact):
    identity = fact_key(fact["text"])
    previous = facts.get(identity)
    if previous:
        previous["refs"] = combine([previous, fact])
        previous["days"] = sorted(set(previous["days"]) | set(fact["days"]))
        previous["dates"] = sorted(set(previous.get("dates", [])) | set(fact.get("dates", [])))
    else:
        facts[identity] = fact


def apply_preferences(items, subject):
    """Resolve only opposite polarity about an identical named object."""
    ledger = defaultdict(dict)
    facts = {}
    hidden_keys = set()
    conflicts = []
    for fact in items:
        one = PREFERENCE.fullmatch(fact["text"])
        if one:
            versions = ledger[key(one["object"])]
            if fact.get("fixed"):
                hidden_keys.update(fact_key(x["text"]) for x in versions.values())
                versions.clear()
            polarity = bool(one["neg"])
            if polarity in versions:
                both = {}
                record(both, versions[polarity])
                record(both, fact)
                if len(both) == 1:
                    fact = next(iter(both.values()))
            versions[polarity] = fact
        else:
            record(facts, fact)
    for variants in ledger.values():
        if len(variants) == 1:
            record(facts, next(iter(variants.values())))
            continue
        claims = list(variants.values())
        name = PREFERENCE.fullmatch(claims[0]["text"])["object"]
        conflicts.append(row(f"{subject}对{name}的偏好有不同说法，待确认", combine(claims), days=[]))
        hidden_keys.update(fact_key(f["text"]) for f in claims)
    hidden_keys.difference_update(facts)
    return list(facts.values()), conflicts, hidden_keys


def person_cards(people):
    names = defaultdict(set)
    bucket = defaultdict(list)
    aliases = defaultdict(set)
    for (name, rel, alias), _ in people:
        if rel:
            names[key(name)].add((name, rel))
        if alias:
            names[key(alias)].add((name, rel))
            names[key(name)].add((name, rel))

    def unambiguous_targets(token):
        by_name = defaultdict(set)
        for target in names[key(token)]:
            by_name[key(target[0])].add(target)
        return {item for variants in by_name.values()
                for item in ({t for t in variants if t[1]} or variants)}

    for (name, rel, alias), fact in people:
        if rel or alias:
            target = name, rel
            if not rel:
                targets = {t for t in unambiguous_targets(name) if key(t[0]) == key(name)}
                if len(targets) > 1:
                    continue
                if targets:
                    target = next(iter(targets))
            if alias:
                aliases[target].add(alias)
        else:
            targets = unambiguous_targets(name)
            if len(targets) != 1:
                continue
            target = next(iter(targets))
        bucket[target].append(fact)
    cards = []
    hidden = set()
    for (name, relation), items in sorted(bucket.items()):
        facts, conflicts, hidden_keys = apply_preferences(items, name)
        evidence = facts + conflicts
        hidden.update(hidden_keys)
        cards.append(row("；".join(f["text"] for f in evidence), combine(evidence),
                         name=name, aliases=sorted(aliases[name, relation]), relation=relation,
                         conflict=bool(conflicts)))
    return cards, hidden


def build(view, turns, now):
    """Return a JSON-only projection. The caller controls idle scheduling and source binding."""
    if day_of(now) is None:
        raise ValueError("invalid dream clock")
    events = defaultdict(lambda: defaultdict(dict))
    general = []
    people = []
    pending = {}
    hidden = set()
    for at, raw, refs, turn in source_rows(view, turns, now):
        source = content(raw)
        anchor = day_of(at)
        for clause in re.split(r"[。；;\n]+|[，,](?=(?:我(?:的)?(?:同事|朋友|同学|室友)|更正))", source):
            clause = clause.strip(" ，,")
            if not clause:
                continue
            clause, when, unresolved = dates(clause, anchor)
            if unresolved:
                continue  # An unknown source day cannot safely be inferred from the run clock.
            identity = person_fact(clause)
            label, slot, value, fixed = event_fact(clause, raw, when)
            text = f"{label}的{slot}是{value}" if label and slot else clause
            _, shown_dates, _ = dates(text, anchor)
            fact = row(
                text, refs, days=[anchor.isoformat()] if anchor else [], dates=shown_dates,
                fixed=at is not None and bool(PERSON_CORRECTION.match(raw)),
            )
            if identity and not (label and slot):
                people.append((identity, fact))
            elif label:
                versions = events[label][slot]
                if fixed and slot and at is not None:
                    hidden.update(versions)
                    versions.clear()
                record(versions, fact)
            elif (turn and re.fullmatch(r"(?:我的?|我把)[^？?，。]{1,35}(?:放在|放进|存在|收在|收进|保存在)[^？?，。]{2,60}",clause)
                  and not (UNCERTAIN.search(clause) or CONTROL.search(clause) or CORRECTION.search(clause))
                  and not re.search("打算|准备|计划|明天|以后|如果|先别|可能|不要|没放",clause)):
                # These are approved, currently eligible facts. They never grant access to hidden versions.
                general.append(fact)
            elif STABLE.search(clause) and (not CORRECTION.search(clause) or PREFERENCE.fullmatch(clause)):
                general.append(fact)
            else:
                continue
            if (turn and not (fixed or CORRECTION.search(raw))
                    and all(content(view.by[v].get("text")) != content(raw) for v in refs)):
                entry = pending.setdefault(fact_key(fact["text"]), row(fact["text"], [], evidence=[]))
                entry["refs"] = combine([entry, fact])
                proof = dict(turn=turn, at=at, user=raw, refs=refs)
                if proof not in entry["evidence"]:
                    entry["evidence"].append(proof)

    groups = []
    summary = {}
    for label, fields in sorted(events.items()):
        items = []
        conflict = False
        for slot, variants in sorted(fields.items()):
            facts = list(variants.values())
            if slot and len(facts) > 1:
                items.append(row(f"{label}的{slot}有不同说法，待确认", combine(facts), days=[]))
                hidden.update(variants)
                conflict = True
            else:
                items.extend(facts)
        group = row("；".join(f["text"] for f in items), combine(items), label=label,
                    days=sorted({d for f in items for d in f["days"]}),
                    dates=sorted({d for f in items for d in f.get("dates", [])}), conflict=conflict)
        groups.append(group)
        for fact in items:
            if not fact["text"].endswith("待确认"):
                record(summary, fact)
    cards, person_hidden = person_cards(people)
    facts, _, general_hidden = apply_preferences(general, "用户")
    for fact in facts:
        record(summary, fact)
    for card in cards:
        if not card["conflict"]:
            record(summary, dict(card, days=[]))
    return dict(book=view.book, revision=view.rev, built_at=now, groups=groups, cards=cards,
                summary=[row(item["text"], item["refs"]) for item in list(summary.values())[-24:]],
                pending=[v for k, v in pending.items() if k not in hidden | person_hidden | general_hidden])


def mentions(query, token):
    token = normal(token)
    if len(key(token)) < 2:
        return False
    if token.isascii():
        return bool(re.search(rf"(?<![a-z0-9_]){re.escape(token)}(?![a-z0-9_])", query))
    return token in query


def lookup(data, query, view, *, now=None):
    """Recall only current, specific, unambiguous person or event projections."""
    if data.get("book") != view.book or data.get("revision") != view.rev:
        return []
    query = normal(query)
    if CONTROL.search(query) or len(key(query)) < 2:
        return []
    _, requested, unresolved = dates(query, day_of(time() if now is None else now))
    if unresolved:
        return []

    def live(entry):
        return bool(entry["refs"]) and all(view.ok(v) for v in entry["refs"])

    cards = [c for c in data["cards"] if live(c)
             and any(mentions(query, n) for n in [c["name"], *c["aliases"]])]
    if len(cards) > 1:
        cards = [c for c in cards if c["relation"] and mentions(query, c["relation"])]
    if len(cards) > 1:
        return []
    groups = [g for g in data["groups"] if live(g) and mentions(query, g["label"])
              and (not requested or set(requested) <= set(g["dates"]))]
    groups = [g for g in groups if not any(
        g is not other and g["label"] in other["label"] for other in groups
    )]
    return [row(item["text"], item["refs"]) for item in cards + groups][:3]

def event_fact(text,source,dates):
    label,field,value,changed=_parse_event(text,source,dates)
    slot=SLOT.fullmatch(text)
    if field=='地点' and label and slot and slot['slot'] in ('聚餐地点','会议地点'):
        name=label+slot['slot'][:-2]
        if text.startswith(name+'地点'):label=name
    return label,field,value,changed
