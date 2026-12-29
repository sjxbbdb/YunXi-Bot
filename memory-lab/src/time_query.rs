use chrono::{Datelike, NaiveDate, NaiveTime, TimeDelta, TimeZone, Timelike};

use crate::{Result, Time};

#[derive(Debug)]
pub(crate) struct Window {
    pub from: Time,
    pub to: Time,
    pub remaining: String,
}

const INVALID_DATE: &str = "查询中的日期无效，请核对年月日";
const INVALID_CLOCK: &str = "查询中的时刻无效，请核对小时、分钟和时段";
const INVALID_RANGE: &str = "查询中的截止时间需晚于起始时间";

#[derive(Clone, Copy)]
enum Period {
    Am,
    Midday,
    Pm,
    Midnight,
}

#[derive(Clone, Copy)]
struct Clock {
    hour: u32,
    minute: u32,
    period: Option<Period>,
    colon: bool,
}

impl Clock {
    fn minute_of_day(self, inherited: Option<Period>) -> Result<NaiveTime> {
        let inherited = inherited.filter(|_| !self.colon || (1..=12).contains(&self.hour));
        let hour = match self.period.or(inherited) {
            Some(Period::Am) if self.hour <= 12 => self.hour,
            Some(Period::Midday) if (1..=2).contains(&self.hour) => self.hour + 12,
            Some(Period::Midday) if (11..=14).contains(&self.hour) => self.hour,
            Some(Period::Pm) if (1..=11).contains(&self.hour) => self.hour + 12,
            Some(Period::Pm) if (12..=23).contains(&self.hour) => self.hour,
            Some(Period::Midnight) if self.hour == 12 => 0,
            Some(Period::Midnight) if self.hour <= 11 => self.hour,
            None => self.hour,
            _ => return Err(INVALID_CLOCK.into()),
        };
        NaiveTime::from_hms_opt(hour, self.minute, 0).ok_or_else(|| INVALID_CLOCK.into())
    }
}

fn take_prefix<'a>(text: &'a str, words: &[&str]) -> Option<&'a str> {
    words.iter().find_map(|word| text.strip_prefix(word))
}

fn digit(ch: char) -> Option<u32> {
    ch.to_digit(10).or_else(|| match ch {
        '０'..='９' => Some(ch as u32 - '０' as u32),
        '零' | '〇' => Some(0),
        '一' => Some(1),
        '二' | '两' => Some(2),
        '三' => Some(3),
        '四' => Some(4),
        '五' => Some(5),
        '六' => Some(6),
        '七' => Some(7),
        '八' => Some(8),
        '九' => Some(9),
        _ => None,
    })
}

fn number_char(ch: char) -> bool {
    digit(ch).is_some() || matches!(ch, '十' | '百' | '千' | '万')
}

fn number_prefix(text: &str, predicate: impl Fn(char) -> bool) -> Option<(&str, &str)> {
    let end = text.find(|ch| !predicate(ch)).unwrap_or(text.len());
    (end != 0).then(|| text.split_at(end))
}

fn decimal_char(ch: char) -> bool {
    ch.is_ascii_digit() || ('０'..='９').contains(&ch)
}

fn number(text: &str) -> Option<u32> {
    if let Some((tens, units)) = text.split_once('十') {
        let single_digit = |s: &str, default| {
            if s.is_empty() {
                return Some(default);
            }
            let mut chars = s.chars();
            let value = digit(chars.next()?)?;
            chars.next().is_none().then_some(value)
        };
        return Some(single_digit(tens, 1)? * 10 + single_digit(units, 0)?);
    }
    text.chars().try_fold(0u32, |value, ch| {
        value.checked_mul(10)?.checked_add(digit(ch)?)
    })
}

fn calendar_date(year: &str, month: &str, day: &str) -> Option<NaiveDate> {
    let year = i32::try_from(number(year)?).ok()?;
    (1..=9999).contains(&year).then_some(())?;
    NaiveDate::from_ymd_opt(year, number(month)?, number(day)?)
}

