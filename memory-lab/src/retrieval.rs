//! Query-local hybrid retrieval over the *visible* projection. Never update long-term weights here.
use crate::{
    language::{Features, is_han, normalize},
    native,
};
use std::{
    collections::{BTreeSet, HashMap, HashSet, VecDeque},
    sync::Arc,
};

#[derive(Clone, Copy)]
pub(crate) struct Prior {
    pub nominated: bool,
    pub weight: f64,
    pub shared: bool,
}
pub(crate) struct Passage<'a> {
    pub prior: Option<Prior>,
    pub text: &'a str,
    pub title: &'a str,
    pub detail: &'a str,
    pub excerpt: &'a str,
    pub classes: Vec<&'a str>,
}
#[derive(Clone, Copy)]
pub(crate) struct Match {
    pub score: f64,
    pub why: &'static str,
}
fn cosine(left: &[f32], right: &[f32]) -> f64 {
    if left.len() != right.len() {
        return 0.;
    }
    left.iter()
        .zip(right)
        .map(|(&a, &b)| f64::from(a) * f64::from(b))
        .sum::<f64>()
        .clamp(-1., 1.)
}

// Keep negation, numerals and proper names. Split at fillers, never join their former neighbors.
pub(crate) fn content(text: &str) -> String {
    let mut cleaned = normalize(text);
    for filler in [
        "还记得",
        "我想再问问",
        "帮我想想",
        "想起来",
        "第一次",
        "那件事",
        "这件事",
        "怎么回事",
        "哪一个",
        "哪两个",
        "哪两样",
        "哪些",
        "还有",
        "一开始",
        "刚开始",
        "原先",
        "原本",
        "以前",
        "之后",
        "后来",
        "那回",
        "这回",
        "那时候",
        "当时的",
        "当时说",
        "当时",
        "那天",
        "说起",
        "想想",
        "回忆一下",
        "能不能",
        "帮我",
        "是不是",
        "有没有",
        "想知道",
        "实际上",
        "大概",
        "之前",
        "上回",
        "上次",
        "这次",
        "那次",
        "那个",
        "这个",
        "这些",
        "那些",
        "已经",
        "什么",
        "怎么",
        "为什么",
        "哪儿",
        "哪个",
        "哪里",
        "时候",
        "多少",
        "记得",
        "请问",
        "到底",
        "东西",
        "最早",
        "最后",
        "现在",
        "一下",
        "关于",
        "事情",
        "地方",
        "用来",
        "当初",
        "最初",
        "原来",
    ] {
        cleaned = cleaned.replace(filler, " ");
    }
    cleaned
}
fn informative(w: &str) -> bool {
    w.chars().count() >= 2
        && w.chars().any(char::is_alphanumeric)
        && ![
            "有关",
            "特意",
            "专门",
            "需要",
            "准备",
            "知道",
            "应该",
            "时候",
            "一起",
            "一直",
            "两个",
            "那个",
            "问题",
            "还有",
            "说过",
            "可能",
            "之后",
            "刚才",
            "这样",
            "这里",
            "最后",
            "回来",
            "当时",
            "第一次",
            "记着",
            "那次",
            "那回",
            "当初",
            "一下",
            "当年",
            "最初",
            "后来",
            "东西",
            "哪种",
            "那件",
            "几个",
            "那种",
            "不是",
            "一个",
            "确定",
            "事情",
            "想想",
            "找到",
            "打算",
            "有人",
            "刚刚",
            "什么",
            "哪样",
            "实际",
            "已经",
            "为了",
            "到底",
            "下次",
            "可以",
            "我们",
            "我的",
            "那天",
            "这件",
        ]
        .contains(&w)
}

pub(crate) fn terms(text: &str) -> BTreeSet<String> {
    let mut found = BTreeSet::new();
    for run in text.split(|c: char| !is_han(c)) {
        let cs: Vec<_> = run.chars().collect();
        for n in [2, 3] {
            for slice in cs.windows(n) {
                if slice
                    .iter()
                    .any(|c| "的了呢吗着在谁我你它是呀么请啊吧去有与或哪啥要就想".contains(*c))
                {
                    continue;
                }
                let gram: String = slice.iter().collect();
                if informative(&gram) {
                    found.insert(gram);
                }
            }
        }
    }
    for word in text.split(|c: char| !c.is_ascii_alphanumeric()) {
        if word.len() >= 2 {
            found.insert(word.to_string());
        }
    }
    found
}

