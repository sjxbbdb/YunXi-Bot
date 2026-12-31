use super::{Book, Edge, Fact, Time, category, relations};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Debug, PartialEq)]
pub struct Source {
    pub id: String,
    pub at: Time,
    pub text: String,
    pub categories: Vec<String>,
}
impl Source {
    pub(super) fn new(id: &str, f: &Fact) -> Self {
        Self {
            id: id.into(),
            at: f.at,
            text: f.text.clone(),
            categories: f.classes.iter().map(|s| category::id(s)).collect(),
        }
    }
}
#[derive(Debug, PartialEq)]
pub struct Node {
    pub id: String,
    pub layer: u8,
    pub label: String,
    pub summary: String,
    pub generated: bool,
    pub mentions: usize,
    pub radius: f64,
    pub importance: f64,
    pub activity: f64,
    pub detail: f64,
    pub distinct: usize,
    pub sources: Vec<Source>,
}
#[derive(Debug, PartialEq)]
pub struct Graph {
    pub(crate) numbers: BTreeMap<usize, String>,
    pub(crate) known_categories: BTreeSet<String>,
    pub at: Time,
    pub nodes: BTreeMap<String, Node>,
    pub edges: Vec<Edge>,
}

pub(super) fn cool(from: Time, to: Time, half_hours: f64) -> f64 {
    let hours = (to - from).num_milliseconds().max(0) as f64 / 3_600_000.;
    2.0f64.powf(-hours / half_hours)
}
pub(super) fn activity(times: &mut [Time], now: Time) -> f64 {
    times.sort();
    let Some(&last) = times.last() else { return 0. };
    let mut previous: Option<Time> = None;
    let mut slow = 0.;
    for &time in times.iter() {
        if let Some(t) = previous {
            if time.date_naive() == t.date_naive() || time - t < chrono::Duration::minutes(30) {
                continue;
            }
            slow *= cool(t, time, 168.);
        }
        slow += 0.5 * (1. - slow);
        previous = Some(time);
    }
    0.7 * cool(last, now, 0.5) + 0.3 * slow * cool(previous.unwrap_or(last), now, 168.)
}
pub(super) fn importance(text: &str) -> f64 {
    let has = |terms: &[&str]| terms.iter().any(|t| text.contains(t));
    let consequence = if has(&["禁止", "务必", "必须", "截止", "承诺", "不能忘", "一定要"])
    {
        1.
    } else if has(&["决定", "失败", "有误", "更正", "出错", "取消"]) {
        0.6
    } else {
        0.1
    };
    let personal = if has(&["第一次", "首次", "纪念", "特别重要", "里程碑", "最在意"])
    {
        1.
    } else {
        0.1
    };
    let lasting = if has(&[
        "每次", "一直", "以后", "长期", "习惯", "每一", "从今", "始终",
    ]) {
        1.
    } else {
        0.2
    };
    let floor: f64 = if has(&["特别重要", "里程碑", "必须记住"]) {
        0.85
    } else {
        0.
    };
    floor.max(0.4 * consequence + 0.35 * personal + 0.25 * lasting)
}
fn feedback(positive: f64, total: f64) -> f64 {
    0.15 * positive / (2. + total)
}
impl Node {
    /// Return a compact default view. Full, timestamped evidence remains available in sources.
    pub fn preview(&self) -> Vec<&Source> {
        let limit = 1 + (self.detail * 3.).round() as usize;
        let mut seen = BTreeSet::new();
        self.sources
            .iter()
            .rev()
            .filter(|s| seen.insert(s.text.trim()))
            .take(limit)
            .collect()
    }
}
#[derive(Default)]
struct Bundle {
    layer: u8,
    label: String,
    sources: Vec<Source>,
    times: Vec<Time>,
    importance: f64,
    net: f64,
    total: f64,
}
fn shorten(text: &str) -> String {
    let mut chars = text.chars();
    let mut s: String = chars.by_ref().take(44).collect();
    if chars.next().is_some() {
        s.push('…');
    }
    s
}
/// Keep the first distinct point and any explicit outcome. Never truncate the source itself.
pub(crate) fn summarize<'a>(sources: impl DoubleEndedIterator<Item = &'a Source>) -> String {
    let mut seen = BTreeSet::new();
    let mut parts = Vec::new();
    for source in sources.rev() {
        let mut fresh = source
            .text
            .split(['。', '！', '？', '；', '!', '?', ';', '，'])
            .map(str::trim)
            .filter(|s| !s.is_empty() && seen.insert(*s));
        let Some(first) = fresh.next() else { continue };
        let last = fresh
            .filter(|clause| {
                [
                    "实际", "最后", "结果", "因此", "决定", "最终", "确认", "改为", "所以", "原因",
                    "成功", "失败",
                ]
                .iter()
                .any(|marker| clause.contains(marker))
            })
            .last();
        let part = if let Some(outcome) = last {
            format!("{first}，{outcome}")
        } else {
            first.to_owned()
        };
        if part.chars().count() > 44 {
            if let Some(outcome) = last {
                parts.push(shorten(outcome));
            } else {
                parts.push(shorten(first));
            }
        } else {
            parts.push(part);
        }
        if parts.len() == 4 {
            break;
        }
    }
    parts.reverse();
    parts.join(" · ")
}