fn shift_day(date: NaiveDate, days: i64) -> Result<NaiveDate> {
    date.checked_add_signed(TimeDelta::days(days))
        .ok_or_else(|| INVALID_DATE.into())
}

fn date_prefix(text: &str, reference: NaiveDate) -> Result<Option<(NaiveDate, &str)>> {
    for (word, offset) in [
        ("大前天", -3),
        ("前天", -2),
        ("昨天", -1),
        ("昨日", -1),
        ("今天", 0),
        ("今日", 0),
        ("明天", 1),
        ("明日", 1),
        ("后天", 2),
        ("大后天", 3),
    ] {
        if let Some(rest) = text.strip_prefix(word) {
            return Ok(Some((shift_day(reference, offset)?, rest)));
        }
    }

    let iso = || {
        let (year, after_year) = number_prefix(text, decimal_char)?;
        (year.chars().count() == 4).then_some(())?;
        let (month, after_month) = number_prefix(after_year.strip_prefix('-')?, decimal_char)?;
        let (day, rest) = number_prefix(after_month.strip_prefix('-')?, decimal_char)?;
        if continues_identifier(rest) {
            return None;
        }
        Some((year, month, day, rest))
    };
    if let Some((year, month, day, rest)) = iso() {
        if month.chars().count() > 2 || day.chars().count() > 2 {
            return Err(INVALID_DATE.into());
        }
        let date = calendar_date(year, month, day).ok_or(INVALID_DATE)?;
        return Ok(Some((date, rest)));
    }

    let chinese = || {
        let (first, after_first) = number_prefix(text, number_char)?;
        let (year, month, after_month) =
            if let Some(after_year) = after_first.trim_start().strip_prefix('年') {
                let (month, after_month) = number_prefix(after_year.trim_start(), number_char)?;
                (Some(first), month, after_month)
            } else {
                (None, first, after_first)
            };
        let after_month = take_prefix(after_month.trim_start(), &["月"])?;
        let (day, after_day) = number_prefix(after_month.trim_start(), number_char)?;
        let rest = take_prefix(after_day.trim_start(), &["日", "号"])?;
        Some((year, month, day, rest))
    };
    if let Some((year, month, day, rest)) = chinese() {
        let date = match year {
            Some(year) => calendar_date(year, month, day),
            None => number(month)
                .zip(number(day))
                .and_then(|(month, day)| NaiveDate::from_ymd_opt(reference.year(), month, day)),
        }
        .ok_or(INVALID_DATE)?;
        return Ok(Some((date, rest)));
    }
    Ok(None)
}

fn clock_prefix(text: &str) -> Option<(Clock, &str)> {
    let period = [
        (Period::Am, &["清晨", "早晨", "早上", "上午"][..]),
        (Period::Midday, &["中午", "正午"]),
        (Period::Pm, &["下午", "傍晚", "晚上", "夜里", "夜间"]),
        (Period::Midnight, &["凌晨", "午夜"]),
    ]
    .iter()
    .find_map(|&(period, words)| take_prefix(text, words).map(|rest| (period, rest)));
    let (period, start) = match period {
        Some((period, rest)) => (Some(period), rest.trim_start()),
        None => (None, text),
    };
    let (hour, after_hour) = number_prefix(start, number_char)?;
    let after_hour = after_hour.trim_start();
    let hour_value = number(hour).unwrap_or(u32::MAX);
    let (minute, rest, colon) = if let Some(after_colon) = take_prefix(after_hour, &[":", "："]) {
        let (minute, rest) = number_prefix(after_colon.trim_start(), decimal_char)?;
        if !hour.chars().all(decimal_char) {
            return None;
        }
        let valid_width = hour.chars().count() <= 2 && minute.chars().count() == 2;
        (
            if valid_width {
                number(minute)?
            } else {
                u32::MAX
            },
            rest,
            true,
        )
    } else {
        let after_point = take_prefix(after_hour, &["点", "時", "时"])?;
        let suffix = after_point.trim_start();
        if let Some(rest) = suffix.strip_prefix('半') {
            (30, rest, false)
        } else if let Some((minute, rest)) = number_prefix(suffix, number_char)
            && (rest.trim_start().starts_with('分')
                || rest.trim().is_empty()
                || rest
                    .trim_start()
                    .starts_with(['到', '至', '—', '～', '~', '-', '，', ',', '？', '?'])
                || rest.trim_start().starts_with("之间")
                || minute.chars().count() >= 2
                    && !rest
                        .trim_start()
                        .starts_with(['个', '张', '件', '人', '号']))
        {
            let rest = rest.trim_start().strip_prefix('分').unwrap_or(rest);
            (number(minute).unwrap_or(u32::MAX), rest, false)
        } else {
            if matches!(hour, "一" | "1" | "１") && suffix.starts_with(['儿', '也', '都']) {
                return None;
            }
            (0, after_point, false)
        }
    };
    if continues_identifier(rest) {
        return None;
    }
    Some((
        Clock {
            hour: hour_value,
            minute,
            period,
            colon,
        },
        rest,
    ))
}

