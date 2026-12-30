"""Retrieve specific evidence first, then complete a question from its sibling event.
Scores are recomputed from the current allowed projection and never stored as facts.
"""
import re,math,unicodedata,datetime
from collections import Counter,defaultdict
from association import grams
from context import require,is_direct
_DIGIT = "零一二三四五六七八九"
_SMALL = r"(?:[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九]|[0-9]{1,2})"
_YEAR = r"(?:[0-9]{4}|[〇零一二三四五六七八九]{4})"
_DATE = re.compile(
    rf"(?<![0-9零〇一二两三四五六七八九十第])(?:"
    rf"(?P<isoYear>[0-9]{{4}})(?P<sep>[-/])(?P<isoMonth>[0-9]{{1,2}})(?P=sep)(?P<isoDay>[0-9]{{1,2}})(?![0-9])|"
    rf"(?:(?P<year>{_YEAR})年\s*)?(?:(?P<month>{_SMALL})月\s*)?(?P<day>{_SMALL})[日号])"
)
_WORDS = re.compile(r"[A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)*|[\u3400-\u9fff]+")
_QUOTED = re.compile(r'《([^》]+)》|「([^」]+)」|『([^』]+)』|“([^”]+)”|"([^"]+)"')


def normalized(text):
    return unicodedata.normalize("NFKC", text).casefold()


def number(value):
    if value is None or value.isascii():
        return int(value) if value is not None else 0
    value = value.replace("〇", "零").replace("两", "二")
    if "十" in value:
        tens, ones = value.split("十")
        return 10 * (_DIGIT.index(tens) if tens else 1) + (_DIGIT.index(ones) if ones else 0)
    return int("".join(str(_DIGIT.index(c)) for c in value))


def date_parts(text):
    dates = set()

    def capture(match):
        iso = match["isoYear"] is not None
        year, month, day = (number(match[k]) for k in (
            ("isoYear", "isoMonth", "isoDay") if iso else ("year", "month", "day")
        ))
        try:
            if ((iso or match["year"] is not None) and not year
                    or (iso or match["month"] is not None) and not month):
                return match[0]
            datetime.date(year or 2000, month or 1, day)
        except ValueError:
            return match[0]
        dates.add((year, month, day))
        return " "

    return _DATE.sub(capture, text), dates


def date_match(query, record):
    """A missing month or year is weaker evidence than the full requested date."""
    if not query or not record:
        return 0
    grade = -1
    for ask in query:
        for found in record:
            if any(a and b and a != b for a, b in zip(ask, found)):
                continue
            if all(not a or b for a, b in zip(ask, found)):
                return 2
            grade = 1
    return grade


def words(s):
    s=unicodedata.normalize('NFKC',s).casefold()
    return grams(s)|set(re.findall('[a-z][a-z0-9_./-]{2,}|[0-9]{3,}',s))
def coverage(tokens,df):
    # Avoid counting every overlapping bigram in a single phrase.
    selected=[];value=0
    for w in sorted(tokens,key=lambda w:(-len(w),df[w],w)):
        if any(w in s for s in selected):continue
        value+=(len(w)-1)**1.45/math.sqrt(max(1,df[w]))
        selected.append(w)
        if len(selected)>=8:break
    return value
def explicit(view,groups,query,limit=5,*,tree=True,originals=None):
    require(1<=limit<=12 and query.strip(),'missing search')
    if re.fullmatch(r'#\d+',query.strip()):
        return [dict(version=v,text=r['text'],via=[],score=1) for v,r in view.by.items() if view.ok(v,True) and r['number']==query.strip()]
    if re.search('(?:不|无)用(?:找|查|回忆)|别翻旧账|随便聊',query):return []
    allowed={v:m for v,m in view.by.items() if view.ok(v,True) and (not m['muted'] or is_direct(query,m))}
    dates=date_parts(normalized(query))[1]
    dates_by_id={v:date_parts(normalized(r['text']))[1] for v,r in allowed.items()} if dates else {}
    titles=[s for s in re.findall('《([^》]{2,})》',query)]
    if dates:
        allowed={v:m for v,m in allowed.items() if date_match(dates,dates_by_id[v])!=-1}
    if titles and any(t in m['text'] for t in titles for m in allowed.values()):
        allowed={k:m for k,m in allowed.items() if any(t in m['text'] for t in titles)}
    branch={v:tuple(row) for row in groups for v in row if v in allowed} if tree else {}
    parts=[p for p in re.split(r'[；，。！？,;!?\n]',query) if words(p)]
    if not parts:return []
    tokens={v:words(r['text'])|words((originals or {}).get(v,'')) for v,r in allowed.items()};df=Counter(x for ws in tokens.values() for x in ws)
    q=[words(p) for p in parts];common=set.union(*q)
    scores={};anchors=defaultdict(list)
    for v,w in tokens.items():
        both=w&common
        if not both:continue
        vals=[coverage(w&x,df) for x in q]
        scores[v]=vals
        group=branch.get(v,(v,))
        anchors[group].append(v)
    found=[]
    for group,vs in anchors.items():
        supports=[max(vs,key=lambda v:scores[v][i]) for i in range(len(q))]
        strengths=[scores[w][i] for i,w in enumerate(supports)]
        for v in vs:
            own=scores[v]
            # Only bridge through a sibling if the selected record itself answers part of the question.
            same={i:anchor for i,anchor in enumerate(supports) if anchor!=v and strengths[i]>own[i] and strengths[i]>=.55}
            via=list(dict.fromkeys(same.values()))
            literal=common&tokens[v];width=max(map(len,literal),default=0)
            relevant=sum(own)
            if not relevant:continue
            if width<3 and len(literal)<2 and (len(common)>3 or relevant<.36) and not via:continue
            answer=sum(s*(1.55 if re.search('哪|几|谁|多少|什么|怎么|结果|最后|来着|何时',p) else 1) for p,s in zip(parts,own))
            if via and any(x>=.3 for x in own):
                # The event identifies the right group. The requested field chooses the record.
                bonus=sum(strengths[i]-own[i] for i in same)
                answer+=bonus+.5*min(bonus,answer)
            elif len(q)>1 and not via and sum(strengths)<1.2 and width<4:continue
            if sum(strengths)<.5 and width<4:continue
            if dates and date_match(dates,dates_by_id[v])==2:answer+=10
            found.append(dict(version=v,text=allowed[v]['text'],score=round(answer,5),via=via))
    return sorted(found,key=lambda x:(-x['score'],x['version']))[:limit]
