use std::collections::{HashMap, HashSet};

pub(super) fn is_han(ch: char) -> bool {
    matches!(ch, '\u{3400}'..='\u{4dbf}' | '\u{4e00}'..='\u{9fff}' | '\u{f900}'..='\u{faff}' | '\u{20000}'..='\u{323af}')
}

pub(super) fn normalize(text: &str) -> String {
    text.chars()
        .map(|ch| match ch {
            '\u{ff01}'..='\u{ff5e}' => char::from_u32(ch as u32 - 0xfee0).unwrap_or(ch),
            _ => ch,
        })
        .flat_map(char::to_lowercase)
        .collect()
}

fn is_word(ch: char) -> bool {
    ch.is_alphanumeric() && !is_han(ch)
}

fn is_han_number(ch: char) -> bool {
    "零〇一二两三四五六七八九十百千万壹贰叁肆伍陆柒捌玖拾佰仟".contains(ch)
}

#[derive(Clone, Debug, Default)]
pub(super) struct Features {
    tokens: Vec<String>,
    grams: HashMap<String, u32>,
    pub(super) identifiers: HashSet<String>,
}

impl Features {
    pub(super) fn new(text: &str) -> Self {
        let normalized: Vec<char> = normalize(text).chars().collect();
        let mut features = Self::default();
        let mut start = 0;
        while let Some(&ch) = normalized.get(start) {
            let mut end = start + 1;
            if is_han(ch) {
                while normalized.get(end).is_some_and(|&ch| is_han(ch)) {
                    end += 1;
                }
                features.add_han(&normalized[start..end]);
            } else if is_word(ch) {
                while let Some(&next) = normalized.get(end) {
                    let joins = matches!(next, '-' | '.' | '/' | '_' | ':' | '#')
                        && normalized.get(end + 1).is_some_and(|&ch| is_word(ch));
                    if !is_word(next) && !joins {
                        break;
                    }
                    end += 1;
                }
                let word: String = normalized[start..end].iter().collect();
                if word.chars().any(char::is_numeric) {
                    features.identifiers.insert(word.clone());
                }
                if word.chars().count() >= 2 || word.chars().any(char::is_numeric) {
                    features.grams.insert(word.clone(), 4);
                }
                features.tokens.push(word);
            }
            start = end;
        }
        features
    }

    fn add_han(&mut self, run: &[char]) {
        self.tokens.extend(run.iter().map(char::to_string));
        for (index, &ch) in run.iter().enumerate() {
            if !is_han_number(ch) || (index > 0 && is_han_number(run[index - 1])) {
                continue;
            }
            let len = run[index..]
                .iter()
                .take_while(|&&ch| is_han_number(ch))
                .count();
            let ordinal = index > 0 && run[index - 1] == '第';
            let numbered = matches!(run.get(index + len), Some('号' | '批' | '期' | '版' | '代'));
            if ordinal || numbered {
                self.identifiers
                    .insert(run[index..index + len].iter().collect());
            }
        }
        // A few grammatical phrases would otherwise dominate short questions.
        let mut phrase: String = run.iter().collect();
        for filler in ["请问", "我想", "这个", "那个", "一下", "怎么", "什么"] {
            phrase = phrase.replace(filler, " ");
        }
        for segment in phrase.split_whitespace() {
            let chars: Vec<char> = segment.chars().collect();
            for bigram in chars.windows(2) {
                self.grams.insert(bigram.iter().collect(), 2);
            }
            for trigram in chars.windows(3) {
                self.grams.insert(trigram.iter().collect(), 3);
            }
        }
    }

    fn weight(&self) -> u64 {
        self.grams.values().map(|&weight| u64::from(weight)).sum()
    }

    fn overlap(&self, other: &Self) -> u64 {
        self.grams
            .iter()
            .filter(|(gram, _)| other.grams.contains_key(*gram))
            .map(|(_, &weight)| u64::from(weight))
            .sum()
    }

    fn conflicts_with(&self, other: &Self) -> bool {
        !self.identifiers.is_empty()
            && !other.identifiers.is_empty()
            && self.identifiers != other.identifiers
    }

    // The grouping thresholds are above the cap for weak overlap. When misses
    // make even a perfect match on the remaining grams insufficient, stop.
    fn grouping_similarity(&self, other: &Self, weight: u64, minimum: f64) -> Option<f64> {
        if self.tokens.is_empty() || other.tokens.is_empty() {
            return None;
        }
        if self.tokens == other.tokens {
            return Some(1.0);
        }
        let denominator = (weight + other.weight()) as f64;
        let mut possible = weight;
        for (gram, &weight) in &self.grams {
            if !other.grams.contains_key(gram) {
                possible -= u64::from(weight);
                if possible < 7 || 2.0 * possible as f64 / denominator < minimum {
                    return None;
                }
            }
        }
        let score = 2.0 * possible as f64 / denominator;
        (possible >= 7 && score >= minimum).then_some(score)
    }