fn identifier_char(ch: char) -> bool {
    ch.is_ascii_alphanumeric()
        || ('Ａ'..='Ｚ').contains(&ch)
        || ('ａ'..='ｚ').contains(&ch)
        || decimal_char(ch)
        || matches!(ch, '_' | '-' | '/' | '.' | '#' | ':' | '：')
}

fn continues_identifier(rest: &str) -> bool {
    let mut chars = rest.chars();
    match chars.next() {
        Some('.' | ':' | '：') => chars.next().is_some_and(identifier_char),
        Some(ch) => ch != '-' && identifier_char(ch),
        None => false,
    }
}

struct Endpoint<'a> {
    date: Option<NaiveDate>,
    clock: Option<Clock>,
    rest: &'a str,
}

fn endpoint(text: &str, reference: NaiveDate) -> Result<Endpoint<'_>> {
    let (date, after_date) = match date_prefix(text, reference)? {
        Some((date, rest)) => (Some(date), rest),
        None => (None, text),
    };
    let (clock, rest) = match clock_prefix(after_date.trim_start()) {
        Some((clock, rest)) => (Some(clock), rest),
        None => (None, after_date),
    };
    Ok(Endpoint { date, clock, rest })
}

fn end_of_range<'a>(
    after_connector: &'a str,
    left_date: NaiveDate,
    reference: NaiveDate,
) -> Result<Option<Endpoint<'a>>> {
    let text = after_connector.trim_start();
    if let Some(after_day) = take_prefix(text, &["次日", "翌日", "第二天"]) {
        let (clock, rest) = match clock_prefix(after_day.trim_start()) {
            Some((clock, rest)) => (Some(clock), rest),
            None => (None, after_day),
        };
        return Ok(Some(Endpoint {
            date: Some(shift_day(left_date, 1)?),
            clock,
            rest,
        }));
    }
    let right = endpoint(text, reference)?;
    Ok((right.date.is_some() || right.clock.is_some()).then_some(right))
}

fn at(now: Time, date: NaiveDate, clock: NaiveTime) -> Result<Time> {
    now.offset()
        .from_local_datetime(&date.and_time(clock))
        .single()
        .ok_or_else(|| INVALID_DATE.into())
}

fn midnight(now: Time, date: NaiveDate) -> Result<Time> {
    at(now, date, NaiveTime::MIN)
}

