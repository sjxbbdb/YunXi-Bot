"""Research only. Explicit dependencies and scope are inputs, never guessed from a word match."""
from collections import defaultdict
from itertools import combinations
from math import isfinite, log2


class Review(ValueError):
    """Unresolved scope or conflicting constraints. Publish nothing."""


def survivors(text, cuts):
    """Return independent spans in the original UTF-8 coordinates. Never join across a gap."""
    raw = text.encode()
    spans = []
    for part in cuts:
        token = part.encode()
        start = raw.find(token)
        if not token or start < 0 or raw.rfind(token) != start:
            raise Review("范围为空、无法定位或有多个匹配")
        spans.append((start, start + len(token)))
    pos = 0
    kept = []
    for a, b in sorted(spans) + [(len(raw), len(raw))]:
        if a < pos:
            raise Review("片段相互覆盖")
        if raw[pos:a].decode().strip():
            kept.append((pos, a))
        pos = b
    return kept


def plan_spans(messages, proposal):
    grouped = defaultdict(list)
    if proposal["action"] != "apply" or not proposal["cuts"]:
        raise Review("需要明确目标")
    for item in proposal["cuts"]:
        i = item["turn"]
        if type(i) is not int or not 1 <= i <= len(messages):
            raise Review("所指发言不存在")
        grouped[i].append(item["text"])
    return {i: survivors(messages[i-1], parts) for i, parts in sorted(grouped.items())}


def derive(active, rules):
    """Least fixed point. Each clause is an AND. Alternative clauses form an OR."""
    known = set(active)
    while True:
        inferred = {fact for fact, clauses in rules.items()
                    if any(clause and set(clause) <= known for clause in clauses)}
        if inferred <= known:
            return known
        known.update(inferred)


def choose_cut(costs, rules, *, forbid=(), protect=(), remove=(), limit=12):
    """Exact for a small, declared proof graph. Unknown or tied choices require review."""
    base, blocked, pinned, forced = map(set, (costs, forbid, protect, remove))
    domain = base | rules.keys()
    if (base & rules.keys() or not forced <= base or not blocked <= domain
            or not (blocked or forced)
            or any(not isfinite(c) or c <= 0 for c in costs.values())
            or any(not clauses or any(not proof or not set(proof) <= domain
                                       for proof in clauses) for clauses in rules.values())):
        raise Review("依据或代价不完整")
    if not pinned <= derive(base, rules):
        raise Review("要求保留的内容没有依据")
    # Only ancestors of a forbidden fact are candidates. Neighbor edges never imply proof.
    relevant, todo = set(blocked), list(blocked)
    while todo:
        for clause in rules.get(todo.pop(), ()):
            for source in clause:
                if source not in relevant:
                    relevant.add(source)
                    todo.append(source)
    candidates = sorted((base & relevant) - forced - pinned)
    if len(candidates) > limit:
        raise Review("超过试验规模，不静默截断路径")
    best, plans = None, []
    for n in range(len(candidates)+1):
        for extra in combinations(candidates, n):
            lost = forced | set(extra)
            score = sum(costs[key] for key in sorted(lost))
            if best is not None and score > best:
                continue
            known = derive(base - lost, rules)
            if known & blocked or not pinned <= known:
                continue
            if score != best:
                best, plans = score, []
            plans.append(lost)
    if len(plans) != 1:
        raise Review("保留与撤回冲突，或存在代价相同的多种取舍")
    return plans[0]


def access(*, age, days, importance, match, intent="ambient", muted=False,
           revoked=False, expired=False, pinned=False):
    """Illustrative gates for one already matched fact. Numeric values are hypotheses."""
    if revoked:
        return "blocked"
    if not (0 <= importance <= 1 and 0 <= match <= 1 and isfinite(age) and age >= 0
            and type(days) is int and days >= 1):
        raise Review("不完整的活跃度输入")
    if intent not in ("ambient", "specific", "history"):
        raise Review("请求类型不明")
    if match < .65:
        return "no_match"
    if expired:
        return "historical" if intent == "history" else "inactive"
    if intent != "ambient":
        return "recall"
    if muted:
        return "quiet"
    half_life_days = (2 + 28 * importance) * min(4, 1 + log2(days))
    return "eligible" if pinned or 2.0 ** (-age / half_life_days) >= .25 else "dormant"