fn one_edit(a: &[char], b: &[char]) -> bool {
    if a.len().abs_diff(b.len()) > 1 || a == b {
        return false;
    }
    let (a, b) = if a.len() > b.len() { (b, a) } else { (a, b) };
    let i = a.iter().zip(b).take_while(|(a, b)| a == b).count();
    if a.len() < b.len() {
        return a[i..] == b[i + 1..];
    }
    a[i + 1..] == b[i + 1..]
        || (i + 1 < a.len() && a[i] == b[i + 1] && a[i + 1] == b[i] && a[i + 2..] == b[i + 2..])
}

// Match inside a word or fixed-length window. A lone short word must not silently
// change one of two characters, especially a name or an ordinal.
fn near(query: &str, text: &str, anchored: bool) -> bool {
    let q: Vec<_> = query.chars().collect();
    if !(3..=12).contains(&q.len()) || !q.iter().all(|&c| is_han(c)) {
        return false;
    }
    let body: Vec<_> = text.chars().collect();
    for len in q.len() - 1..=q.len() + 1 {
        for candidate in body.windows(len) {
            if !candidate.iter().all(|&c| is_han(c)) || !one_edit(&q, candidate) {
                continue;
            }
            if anchored || (q.len() >= 4 && candidate.len() >= 4 && q.first() == candidate.first())
            {
                return true;
            }
        }
    }
    false
}

// Analyze tokens for the visible passages first. Sentence inference is several
// orders of magnitude more expensive, so only spend it on the shortlist.
const RERANK: usize = 8;
type Embedding = Arc<[f32]>;
type Words = Vec<(String, String)>;
#[derive(Default)]
pub struct SearchCache {
    tokens: HashMap<String, Arc<Words>>,
    vectors: HashMap<String, Embedding>,
    sentences: HashMap<String, Embedding>,
    sentence_order: VecDeque<String>,
}

fn chinese_words(a: native::Analysis) -> Words {
    a.words
        .into_iter()
        .zip(a.pinyin)
        .filter(|(w, _)| informative(w) && w.chars().all(is_han))
        .take(64)
        .collect()
}

impl SearchCache {
    fn words(&mut self, text: &str) -> Arc<Words> {
        if let Some(v) = self.tokens.get(text) {
            return v.clone();
        }
        let words = Arc::new(chinese_words(native::tokenize(text)));
        if self.tokens.len() < 8192 && text.len() <= 4096 {
            self.tokens.insert(text.into(), words.clone());
        }
        words
    }
    fn word(&mut self, s: &str) -> Embedding {
        if let Some(v) = self.vectors.get(s) {
            return v.clone();
        }
        let v: Embedding = native::word_vector(s).into();
        if self.vectors.len() < 16384 && s.len() <= 128 {
            self.vectors.insert(s.into(), v.clone());
        }
        v
    }
    fn sentence(&mut self, s: &str) -> Embedding {
        if let Some(v) = self.sentences.get(s) {
            return v.clone();
        }
        let v: Embedding = native::sentence_vector(s).into();
        if !v.is_empty() && s.len() <= 4096 {
            if self.sentences.len() >= 2048
                && let Some(oldest) = self.sentence_order.pop_front()
            {
                self.sentences.remove(&oldest);
            }
            self.sentence_order.push_back(s.into());
            self.sentences.insert(s.into(), v.clone());
        }
        v
    }
}