fn range_bounds(now: Time, left: &Endpoint<'_>, right: &Endpoint<'_>) -> Result<(Time, Time)> {
    let date = left.date.unwrap_or(now.date_naive());
    let right_date = right.date.unwrap_or(date);
    let left_period = left.clock.and_then(|clock| clock.period);
    let right_period = right.clock.and_then(|clock| clock.period);
    let mut from_clock = left
        .clock
        .map(|clock| clock.minute_of_day(None))
        .transpose()?
        .unwrap_or(NaiveTime::MIN);
    let inherited = if right.date.is_none() {
        left_period
    } else {
        None
    };
    let to = right
        .clock
        .map(|clock| clock.minute_of_day(inherited))
        .transpose()?;
    if right_date == date
        && left_period.is_none()
        && matches!(right_period, Some(Period::Pm))
        && let Some(clock) = left.clock.filter(|clock| !clock.colon)
        && let Ok(hinted) = clock.minute_of_day(right_period)
        && to.is_some_and(|end| hinted < end)
    {
        from_clock = hinted;
    }
    let from = at(now, date, from_clock)?;
    let to = match to {
        Some(clock) => {
            // An explicit early-morning label can carry an evening range into
            // the next day. Plain reversed times remain invalid.
            let right_date = if right.date.is_none()
                && matches!(right_period, Some(Period::Midnight))
                && from_clock.hour() >= 12
                && clock < from_clock
            {
                shift_day(date, 1)?
            } else {
                right_date
            };
            at(now, right_date, clock)?
        }
        None => midnight(now, shift_day(right_date, 1)?)?,
    };
    if from >= to {
        return Err(INVALID_RANGE.into());
    }
    Ok((from, to))
}

fn single_bounds(now: Time, endpoint: &Endpoint<'_>) -> Result<(Time, Time)> {
    let date = endpoint.date.unwrap_or(now.date_naive());
    if let Some(clock) = endpoint.clock {
        let from = at(now, date, clock.minute_of_day(None)?)?;
        let to = from
            .checked_add_signed(TimeDelta::minutes(1))
            .ok_or(INVALID_CLOCK)?;
        return Ok((from, to));
    }
    Ok((midnight(now, date)?, midnight(now, shift_day(date, 1)?)?))
}