    pub(super) fn similarity(&self, other: &Self) -> f64 {
        if self.tokens.is_empty() || other.tokens.is_empty() || self.conflicts_with(other) {
            return 0.0;
        }
        if self.tokens == other.tokens {
            return 1.0;
        }
        let shared = self.overlap(other);
        if shared < 4 {
            return 0.0;
        }
        let dice = 2.0 * shared as f64 / (self.weight() + other.weight()) as f64;
        if shared < 7 { dice.min(0.4) } else { dice }
    }
}

/// Weighted Sørensen–Dice keeps short shared phrases from linking long records.
#[cfg(test)]
pub fn affinity(a: &str, b: &str) -> f64 {
    Features::new(a).similarity(&Features::new(b))
}

/// Query coverage gives short lookups a chance even in long records.
pub fn relevance(query: &str, text: &str) -> f64 {
    let query = Features::new(query);
    let text = Features::new(text);
    if query.tokens.is_empty() || !query.identifiers.is_subset(&text.identifiers) {
        return 0.0;
    }
    if query.tokens == text.tokens {
        return 1.0;
    }
    let shared = query.overlap(&text);
    if shared > 0
        && text
            .tokens
            .windows(query.tokens.len())
            .any(|window| window == query.tokens)
    {
        return 0.95;
    }
    if shared < 4 {
        return 0.0;
    }
    let coverage = shared as f64 / query.weight() as f64;
    if shared < 7 {
        coverage.min(0.34)
    } else {
        0.9 * coverage
    }
}

/// Reuse broader layers on strong overlap and keep a separate label for new details.
pub fn group(text: &str, prior: &[(&str, &str, &str, &str)]) -> [String; 3] {
    let features: Vec<_> = prior.iter().map(|p| Features::new(p.3)).collect();
    group_indexed(text, prior, features.iter())
}
pub(super) fn group_indexed<'a>(
    text: &str,
    prior: &[(&str, &str, &str, &str)],
    features: impl Iterator<Item = &'a Features> + Clone,
) -> [String; 3] {
    let fresh = || ["主题", "事件", "细节"].map(|layer| new_label(layer, text, prior));
    if prior.is_empty() {
        return fresh();
    }
    let sentence = text.trim().trim_end_matches(['.', '。']);
    let previous = prior.iter().zip(features);
    if let Some((entry, _)) = previous
        .clone()
        .find(|(entry, _)| sentence == entry.3.trim().trim_end_matches(['.', '。']))
    {
        return [entry.0.into(), entry.1.into(), entry.2.into()];
    }
    let current = Features::new(text);
    let conflicting_topics: HashSet<_> = previous
        .clone()
        .filter(|(_, features)| current.conflicts_with(features))
        .map(|(entry, _)| entry.0)
        .collect();
    let weight = current.weight();
    let mut candidates = Vec::new();
    for (entry, features) in previous {
        if !conflicting_topics.contains(entry.0)
            && let Some(score) = current.grouping_similarity(features, weight, 0.48)
        {
            candidates.push((entry, score));
        }
    }
    let possible = candidates.iter().copied();
    let mut labels = fresh();
    if let Some((best, score)) = possible.clone().max_by(|a, b| a.1.total_cmp(&b.1)) {
        let mut nearby = possible.filter(|(_, candidate_score)| score - candidate_score < 0.04);
        if nearby.clone().any(|(entry, _)| entry.0 != best.0) {
            return labels;
        }
        labels[0] = best.0.into();
        if score >= 0.67 && nearby.all(|(entry, _)| entry.1 == best.1) {
            labels[1] = best.1.into();
        }
    }
    labels
}

// Cropping "S-179" to "S-1" would create a false identity during lookup.
fn excerpt_at(text: &str, preferred: usize, limit: usize) -> String {
    let chars: Vec<_> = text.chars().collect();
    let mut end = preferred.min(limit).min(chars.len());
    let is_part = |c: char| is_word(c) || matches!(c, '-' | '.' | '/' | '_' | ':' | '#');
    if end > 0 && end < chars.len() && is_part(chars[end - 1]) && is_part(chars[end]) {
        let left = end;
        while end < chars.len() && is_part(chars[end]) {
            end += 1
        }
        if end > limit {
            end = left;
            while end > 0 && is_part(chars[end - 1]) {
                end -= 1
            }
        }
    }
    let title: String = chars[..end].iter().collect();
    if title.trim().is_empty() {
        "长编号".into()
    } else {
        title.trim().into()
    }
}