// Han characters are weak evidence by themselves. Several rare characters
// surviving a paraphrase can collectively be stronger than a common bigram.
pub(crate) fn salient(c: char) -> bool {
    is_han(c) && !"一二三四五六七八九十个的是了着过呀嘛呢有没要会能给我他她谁这那哪东西当时什么这里么怎么还有都不再没也就在把去来上下来到从对很用为说向让被好和与或做先后及想吗吧咱你它最问帮请以又大多些地里得样起两种才只而比才啊叫回换改成了给拿放找".contains(c)
}
struct Candidate {
    body: String,
    title: String,
    compatible: bool,
    exact: bool,
    by_title: bool,
}
struct QueryWord {
    word: String,
    py: String,
    vector: Embedding,
}
#[derive(Default)]
struct Signal {
    lexical: f64,
    soft: f64,
    semantic: f64,
    approx: bool,
    class: bool,
    anchor: bool,
    rare: bool,
}
impl Signal {
    fn weight(&self) -> f64 {
        self.lexical + self.soft + self.semantic + if self.approx { 1.1 } else { 0. }
    }
}
fn weight(n: usize, df: usize) -> f64 {
    ((n as f64 + 1.) / (df as f64 + 0.5)).ln().clamp(0., 6.)
}

// Match each query word against its strongest counterpart, once per distinct
// vocabulary word. Common semantic neighbors must not outvote several clues.
fn related_words<'a>(
    words: &[QueryWord],
    all: &'a [Arc<Words>],
    cache: &mut SearchCache,
) -> HashMap<&'a str, Vec<f64>> {
    let mut best = HashMap::new();
    for doc in all {
        for (word, _) in doc.iter() {
            best.entry(word.as_str()).or_insert_with(|| {
                let vector = cache.word(word);
                words.iter().map(|q| cosine(&q.vector, &vector)).collect()
            });
        }
    }
    best
}
// Spoken ordinals can describe a first experience. Keep strict identifiers
// for batches, versions, product codes and any other numbers in the same query.
// Do not change persistent grouping features when interpreting a question.
const FIRST: [&str; 6] = ["第一次", "第一回", "头一次", "头一回", "头回", "首次"];
pub(super) fn identifiers(q: &str) -> HashSet<String> {
    Features::new(&q.replace("第一次", "首次").replace("第一回", "首次")).identifiers
}
pub(crate) fn rank(
    raw: &str,
    docs: &[Passage<'_>],
    cache: &mut SearchCache,
    rerank: bool,
) -> (Vec<Option<Match>>, bool) {
    if docs.is_empty() {
        return (vec![], false);
    }
    let q = normalize(raw.trim());
    let q = q.trim_end_matches(['？', '?', '。', '!', '！']).trim_end();
    let q = q
        .strip_suffix(['呢', '吗', '呀', '吧'])
        .filter(|s| s.chars().count() >= 2)
        .unwrap_or(q);
    let cleaned = content(q);
    let ids = identifiers(q);
    let asks_first = q.contains("第一次") || q.contains("第一回");
    let short = q.chars().count() <= 4;
    let candidates: Vec<_> = docs
        .iter()
        .map(|d| {
            let body = normalize(d.text);
            let title = normalize(&format!("{} {}", d.title, d.detail));
            let compatible = ids.is_empty()
                || ids.is_subset(
                    &Features::new(&format!("{body} {} {}", d.title, d.detail)).identifiers,
                );
            let compatible = compatible
                && (!asks_first || FIRST.iter().any(|p| body.contains(p) || title.contains(p)));
            let literal = !q.is_empty() && body.contains(q);
            let by_title = !literal && !q.is_empty() && title.contains(q);
            Candidate {
                body,
                title,
                compatible,
                exact: literal || by_title,
                by_title,
            }
        })
        .collect();
    let exact_short = short && candidates.iter().any(|c| c.compatible && c.exact);
    let semantic = !exact_short && ids.is_empty() && q.chars().filter(|&x| is_han(x)).count() >= 2;
    let mut query = if semantic && rerank {
        native::analyze(&cleaned)
    } else if semantic {
        native::tokenize(&cleaned)
    } else {
        native::Analysis::default()
    };
    let mut degraded =
        semantic && ((rerank && query.vector.is_empty()) || !native::word_model_available());
    let query_vector = std::mem::take(&mut query.vector);
    let mut seen = HashSet::new();
    let words: Vec<_> = chinese_words(query)
        .into_iter()
        .filter(|(w, _)| (!short || w == q) && seen.insert(w.clone()))
        .take(16)
        .map(|(word, py)| QueryWord {
            vector: cache.word(&word),
            word,
            py,
        })
        .collect();
    let texts: Vec<_> = if words.is_empty() {
        vec![]
    } else {
        candidates.iter().map(|d| cache.words(&d.body)).collect()
    };
    let neighbors = related_words(&words, &texts, cache);
    let mut signals: Vec<_> = docs.iter().map(|_| Signal::default()).collect();
    let count = docs.len();
    // Count document frequency only inside the already authorized projection.
    let mut phrases = if short {
        BTreeSet::new()
    } else {
        terms(&cleaned)
    };
    for w in &words {
        phrases.insert(w.word.clone());
    }
    let avg =
        (candidates.iter().map(|d| d.body.len()).sum::<usize>() as f64 / count as f64).max(1.);
    for word in &phrases {
        let df = candidates
            .iter()
            .filter(|d| d.body.contains(word) || d.title.contains(word))
            .count();
        if df == 0 {
            continue;
        }
        let idf = weight(count, df).max(1.);
        for (d, s) in candidates.iter().zip(&mut signals) {
            let n = d.body.matches(word).count();
            if n == 0 && !d.title.contains(word) {
                continue;
            }
            let freq = n.max(1) as f64;
            let bm = 2.2 * freq / (freq + 1.2 * (0.25 + 0.75 * d.body.len() as f64 / avg));
            s.lexical += idf * bm * if n > 0 { 1. } else { 0.4 };
            s.anchor = true;
        }
    }
    if !short && ids.is_empty() {
        let chars: BTreeSet<_> = cleaned.chars().filter(|&c| salient(c)).collect();
        for ch in chars.into_iter().take(64) {
            let df = candidates.iter().filter(|d| d.body.contains(ch)).count();
            if df == 0 {
                continue;
            }
            let idf = weight(count, df);
            for (d, s) in candidates.iter().zip(&mut signals) {
                if d.body.contains(ch) {
                    s.soft += idf * 0.72;
                    s.rare |= idf >= 3.2;
                }
            }
        }
    }
    for (i, ((d, s), doc)) in candidates.iter().zip(&mut signals).zip(docs).enumerate() {
        if !d.compatible {
            continue;
        }
        s.class = doc.classes.iter().any(|name| q.contains(name));
        s.anchor |= s.class || d.exact || !ids.is_empty();
        if s.class {
            s.lexical += 2.
        }
        if !ids.is_empty() {
            s.lexical += 8.
        }
        if d.exact {
            s.lexical += 15.
        }
        if s.anchor && !doc.excerpt.is_empty() && !short {
            s.lexical += 0.25
                * phrases
                    .iter()
                    .filter(|k| doc.excerpt.contains(k.as_str()))
                    .take(4)
                    .count() as f64;
        }
        // Overlapping bigrams, trigrams and tokenizer terms often express the
        // same clue. Saturate that contribution before comparing other clues.
        if s.lexical > 4. && !s.class && !d.exact && ids.is_empty() {
            s.lexical = 2. * s.lexical.sqrt();
        }
        if !semantic {
            continue;
        }
        let mut concepts = Vec::new();
        for (j, w) in words.iter().enumerate() {
            if d.body.contains(&w.word) {
                continue;
            }
            let mut best = 0_f64;
            for (other, py) in texts[i].iter() {
                if !w.py.is_empty() && *py == w.py && (s.anchor || w.word.chars().count() >= 3) {
                    s.approx = true;
                }
                best = best.max(neighbors[other.as_str()][j]);
            }
            if best > 0.36 {
                concepts.push(best);
            }
            if near(&w.word, &d.body, s.anchor) {
                s.approx = true;
            }
        }
        if !d.exact && near(q, &d.body, false) {
            s.approx = true
        }
        concepts.sort_by(|a, b| b.total_cmp(a));
        let best = concepts.first().copied().unwrap_or_default();
        if best >= 0.56 || !short && (best >= 0.44 || concepts.len() >= 2) {
            s.semantic = concepts
                .iter()
                .take(5)
                .map(|v| (v - 0.35) * 10.)
                .sum::<f64>();
        }
    }
    let mut selected = Vec::new();
    for (i, (c, s)) in candidates.iter().zip(&signals).enumerate() {
        if !c.compatible
            || (!s.anchor && !s.approx && s.semantic == 0. && !(s.rare && s.soft >= 3.5))
        {
            continue;
        }
        selected.push((i, s.weight()));
    }
    selected.sort_by(|a, b| b.1.total_cmp(&a.1));
    // Preserve direct access when a summary dropped a detail or the inferred
    // category is wrong. Only a bounded global shortlist bypasses the tree.
    let mut rescued = 0;
    selected.retain_mut(|(i, weight)| {
        let Some(prior) = docs[*i].prior else {
            return true;
        };
        if candidates[*i].exact {
            return true;
        }
        if prior.nominated {
            *weight += prior.weight;
            return true;
        }
        rescued += 1;
        rescued <= 12
    });
    selected.sort_by(|a, b| b.1.total_cmp(&a.1));
    if !query_vector.is_empty() {
        for (i, value) in selected.iter_mut().take(RERANK) {
            let c = &candidates[*i];
            if c.exact {
                continue;
            }
            let v = cache.sentence(&c.body);
            degraded |= v.is_empty();
            if !v.is_empty() {
                *value += (cosine(&query_vector, &v) - 0.5) * 9.;
            }
        }
    }
    let mut matches = vec![None; count];
    for (i, value) in selected {
        let c = &candidates[i];
        let s = &signals[i];
        // One weak match is increasingly likely by chance in a large collection.
        // Preserve exact words, explicit identifiers and short synonym lookups.
        if rerank && !short && !s.class && !c.exact && ids.is_empty() && value < weight(count, 1) {
            continue;
        }
        let score = if c.exact {
            1.
        } else {
            0.36 + 0.62 * (1. - (-value.max(0.) / 10.).exp())
        };
        let why = if c.by_title {
            "标题"
        } else if c.exact {
            "记忆正文"
        } else if docs[i].prior.is_some_and(|p| p.shared) {
            "跨类别概括，需核对"
        } else if s.approx {
            "近似词，需核对"
        } else if !s.anchor {
            "语义候选，需核对"
        } else if s.class {
            "类别"
        } else {
            "关键词"
        };
        matches[i] = Some(Match { score, why });
    }
    (matches, degraded)
}
#[cfg(test)]
mod tests {
    use super::*;
    #[cfg(target_os = "macos")]
    #[test]
    fn sentence_inference_remains_bounded_when_corpus_exceeds_the_old_limit() {
        let lines: Vec<_> = (0..2100)
            .map(|n| format!("图书馆的入场券放在信封里，印着标志{n}。"))
            .collect();
        let docs: Vec<_> = lines
            .iter()
            .map(|text| Passage {
                text,
                title: "",
                detail: "",
                excerpt: "",
                prior: None,
                classes: vec![],
            })
            .collect();
        let mut cache = SearchCache::default();
        let ask = "还记得我把图书馆入场券放哪儿吗？";
        let (v, degraded) = rank(ask, &docs, &mut cache, true);
        let hits = |rows: Vec<Option<Match>>| {
            rows.into_iter()
                .map(|m| m.map(|v| v.score))
                .collect::<Vec<_>>()
        };
        assert!(v.iter().any(Option::is_some));
        assert!(cache.sentences.len() <= RERANK);
        if !degraded {
            assert!(!cache.sentences.is_empty());
        }
        let (again, _) = rank(ask, &docs, &mut cache, true);
        assert_eq!(hits(v), hits(again));
        assert!(cache.sentences.len() <= RERANK);
    }
    #[test]
    fn edits_include_transposed_and_missing_characters() {
        let m = |a: &str, b: &str| {
            one_edit(
                &a.chars().collect::<Vec<_>>(),
                &b.chars().collect::<Vec<_>>(),
            )
        };
        assert!(m("喷墨打印机", "喷墨印打机"));
        assert!(m("喷墨打印机", "喷墨印机"));
        assert!(m("彩色打印机", "彩色打印器"));
        assert!(!m("打印", "打印"));
        assert!(!m("验收", "会议"));
    }
}
