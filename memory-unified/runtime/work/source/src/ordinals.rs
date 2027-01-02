//! Extract only explicit event ordinals from an independently written summary.

pub(super) fn ordinal(summary: &str) -> Option<u64> {
    let mut candidates = summary.split('第').skip(1).filter_map(|tail| {
        let tail = tail.trim_start();
        let end = tail.find(|c| {
            arabic_digit(c).is_none() && chinese_digit(c).is_none() && unit(c).is_none()
        })?;
        let (number, rest) = tail.split_at(end);
        (!number.is_empty()
            && rest
                .trim_start()
                .starts_with(['次', '轮', '场', '期', '届', '回']))
        .then_some(number)
    });
    let number = candidates.next()?;
    if candidates.next().is_some() {
        return None;
    }
    let value = if number.chars().all(|c| arabic_digit(c).is_some()) {
        digits(number, arabic_digit)?
    } else if number.chars().all(|c| chinese_digit(c).is_some()) {
        digits(number, chinese_digit)?
    } else {
        chinese_number(number, 100_000_000)?
    };
    (value > 0).then_some(value)
}

fn digits(number: &str, digit: fn(char) -> Option<u64>) -> Option<u64> {
    number.chars().try_fold(0u64, |value, c| {
        value.checked_mul(10)?.checked_add(digit(c)?)
    })
}

fn arabic_digit(c: char) -> Option<u64> {
    match c {
        '0'..='9' => Some(u64::from(c as u32 - '0' as u32)),
        '０'..='９' => Some(u64::from(c as u32 - '０' as u32)),
        _ => None,
    }
}

fn chinese_digit(c: char) -> Option<u64> {
    match c {
        '零' | '〇' => Some(0),
        '一' => Some(1),
        '二' | '两' | '兩' => Some(2),
        '三' => Some(3),
        '四' => Some(4),
        '五' => Some(5),
        '六' => Some(6),
        '七' => Some(7),
        '八' => Some(8),
        '九' => Some(9),
        _ => None,
    }
}

fn unit(c: char) -> Option<u64> {
    match c {
        '十' => Some(10),
        '百' => Some(100),
        '千' => Some(1_000),
        '万' | '萬' => Some(10_000),
        '亿' | '億' => Some(100_000_000),
        _ => None,
    }
}

fn chinese_number(number: &str, largest: u64) -> Option<u64> {
    for (markers, scale) in [(['亿', '億'], 100_000_000), (['万', '萬'], 10_000)] {
        let Some((high, low)) = number.split_once(markers) else {
            continue;
        };
        if scale > largest {
            return None;
        }
        let high = chinese_number(high, scale / 10)?;
        let low = if low.is_empty() {
            0
        } else {
            let remainder = low.strip_prefix(['零', '〇']);
            let value = chinese_number(remainder.unwrap_or(low), scale / 10)?;
            if remainder.is_some() != (value < scale / 10) {
                return None;
            }
            value
        };
        return Some(high * scale + low);
    }

    let mut value = 0;
    let mut previous = 10_000;
    let mut digit = None;
    let mut skipped = false;
    for c in number.chars() {
        if let Some(n) = chinese_digit(c) {
            if digit.is_some() || (n == 0 && (skipped || value == 0)) {
                return None;
            }
            if n == 0 {
                skipped = true;
            } else {
                digit = Some(n);
            }
            continue;
        }
        let position = unit(c)?;
        if position > largest
            || position >= previous
            || (value != 0 && skipped != (position * 10 < previous))
        {
            return None;
        }
        let factor = digit
            .take()
            .or_else(|| (value == 0 && position == 10).then_some(1))?;
        value += factor * position;
        previous = position;
        skipped = false;
    }
    if digit.is_some() && value != 0 && skipped != (10 < previous) {
        return None;
    }
    if skipped && digit.is_none() {
        return None;
    }
    let value = value + digit.unwrap_or(0);
    (value > 0).then_some(value)
}

#[cfg(test)]
mod tests {
    use super::ordinal;

    #[test]
    fn accepts_explicit_numbers_and_rejects_ambiguous_forms() {
        for (label, expected) in [
            ("观鸟·第000013次", Some(13)),
            ("第三场", Some(3)),
            ("第十五期", Some(15)),
            ("第二〇二四届", Some(2024)),
            ("第二千三百零五轮", Some(2305)),
            ("第一万零二回", Some(10002)),
            ("第一亿两千万次", Some(120000000)),
            ("第１２次", Some(12)),
            ("第一百二次", None),
            ("第一万零零二次", None),
            ("第二十十次", None),
            ("第2.5次", None),
            ("第2场和第二场", None),
            ("第0场和第二场", None),
            ("第4章", None),
            ("编号004", None),
            ("第18446744073709551616次", None),
        ] {
            assert_eq!(ordinal(label), expected, "{label}");
        }
    }
}