pub(super) fn project(book: &Book, now: Time) -> Graph {
    let mut bundles = BTreeMap::<String, Bundle>::new();
    let mut parents = BTreeSet::new();
    for (id, f) in book.ordered() {
        let [scope, summary, detail] = &f.ids;
        let source = Source::new(id, f);
        let importance = importance(&source.text);
        let title = if book.generated.contains(scope) || f.labels[0] == category::SCOPE {
            f.labels[1]
                .strip_prefix("事件 · ")
                .unwrap_or(&f.labels[1])
                .to_owned()
        } else {
            format!("{} · {}", f.labels[0], f.labels[1])
        };
        let mut attach = |node: &str, layer: u8, label: &str| {
            let b = bundles.entry(node.to_owned()).or_default();
            b.layer = layer;
            if b.label.is_empty() {
                b.label = label.into()
            }
            b.sources.push(source.clone());
            b.times.push(f.at);
            b.importance = b.importance.max(importance);
        };
        attach(detail, 1, &f.labels[2]);
        attach(summary, 2, &title);
        parents.insert((detail.clone(), summary.clone()));
        for (name, key) in f.classes.iter().zip(&source.categories) {
            attach(key, 3, name);
            parents.insert((summary.clone(), key.clone()));
        }
    }
    for (at, node, witness) in &book.mentions {
        if book.supports_node(witness, node)
            && let Some(b) = bundles.get_mut(node)
        {
            b.times.push(*at);
        }
    }
    for (target, sign) in &book.votes {
        if book.active(target) {
            for id in book.facts[target].node_ids() {
                if let Some(b) = bundles.get_mut(&id) {
                    b.net += *sign;
                    b.total += 1.;
                }
            }
        }
    }
    let mut nodes = BTreeMap::new();
    for (id, mut b) in bundles {
        let distinct = b
            .sources
            .iter()
            .map(|s| s.text.trim())
            .collect::<BTreeSet<_>>()
            .len();
        let importance = (b.importance + feedback(b.net, b.total)).clamp(0., 1.);
        let activity = activity(&mut b.times, now);
        let mentions = b.times.len();
        // Saturating visual scale keeps frequent topics from obscuring rare cues.
        let radius = 14. + 20. * (mentions - 1) as f64 / (mentions as f64 + 3.);
        let richness = 1. - 1. / distinct as f64;
        let detail = richness * (0.5 + 0.3 * activity + 0.2 * importance);
        nodes.insert(
            id.clone(),
            Node {
                generated: book.generated.contains(&id),
                id,
                layer: b.layer,
                label: b.label,
                summary: if b.layer == 2 {
                    summarize(b.sources.iter())
                } else {
                    String::new()
                },
                mentions,
                radius,
                importance,
                activity,
                detail,
                distinct,
                sources: b.sources,
            },
        );
    }
    let mut edges = relations::associations(book, &nodes, &parents, now);
    for (from, to) in parents {
        let reason = if nodes[&from].layer == 1 {
            "提炼为概括"
        } else {
            "归入记忆类别"
        };
        edges.push(Edge {
            from,
            to,
            weight: 1.,
            reason: reason.into(),
            source: true,
            evidence: Vec::new(),
            proofs: Vec::new(),
            hints: Vec::new(),
        });
    }
    Graph {
        known_categories: book.known_categories.clone(),
        numbers: book
            .entries(false)
            .into_iter()
            .map(|r| (r.number, r.version.to_owned()))
            .collect(),
        at: now,
        nodes,
        edges,
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use crate::timestamp;
    #[test]
    fn a_hot_burst_cools_but_spacing_lasts() {
        let now = timestamp("2027-01-10T12:00:00+08:00").unwrap();
        let mut burst = [now; 10];
        let mut daily = (0..10)
            .map(|d| now - chrono::Duration::days(d))
            .collect::<Vec<_>>();
        assert!((activity(&mut burst, now) - 0.85).abs() < 1e-10);
        assert!(activity(&mut daily, now) > 0.95);
        assert!((activity(&mut burst, now + chrono::Duration::days(7)) - 0.075).abs() < 1e-10);
    }
    #[test]
    fn repeated_text_grows_radius_without_inventing_detail() {
        let now = timestamp("2027-01-01T00:00:00Z").unwrap();
        let mut b = Book::default();
        b.record(now, "a", &["add", "一", "二", "三", "原话"])
            .unwrap();
        let first = b.graph(now).unwrap();
        b.record(now, "b", &["add", "一", "二", "三", "原话"])
            .unwrap();
        let after = b.graph(now).unwrap();
        for (id, n) in after.nodes {
            assert_eq!(n.mentions, 2);
            assert_eq!(n.distinct, 1);
            assert!(n.radius > first.nodes[&id].radius);
            assert_eq!(n.detail, 0.);
            assert_eq!(n.importance, first.nodes[&id].importance);
        }
    }
}