pub(crate) fn parse(query: &str, now: Time) -> Result<Option<Window>> {
    let mut found = None;
    let mut consumed = 0;
    let reference = now.date_naive();
    for (start, ch) in query.char_indices() {
        if start < consumed || ch.is_whitespace() {
            continue;
        }
        let before = query[..start].trim_end();
        let before_context = before
            .strip_suffix(['从', '在', '自'])
            .map_or(before, str::trim_end);
        let previous = query[..start].chars().next_back();
        if previous
            .is_some_and(|p| identifier_char(p) || (number_char(p) && number_char(ch)) || p == '第')
        {
            continue;
        }
        let left = endpoint(&query[start..], reference)?;
        if left.date.is_none() && left.clock.is_none() {
            continue;
        }
        let after_left = left.rest.trim_start();
        let right = take_prefix(after_left, &["一直到", "到", "至", "—", "～", "~", "-"])
            .map(|rest| end_of_range(rest, left.date.unwrap_or(reference), reference))
            .transpose()?
            .flatten();
        let rest = right.as_ref().map_or(left.rest, |right| right.rest);
        consumed = query.len() - rest.len();
        if take_prefix(
            rest.trim_start(),
            &["左右", "前后", "上下", "之前", "之后", "以前", "以后"],
        )
        .is_some()
            || ["大概", "大约", "差不多", "约莫", "约"]
                .iter()
                .any(|word| before_context.ends_with(word))
        {
            continue;
        }
        let bounds = if let Some(right) = right {
            range_bounds(now, &left, &right)?
        } else if left.date.is_some()
            || left
                .clock
                .is_some_and(|clock| clock.period.is_some() || clock.colon || clock.hour > 12)
        {
            single_bounds(now, &left)?
        } else {
            continue;
        };
        if found.is_some() {
            return Err("查询中有多个独立时间，请指定一个时间或连续区间".into());
        }
        let start = before_context.len();
        let tail = take_prefix(rest.trim_start(), &["之间", "期间"]).unwrap_or(rest);
        consumed = query.len() - tail.len();
        let remaining = [query[..start].trim(), tail.trim()]
            .into_iter()
            .filter(|part| !part.is_empty())
            .collect::<Vec<_>>()
            .join(" ");
        let remaining = remaining
            .trim_matches(|ch: char| ch.is_whitespace() || "，,。.!！?？；;、".contains(ch))
            .to_owned();
        found = Some(Window {
            from: bounds.0,
            to: bounds.1,
            remaining,
        });
    }
    Ok(found)
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::timestamp;

    fn window(query: &str, from: &str, to: &str, remaining: &str) {
        let now = timestamp("2026-01-01T01:20:00+08:00").unwrap();
        let result = parse(query, now).unwrap().unwrap();
        assert_eq!(result.from.to_rfc3339(), from);
        assert_eq!(result.to.to_rfc3339(), to);
        assert_eq!(result.remaining, remaining);
    }

    #[test]
    fn evening_applies_to_both_ends_and_removes_only_the_time() {
        window(
            "查在二〇二五 年 八 月 二 日 晚上七点半到八点之间的 FL-229",
            "2025-08-02T19:30:00+08:00",
            "2025-08-02T20:00:00+08:00",
            "查 的 FL-229",
        );
    }

    #[test]
    fn colloquial_minutes_do_not_require_a_unit() {
        window(
            "昨天下午四点二十到五点见了谁",
            "2025-12-31T16:20:00+08:00",
            "2025-12-31T17:00:00+08:00",
            "见了谁",
        );
        window(
            "明天上午九点05到九点35",
            "2026-01-02T09:05:00+08:00",
            "2026-01-02T09:35:00+08:00",
            "",
        );
    }

    #[test]
    fn pure_date_and_clock_ranges_are_independent_windows() {
        window(
            "2025-08-02",
            "2025-08-02T00:00:00+08:00",
            "2025-08-03T00:00:00+08:00",
            "",
        );
        window(
            "18:40 至 19:00？",
            "2026-01-01T18:40:00+08:00",
            "2026-01-01T19:00:00+08:00",
            "",
        );
        window(
            "1 月 1 日 08:04",
            "2026-01-01T08:04:00+08:00",
            "2026-01-01T08:05:00+08:00",
            "",
        );
        window(
            "上午十一点至13:00",
            "2026-01-01T11:00:00+08:00",
            "2026-01-01T13:00:00+08:00",
            "",
        );
    }

    #[test]
    fn relative_days_follow_the_reference_date_and_offset() {
        window(
            "我前天写了什么",
            "2025-12-30T00:00:00+08:00",
            "2025-12-31T00:00:00+08:00",
            "我 写了什么",
        );
        window(
            "昨天晚上十一点半到今天凌晨一点二十分",
            "2025-12-31T23:30:00+08:00",
            "2026-01-01T01:20:00+08:00",
            "",
        );
        window(
            "昨天晚上十一点半到凌晨一点二十分",
            "2025-12-31T23:30:00+08:00",
            "2026-01-01T01:20:00+08:00",
            "",
        );
        window(
            "昨天晚上十一点半到次日一点二十分",
            "2025-12-31T23:30:00+08:00",
            "2026-01-01T01:20:00+08:00",
            "",
        );
    }

    #[test]
    fn vague_clues_and_identifiers_remain_text() {
        let now = timestamp("2026-01-01T01:20:00+08:00").unwrap();
        for query in [
            "前阵子出门那天的 FL-229",
            "大约昨天",
            "大约在昨天",
            "八点左右",
            "一点也不想",
            "报告 ID-2025-02-30",
            "版本 V18:40",
        ] {
            assert!(parse(query, now).unwrap().is_none(), "{query}");
        }
    }

    #[test]
    fn invalid_explicit_windows_are_rejected() {
        let now = timestamp("2026-01-01T01:20:00+08:00").unwrap();
        for query in [
            "2025-02-29",
            "2025年 13月 2日",
            "昨天 24:00",
            "昨天 18:7",
            "昨天下午八点六十分",
            "23:30到01:20",
            "昨天和今天",
        ] {
            assert!(parse(query, now).is_err(), "{query}");
        }
    }
}
