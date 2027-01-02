"""Offline draft prefetch. Only accepts a permitted projection; never returns evidence.

An index belongs to one immutable scope (session, revision, eligibility). The
caller supplies a fresh scope token on every event and owns the release check.
The lab supplies synthetic records only. A preview grants no read/write authority.
"""
from array import array
from collections import Counter
from dataclasses import dataclass
import heapq
import math
import re
import unicodedata


CHINESE = re.compile(r"[\u3400-\u9fff]+")
LATIN = re.compile(r"[a-z0-9]+")
SKIP = frozenset("""现在 今天 昨天 明天 以前 之前 这个 那个 这次 上次 还有 什么 怎么 多少 可以
就是 记得 记不 不记 我们 咱们 我的 你的 记忆 事情 时候 一下 还是 自己 已经 那个 来着
那里 那里 当时 哪个 最近 刚才 之前 上个 个月 去年 这个 本月 上月 哪儿 哪里 谁的 有没有
真的 可能 这样 昨晚 今天 明天 知道 什么 你还 你还记 还记 还记得 你还记得 的是 的那 那个""".split())
PRIVATE = re.compile(r"别查记忆|不要查记忆|不用记忆|别联想|别记录|不想聊|密码|验证码|密钥|"
                     r"sk-[\w-]{8}|bearer\s|(?:api.?key|password|token)\s*[:=]", re.I)
SWITCH = re.compile(r"^(?:换个话题|说点别的|不说这个|另外一件事|另一个话题)")
REFERENCE = re.compile(r"刚才|那家|那个|那里|它的|继续说|上面那")
POST_LIMIT = 1024
VISIT_LIMIT = 4096
FEATURE_LIMIT = 32
CANDIDATES = 48
MAX_TEXT = 480


class ScopeChanged(Exception):
    """The caller must acquire a new authorized projection, never reuse the old one."""


def normalize(s):
    return unicodedata.normalize("NFKC", s).casefold()


def chunks(segment):
    # Prefixes for ASCII names, overlapping spans for short Chinese entities.
    # A longer span composed entirely of filler must not regain a rare-word bonus.
    for match in CHINESE.finditer(segment):
        word = match[0]
        for end in range(2, len(word)+1):
            for width in (2, 3, 4):
                if end >= width:
                    key = word[end-width:end]
                    # A shared particle should not give the same phrase three
                    # extra votes when the user corrects an entity name.
                    if key.startswith("的") or key.endswith("的"):
                        continue
                    if key not in SKIP and (width == 2 or key[:2] not in SKIP and key[-2:] not in SKIP):
                        yield key
    for match in LATIN.finditer(segment):
        word = match[0]
        if word.isdigit():
            if len(word) >= 2:
                yield word[:24]
        else:
            for n in range(2, min(len(word), 24)+1):
                yield word[:n]


class Terms:
    """On edits rescan just the changed character run and its left boundary."""
    def __init__(self):
        self.value = ""
        self.counts = Counter()

    def update(self, text):
        old = self.value
        i = len(old) if text.startswith(old) else next(
            (j for j, (x,y) in enumerate(zip(old, text)) if x != y), min(len(old),len(text)))
        start = max(0, i-3)
        while start and old[start-1].isascii() and old[start-1].isalnum():
            start -= 1
        # Common prefix cancels out. Include the entire edited Latin token.
        if old != text:
            self.counts.subtract(chunks(old[start:]))
            self.counts.update(chunks(text[start:]))
        self.counts += Counter()
        self.value = text
        return self.counts.keys()


def month_hint(text, month):
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise ValueError("invalid calendar anchor")
    year, number = map(int, month.split("-"))
    if "上个月" in text or "上月" in text:
        return f"{year-(number == 1):04d}-{(number-2)%12+1:02d}"
    if "本月" in text or "这个月" in text:
        return month
    match = re.search(r"(?:(\d{4})年)?(1[012]|0?[1-9])月", text)
    if match:
        return f"{match[1] or year}-{int(match[2]):02d}"
    return ""


@dataclass(frozen=True)
class Preview:
    ids: tuple = ()
    visits: int = 0
    changed: int = 0
    broad: bool = False
    reason: str = ""