fn new_label(layer: &str, text: &str, prior: &[(&str, &str, &str, &str)]) -> String {
    let clean: String = text
        .chars()
        .map(|ch| if ch.is_control() { ' ' } else { ch })
        .collect();
    let excerpt = clean.split_whitespace().collect::<Vec<_>>().join(" ");
    let excerpt = if excerpt.is_empty() {
        "记录"
    } else {
        &excerpt
    };
    // Extract progressively shorter titles without inventing a summary or discarding raw text.
    let clause = excerpt
        .split(['，', '。', '！', '？', '；', ',', '!', '?', ';'])
        .map(str::trim)
        .find(|s| s.chars().count() >= 4)
        .unwrap_or(excerpt);
    let head = [
        "已经",
        "终于",
        "准备",
        "计划在",
        "决定",
        "需要",
        "刚才",
        "正在",
        "完成了",
        "的结果",
        "第一次",
        "首次",
        "还是",
        "今天",
        "第",
    ]
    .into_iter()
    .filter_map(|marker| clause.find(marker))
    .filter(|&pos| clause[..pos].chars().count() >= 3)
    .min()
    .unwrap_or(clause.len());
    let (part, preferred) = match layer {
        "主题" => (&clause[..head], 10),
        "事件" => (clause, 22),
        _ => (excerpt, 35),
    };
    let make_label = |suffix: &str| {
        let limit = 35usize.saturating_sub(suffix.chars().count());
        format!("{layer} · {}{suffix}", excerpt_at(part, preferred, limit))
    };
    let mut label = make_label("");
    let mut index = 2;
    while prior
        .iter()
        .any(|entry| [entry.0, entry.1, entry.2].contains(&label.as_str()))
    {
        let suffix = format!(" · {index}");
        label = make_label(&suffix);
        index += 1;
    }
    label
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn retrieves_chinese_phrases_and_partially_rephrased_queries() {
        let record = "周末去海边看灯塔，已经订好了火车票。";
        assert_eq!(relevance("灯塔", record), 0.95);
        assert!(relevance("海边灯塔怎么去", record) > 0.25);
        assert_eq!(relevance("冰箱的价格", record), 0.0);
        assert_eq!(relevance("请问这个冰箱怎么修", "请问这个水壶怎么洗"), 0.0);
    }

    #[test]
    fn compares_words_as_whole_tokens_and_preserves_number_boundaries() {
        assert_eq!(relevance("USB", "更换了 usbc 接口"), 0.0);
        assert_eq!(relevance("ＸＹ－７", "更换了 XY-7 接口"), 0.95);
        assert_eq!(relevance("XY-7", "更换了 XY-71 接口"), 0.0);
        assert_eq!(relevance("1.2", "规格是 1.20"), 0.0);
        assert_eq!(affinity("第三批门窗检查完成", "第四批门窗检查完成"), 0.0);
    }

    #[test]
    fn reuses_exact_detail_and_event_for_a_close_supplement() {
        let text = "海边灯塔检修计划已经确认";
        let labels = group(text, &[]);
        let prior = [(&*labels[0], &*labels[1], &*labels[2], text)];
        assert_eq!(group("海边灯塔检修计划已经确认。", &prior), labels);
        let supplement = group("海边灯塔检修计划已经确认，周日出发", &prior);
        assert_eq!(&supplement[..2], &labels[..2]);
        assert_ne!(supplement[2], labels[2]);
    }

    #[test]
    fn missing_identifier_cannot_bridge_two_numbered_groups() {
        let prior = [
            ("主题", "事件", "细节甲", "展厅灯具检修准备完成，灯具已到库"),
            ("主题", "事件", "细节乙", "第一批展厅灯具检修准备完成"),
        ];
        let labels = group("第二批展厅灯具检修准备完成，灯具已到库", &prior);
        assert_ne!(labels[0], "主题");
    }

    #[test]
    fn moderate_overlap_reuses_only_an_unambiguous_topic() {
        let text = "西厅门窗检修材料进场";
        let prior = [("主题甲", "事件甲", "细节甲", "西厅门窗检修计划确认")];
        let labels = group(text, &prior);
        assert_eq!(labels[0], "主题甲");
        assert_ne!(labels[1], "事件甲");

        let ambiguous = [
            prior[0],
            ("主题乙", "事件乙", "细节乙", "西厅门窗检修人员签到"),
        ];
        let labels = group(text, &ambiguous);
        assert_ne!(labels[0], "主题甲");
        assert_ne!(labels[0], "主题乙");
    }

    #[test]
    fn bounds_scores_and_keeps_label_collisions_distinct() {
        assert_eq!(affinity("", "！？"), 0.0);
        assert_eq!(relevance("？", "天气"), 0.0);
        assert_eq!(
            affinity("检查东厅灯具", "检查西厅灯具接线"),
            affinity("检查西厅灯具接线", "检查东厅灯具")
        );
        let text = format!("{}\t\n三", "进口灯具".repeat(20));
        let previous = format!("{}\t\n二", "进口灯具".repeat(20));
        let labels = group(&previous, &[]);
        let current = group(&text, &[(&labels[0], &labels[1], &labels[2], &previous)]);
        assert_ne!(labels[2], current[2]);
        for label in current.into_iter().chain(group("\t\n", &[])) {
            assert!(!label.is_empty());
            assert!(label.chars().count() <= 40);
            assert!(!label.contains(['\t', '\n']));
        }
    }
}
