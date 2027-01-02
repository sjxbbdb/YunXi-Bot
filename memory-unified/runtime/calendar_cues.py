"""Resolve calendar coordinates locally. A date or ordinal is never permission to quote."""
from calendar import monthrange
from datetime import date, timedelta
import re
from unicodedata import normalize

from dream import dates
from tree3 import number, date_parts

_NUM = r'[0-9零〇一二两三四五六七八九十百千万]{1,12}'
_ORD = re.compile(rf'第\s*({_NUM})\s*(?:次|轮|场|届|回|期)')
_RELATIVE = re.compile(rf'({_NUM})\s*(?:天|日)\s*([前后])')
_TODAY = re.compile(
    rf'(?:今天|今日)(?:是|为|算作)?\s*((?:{_NUM}年)?{_NUM}月{_NUM}[日号]|\d{{4}}-\d{{2}}-\d{{2}})'
    rf'|((?:{_NUM}年)?{_NUM}月{_NUM}[日号]|\d{{4}}-\d{{2}}-\d{{2}})(?:是|为)(?:今天|今日)')


def integer(text):
    if text.isascii():
        return int(text)
    if any(x.isascii() for x in text):
        return None
    if not set(text).intersection('十百千万'):
        return number(text)
    total = section = 0
    previous, digit = 10000, None
    seen_wan = False
    for ch in text:
        if ch in '零〇':
            if digit is not None:
                return None
            continue
        if ch in '十百千万':
            unit = 10**('十百千万'.index(ch)+1)
            if unit == 10000:
                if seen_wan or not (section or digit):
                    return None
                seen_wan, total = True, (section+(digit or 0))*unit
                previous, section = 10000, 0
            else:
                if unit >= previous or (digit is None and not (unit==10 and not section)):
                    return None
                section += (digit or 1)*unit
                previous = unit
            digit = None
        elif digit is None:
            digit = number(ch)
        else:
            return None
    return total+section+(digit or 0)


def ordinal(text):
    values = {integer(n) for n in _ORD.findall(normalize('NFKC',text))}
    if len(values)==1:
        value = values.pop()
        if value and value>0:
            return value
    return None


# Fixed civil-calendar dates only. Movable and lunar festivals need an
# independent calendar source and must not fall through to an estimated day.
_FIXED = {'元旦':(1,1),'情人节':(2,14),'妇女节':(3,8),'劳动节':(5,1),'儿童节':(6,1),
          '教师节':(9,10),'国庆节':(10,1),'双十一':(11,11),'双十二':(12,12),
          '平安夜':(12,24),'圣诞节':(12,25)}
_YEAR = r'(?:[0-9〇零一二三四五六七八九]{4}年|去年|前年|今年|明年)'
_ANCHOR = re.compile(
    rf'(?P<year>{_YEAR})?(?P<fest>{"|".join(_FIXED)})(?:当天)?'
    rf'(?:(?P<side>前|后)(?:的|那)?(?:第(?P<count>{_NUM}))?个?(?:周|星期)(?P<weekday>[一二三四五六日天])'
    rf'|往?(?P<sign>前|后)数?第?(?P<offset>{_NUM})(?:天|日))?')
_SLASH = re.compile(rf'(?<![\d/])(?P<year>{_YEAR})?(?P<m>\d{{1,2}})/(?P<d>\d{{1,2}})(?![\d/])')
_MONTH_POSITION = re.compile(
    rf'(?:(?P<year>{_YEAR})?(?P<m>{_NUM})月|(?P<rel>上|本|这|下)个?月)(?:的)?'
    rf'(?:(?P<direction>最后|倒数第?|第)(?P<n>{_NUM})(?:个?(?:周|星期)(?P<week>[一二三四五六日天])|[天日])'
    rf'|(?P<end>末日|收尾那天|最后那天))')


def _year_for(label, ref):
    if label and len(label)==5:
        return number(label[:-1])
    if ref:
        return ref.year+{'去年':-1,'前年':-2,'明年':1}.get(label,0)
    return None