class Index:
    def __init__(self, rows, scope):
        if not isinstance(scope, str) or not scope:
            raise ValueError("scope is required")
        self.scope = scope
        self.ids, self.months = [], []
        self.by_id, self.postings, self.edges = {}, {}, {}
        self.groups, self.siblings = {}, {}
        for row in rows:
            if row.get("ambient") is not True or any(row.get(k) for k in ("muted","expired","withdrawn","deleted")):
                continue
            key = row["id"]
            if not isinstance(key, str) or not key or key in self.by_id:
                raise ValueError("duplicate or missing id")
            n = len(self.ids)
            self.by_id[key] = n
            self.ids.append(key)
            self.months.append(row["at"][:7])
            # A group summary can mention hidden members. Only index eligible
            # details and derive group neighbours from those details.
            for term in set(chunks(normalize(row["text"]))):
                if term not in self.postings:
                    self.postings[term] = array("I")
                posting = self.postings[term]
                if posting is not None:
                    if len(posting) >= POST_LIMIT:
                        self.postings[term] = None
                    else:
                        posting.append(n)
            group = row.get("group")
            if group:
                if group not in self.groups:
                    self.groups[group] = n
                else:
                    leader = self.groups[group]
                    members = self.siblings.setdefault(leader, [leader])
                    if len(members) < 16:
                        members.append(n)
                    self.siblings[n] = members
            if row.get("neighbors"):
                self.edges[n] = tuple(heapq.nlargest(8, (
                    (float(e["weight"]) * (1 if e["layer"] == 1 else .7), e["id"])
                    for e in row["neighbors"] if e["layer"] in (1, 2)
                    and 0 < e["weight"] <= 1)))
        self.groups.clear()
        self.edges = {n: tuple((w, self.by_id[k]) for w,k in values if k in self.by_id)
                      for n,values in self.edges.items()}

    def select(self, terms):
        choices = []
        broad = False
        for term in terms:
            if term not in self.postings:
                continue
            posting = self.postings[term]
            if posting is None:
                broad = True
                continue
            choices.append((len(posting), -len(term), term))
        chosen = {}
        budget = VISIT_LIMIT
        for size, _, key in sorted(choices):
            if len(chosen) >= FEATURE_LIMIT or size > budget:
                broad = True
                break
            budget -= size
            chosen[key] = round(100 * min(len(key)-1, 5) * (1+math.log((len(self.ids)+1)/(size+1))))
        return chosen, broad


class Draft:
    """A single ordered input stream, isolated from the durable memory graph."""
    def __init__(self, index):
        self.index = index
        self.seq = -1
        self.stale = False
        self.last_clock = -1
        self._reset()

    def _clear_input(self):
        self.parser = Terms()
        self.terms = {}
        self.scores = {}

    def _reset(self):
        self._clear_input()
        self.history = []
        self.pending = None

    def _guard(self, scope, now):
        if self.stale or scope != self.index.scope:
            self._reset()
            self.stale = True
            raise ScopeChanged()
        if not math.isfinite(now) or now < self.last_clock:
            self._reset()
            raise ValueError("invalid monotonic clock")
        self.last_clock = now

    def _rank(self, text, month, now):
        idx = self.index
        selected, broad = idx.select(self.parser.update(text))
        delta = self.terms.keys() ^ selected.keys()
        visits = 0
        for term in delta:
            change = selected[term] if term in selected else -self.terms[term]
            posting = idx.postings[term]
            visits += len(posting)
            for n in posting:
                score = self.scores.get(n, 0) + change
                if score:
                    self.scores[n] = score
                else:
                    self.scores.pop(n, None)
        self.terms = selected
        target = month_hint(text, month)
        # The recorded month is only a hint. Event date and recording date can differ.
        pool = {n: s * (1.20 if target and idx.months[n] == target else 1)
                for n,s in self.scores.items()}
        if not SWITCH.search(text) and REFERENCE.search(text):
            for n, stamp in self.history:
                age = now-stamp
                if age < 180:
                    pool[n] = pool.get(n,0) + 120 * 2**(-age/45)
        order = lambda n: (-pool[n], idx.ids[n])
        extra = {}
        for n in heapq.nsmallest(3, pool, key=order):
            # Expand exactly one hop. Competing neighbours share a bounded bonus.
            edges = idx.edges.get(n, ())
            for strength, other in edges:
                if n != other:
                    extra[other] = max(extra.get(other,0), pool[n]*.30*strength/math.sqrt(len(edges)))
            for other in idx.siblings.get(n, ()):
                if n != other:
                    extra[other] = max(extra.get(other,0), pool[n]*.12)
        for n, bonus in extra.items():
            pool[n] = pool.get(n,0) + bonus
        keys = heapq.nsmallest(CANDIDATES, pool, key=order)
        return Preview(tuple(idx.ids[n] for n in keys), visits, len(delta), broad or len(pool)>CANDIDATES)

    def event(self, seq, kind, text, *, scope, now, month):
        self._guard(scope, now)
        if type(seq) is not int or seq < 0 or not isinstance(text, str):
            self._reset()
            raise ValueError("invalid event")
        if seq <= self.seq:
            return None
        self.seq = seq
        self.pending = None
        if kind == "reset":
            self._reset()
            return Preview(reason="reset")
        if kind not in ("preview", "submit", "marked"):
            self._reset()
            raise ValueError("invalid kind")
        if kind == "marked" or not text.strip() or len(text)>MAX_TEXT or PRIVATE.search(text):
            self._clear_input()
            if kind == "submit":
                self.history.clear()
            return Preview(reason="skip")
        text = normalize(text)
        if kind == "submit" and SWITCH.search(text):
            self.history.clear()
        try:
            result = self._rank(text, month, now)
        except Exception:
            self._reset()
            raise
        if kind == "submit":
            self._clear_input()
            self.pending = seq
        return result

    def released(self, seq, key, *, scope, now):
        """Only the trusted final reader may supply an independently checked ID."""
        self._guard(scope, now)
        if self.pending is None or self.pending != seq or key not in self.index.by_id:
            raise ValueError("no matching turn or eligible receipt")
        self.pending = None
        n = self.index.by_id[key]
        self.history = ([(k,t) for k,t in self.history if k!=n and now-t<180]+[(n,now)])[-3:]