def _calendar_positions(text, ref, result):
    def convert(hit):
        fields = hit.groupdict()
        y = _year_for(fields.get('year'),ref)
        if not y:
            return ' '
        try:
            if fields.get('fest'):
                target = date(y,*_FIXED[hit['fest']])
                if hit['side']:
                    if not hit['year'] and (target-ref).days > 183:
                        target = target.replace(year=y-1)
                    n = integer(hit['count']) if hit['count'] else 1
                    if not n:
                        return ' '
                    step = -1 if hit['side']=='前' else 1
                    wd = '一二三四五六日天'.index(hit['weekday'])%7
                    # Strictly before/after, including when weekdays coincide.
                    distance = ((wd-target.weekday())*step)%7 or 7
                    target += timedelta(days=step*(distance+7*(n-1)))
                elif hit['offset']:
                    delta = integer(hit['offset'])
                    if not delta:
                        return ' '
                    target += timedelta(days=delta if hit['sign']=='后' else -delta)
                elif hit.string[hit.end():].lstrip().startswith(('前','后','之前','之后','往前','往后')):
                    return ' '
            elif 'd' in fields:
                if not fields.get('year'):
                    return ' '
                target = date(y,int(hit['m']),int(hit['d']))
            else:
                if hit['rel']:
                    y, index = divmod(y*12+ref.month-1+{'上':-1,'下':1}.get(hit['rel'],0),12)
                    m = index+1
                else:
                    m = integer(hit['m'])
                n = integer(hit['n']) if hit['n'] else 1
                if not n or not m:
                    return ' '
                reverse = hit['direction']!='第'
                edge = date(y,m,monthrange(y,m)[1] if reverse else 1)
                step = -1 if reverse else 1
                if hit['week']:
                    wd = '一二三四五六日天'.index(hit['week'])%7
                    shift = ((wd-edge.weekday())*step)%7+7*(n-1)
                else:
                    shift = n-1
                target = edge+timedelta(days=step*shift)
                if target.month!=m or target.year!=y:
                    return ' '
            if not any(fields.get(k) for k in ('year','rel','offset','side')):
                # An omitted year is a partial coordinate, not permission to
                # discard a matching date in the previous year.
                result.add(target.isoformat()[5:])
            else:
                result.add(target.isoformat())
        except (ValueError,OverflowError):
            pass
        return ' '
    for rule in (_ANCHOR,_SLASH,_MONTH_POSITION):
        text = rule.sub(convert,text)
    return text


def resolve(text, as_of):
    """Use the supplied local civil day. Keep a missing year open in explicit dates."""
    ref = date.fromisoformat(as_of[:10]) if as_of else None
    text = normalize('NFKC',text)
    days = set()
    if '今天' in text or '今日' in text:
        anchors = []
        for hit in _TODAY.finditer(text):
            parsed = date_parts(hit[1] or hit[2])[1]
            if len(parsed)!=1:
                ref = None
                continue
            y,m,d = parsed.pop()
            if not m or not d or not (ref or y):
                ref = None
                continue
            try:
                candidate = date(y or ref.year,m,d)
                if not y and (candidate-ref).days > 183:
                    candidate = candidate.replace(year=candidate.year-1)
                anchors.append(candidate)
            except ValueError:
                ref = None
        if anchors:
            ref = anchors[0] if len(set(anchors))==1 else None
            text = _TODAY.sub(' ',text)
    text = _calendar_positions(text,ref,days)
    if ref:
        for amount, sign in _RELATIVE.findall(text):
            value = integer(amount)
            if value is not None:
                try:
                    days.add((ref+timedelta(days=value if sign=='后' else -value)).isoformat())
                except OverflowError:
                    continue
    rest, raw = date_parts(_RELATIVE.sub(' ',text))
    for y,m,d in raw:
        if m and d:
            days.add(f'{y:04d}-{m:02d}-{d:02d}' if y else f'{m:02d}-{d:02d}')
    if ref:
        days.update(dates(rest,ref)[1])
    return days
