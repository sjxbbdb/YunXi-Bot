use super::{Book, Node, Time, graph::cool, language::Features};
use std::borrow::Cow;
use std::collections::{BTreeMap, BTreeSet, HashMap, HashSet};

#[derive(Debug, PartialEq)]
pub struct Proof {
    pub id: String,
    pub at: Time,
    pub reason: String,
    /// Current source versions in the same order as the two ends of the edge.
    pub sources: [String; 2],
}
#[derive(Debug, PartialEq)]
pub struct Edge {
    pub proofs: Vec<Proof>,
    // Kept separate to enforce scope without ever citing a hint as a fact.
    pub(crate) hints: Vec<Proof>,
    pub from: String,
    pub to: String,
    pub source: bool,
    pub weight: f64,
    pub reason: String,
    /// Category links require concrete source evidence at both ends.
    pub evidence: Vec<(String, String)>,
}

type Pair = (String, String);
fn pair(a: &str, b: &str) -> Pair {
    if a < b {
        (a.into(), b.into())
    } else {
        (b.into(), a.into())
    }
}
#[derive(Clone)]
enum Evidence {
    Permanent(f64, String),
    Temporary(f64, String),
    Block,
}
type Events = BTreeMap<Pair, Vec<(Time, Evidence)>>;
fn thresholds(layer: u8) -> (f64, f64) {
    match layer {
        1 => (0.56, 0.34),
        2 => (0.66, 0.42),
        _ => (0.80, 0.55),
    }
}
/// Reconstruct transitions from evidence times, never from how often someone looks.
fn weight(layer: u8, mut events: Vec<(Time, Evidence)>, now: Time) -> Option<(f64, String)> {
    events.sort_by_key(|e| e.0);
    let (birth, drop) = thresholds(layer);
    let mut last = events.first()?.0;
    let (mut base, mut extra) = (0.0_f64, 0.0_f64);
    let (mut live, mut blocked) = (false, false);
    let mut reasons = BTreeSet::new();
    let mut transient = BTreeSet::new();
    for (at, event) in events {
        extra *= cool(last, at, 24. * 30.);
        last = at;
        if base + (1. - base) * extra < drop {
            live = false
        }
        match event {
            Evidence::Block => {
                blocked = true;
                live = false;
                base = 0.;
                extra = 0.;
                reasons.clear();
                transient.clear();
            }
            Evidence::Permanent(value, why) => {
                if blocked && value < 0.9 {
                    continue;
                }
                blocked = false;
                base = base.max(value);
                reasons.insert(why);
            }
            Evidence::Temporary(value, why) => {
                if blocked || !transient.insert(why) {
                    continue;
                }
                extra += value * (1. - extra);
            }
        }
        live |= base + (1. - base) * extra >= birth;
    }
    extra *= cool(last, now, 24. * 30.);
    let strength = base + (1. - base) * extra;
    if !live || strength < drop {
        return None;
    }
    if extra > 0.01 {
        reasons.extend(transient)
    }
    Some((
        strength,
        reasons.into_iter().collect::<Vec<_>>().join(" · "),
    ))
}
struct IndexedText<'a> {
    node: &'a Node,
    features: Cow<'a, Features>,
    at: Time,
    last_compared: usize,
}

#[cfg(test)]
thread_local! {static PAIRS: std::cell::Cell<usize> = const {std::cell::Cell::new(0)};}

fn auto_events(book: &Book, nodes: &BTreeMap<String, Node>, parents: &BTreeSet<Pair>) -> Events {
    let mut events = Events::new();
    let parent_map: BTreeMap<_, _> = parents
        .iter()
        .filter(|(a, _)| nodes[a].layer == 1)
        .map(|(a, b)| (a, b))
        .collect();
    // Index candidates by layer and character pair, so different layers cannot leak evidence.
    let mut index = HashMap::<(u8, char, char), Vec<usize>>::new();
    let mut anonymous = HashMap::<(u8, char, char), Vec<usize>>::new();
    let mut seen_identifiers = HashSet::new();
    let mut features = Vec::<IndexedText<'_>>::new();
    for node in nodes.values().filter(|n| n.layer != 3) {
        let n = &node.id;
        let first_in_node = features.len();
        let parent = parent_map.get(n);
        let mut texts = Vec::new();
        if node.layer == 1 {
            let mut distinct = HashSet::new();
            for s in &node.sources {
                if distinct.insert(s.text.trim()) {
                    texts.push((
                        s.text.as_str(),
                        s.at,
                        Cow::Borrowed(&book.facts[&s.id].features),
                    ));
                }
            }
        } else if let Some(last) = node.sources.last() {
            let summary = node.summary.as_str();
            texts.push((summary, last.at, Cow::Owned(Features::new(summary))));
        }
        for (text, at, current) in texts {
            let chars: Vec<_> = text
                .to_lowercase()
                .chars()
                .filter(|c| c.is_alphanumeric())
                .collect();
            let mut keys: Vec<_> = chars.windows(2).map(|x| (node.layer, x[0], x[1])).collect();
            // Retain the original first-shared-key order for evidence at the same time.
            keys.sort_unstable();
            keys.dedup();
            let current_index = features.len();
            // Features::similarity rejects unequal nonempty identifier sets.
            // A new set therefore only needs the original unnumbered postings.
            // Keep exact set identity even when many rows share a month/number.
            // On repeats preserve the old candidate order and all comparisons.
            let first = if current.identifiers.is_empty() {
                false
            } else {
                let mut codes: Vec<_> = current.identifiers.iter().cloned().collect();
                codes.sort_unstable();
                seen_identifiers.insert((node.layer, codes))
            };
            for key in keys {
                let group = index.entry(key).or_default();
                let neutral = anonymous.entry(key).or_default();
                let candidates = if first {
                    neutral.as_slice()
                } else {
                    group.as_slice()
                };
                for &i in candidates {
                    // Postings are appended in node order. Earlier texts of this
                    // node are at the end and cannot contribute an association.
                    if i >= first_in_node {
                        break;
                    }
                    let previous = &mut features[i];
                    if previous.last_compared == current_index {
                        continue;
                    }
                    previous.last_compared = current_index;
                    #[cfg(test)]
                    PAIRS.set(PAIRS.get() + 1);
                    let affinity = current.similarity(&previous.features);
                    if affinity < 0.48 {
                        continue;
                    }
                    let other = previous.node;
                    let same_parent = parent.is_some_and(|p| Some(p) == parent_map.get(&other.id));
                    let (a, b) = pair(n, &other.id);
                    let signal = if same_parent && node.layer == 1 && affinity >= 0.55 {
                        Evidence::Permanent(0.64 + 0.2 * affinity, "同一事件且细节重合".into())
                    } else {
                        let strength = match node.layer {
                            1 => 0.36 + 0.55 * affinity,
                            2 => 0.27 + 0.52 * affinity,
                            _ => 0.14 + 0.52 * affinity,
                        };
                        Evidence::Temporary(strength, "本层文本重合".into())
                    };
                    events
                        .entry((a, b))
                        .or_default()
                        .push((at.max(previous.at), signal));
                }
                group.push(current_index);
                if current.identifiers.is_empty() {
                    neutral.push(current_index);
                }
            }
            features.push(IndexedText {
                node,
                features: current,
                at,
                last_compared: usize::MAX,
            });
        }
    }
    events
}
pub(super) fn associations(
    book: &Book,
    nodes: &BTreeMap<String, Node>,
    parents: &BTreeSet<Pair>,
    now: Time,
) -> Vec<Edge> {
    let mut events = auto_events(book, nodes, parents);
    // Category words alone are never evidence of an association. Count independent,
    // jointly classified summaries at most once each, even when re-mentioned.
    let mut support = BTreeMap::<Pair, Vec<(String, String)>>::new();
    let mut seen = BTreeSet::new();
    for (id, f) in book.ordered() {
        let cats: Vec<_> = f.classes.iter().map(|c| super::category::id(c)).collect();
        for (i, left) in cats.iter().enumerate() {
            for right in &cats[i + 1..] {
                let key = pair(left, right);
                if !seen.insert((key.clone(), &f.ids[1])) {
                    continue;
                }
                support
                    .entry(key.clone())
                    .or_default()
                    .push((id.clone(), id.clone()));
                events.entry(key).or_default().push((
                    f.at,
                    Evidence::Temporary(0.42, format!("共同归类的概括 {}", f.ids[1])),
                ));
            }
        }
    }
    let mut confirmed = BTreeMap::<Pair, Vec<Proof>>::new();
    let mut hints = BTreeMap::<Pair, Vec<Proof>>::new();
    for s in &book.signals {
        if !nodes.contains_key(&s.a) || !nodes.contains_key(&s.b) {
            continue;
        }
        if s.kind != "deny"
            && (!book.supports_node(&s.witnesses[0], &s.a)
                || !book.supports_node(&s.witnesses[1], &s.b))
        {
            continue;
        }
        if s.kind == "deny" {
            confirmed.remove(&pair(&s.a, &s.b));
            hints.remove(&pair(&s.a, &s.b));
        } else {
            let ledger = if s.kind == "direct" {
                &mut confirmed
            } else {
                &mut hints
            };
            let mut sources = s.witnesses.clone();
            if s.a > s.b {
                sources.swap(0, 1);
            }
            ledger.entry(pair(&s.a, &s.b)).or_default().push(Proof {
                id: s.id.clone(),
                at: s.at,
                reason: s.proof.clone(),
                sources,
            });
        }
        if nodes[&s.a].layer == 3 {
            let key = pair(&s.a, &s.b);
            let pairs = support.entry(key).or_default();
            if s.kind == "deny" {
                pairs.clear();
            } else {
                let [a, b] = s.witnesses.clone();
                pairs.push(if s.a < s.b { (a, b) } else { (b, a) });
            }
        }
        let event = match s.kind.as_str() {
            "direct" => Evidence::Permanent(0.92, s.proof.clone()),
            "hint" => Evidence::Temporary(0.42, s.proof.clone()),
            _ => Evidence::Block,
        };
        events
            .entry(pair(&s.a, &s.b))
            .or_default()
            .push((s.at, event));
    }
    events
        .into_iter()
        .filter_map(|((from, to), es)| {
            let (weight, reason) = weight(nodes[&from].layer, es, now)?;
            let evidence = support
                .remove(&(from.clone(), to.clone()))
                .unwrap_or_default();
            let proofs = confirmed
                .remove(&(from.clone(), to.clone()))
                .unwrap_or_default();
            Some(Edge {
                hints: hints
                    .remove(&(from.clone(), to.clone()))
                    .unwrap_or_default(),
                proofs,
                evidence,
                from,
                to,
                weight,
                reason,
                source: false,
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::timestamp;

    #[test]
    fn incompatible_ids_do_not_force_pairwise_work_and_neutral_records_still_match() {
        let at = timestamp("2027-01-01T00:00:00Z").unwrap();
        let mut book = Book::default();
        let base = "海边灯塔与停靠在码头旁的旧船";
        for i in 0..120 {
            let key = format!("row_{i:04}");
            let note = match i {
                0 | 119 => base.to_string(),
                118 => format!("{base} R-003 1月"),
                _ => format!("{base} 1月 R-{i:03}"),
            };
            book.record(at, &key, &["add", "海岸", "巡检", &key, &note])
                .unwrap();
        }
        let graph = book.graph(at).unwrap();
        let nodes: BTreeMap<_, _> = graph
            .nodes
            .into_iter()
            .filter(|(_, n)| n.layer == 1)
            .collect();
        let ids: BTreeMap<_, _> = nodes
            .iter()
            .map(|(k, n)| (n.label.clone(), k.clone()))
            .collect();
        PAIRS.set(0);
        let events = auto_events(&book, &nodes, &BTreeSet::new());
        let linked = |a: &str, b: &str| events.contains_key(&pair(&ids[a], &ids[b]));
        assert!(linked("row_0000", "row_0003") && linked("row_0003", "row_0119"));
        assert!(linked("row_0003", "row_0118"));
        assert!(!linked("row_0003", "row_0004"));
        assert!(PAIRS.get() < 500, "{} comparisons", PAIRS.get());
    }

    #[test]
    fn automatic_evidence_keeps_legacy_bigram_gate_order_and_weights() {
        let at = timestamp("2027-01-01T00:00:00Z").unwrap();
        let later = at + chrono::Duration::minutes(1);
        let mut book = Book::default();
        for (id, detail, text, time) in [
            ("a", "甲", "海边灯塔 foo", at),
            ("b", "甲", "海边灯塔 foo 巡查", at),
            ("c", "乙", "海边灯塔；ＦＯＯ", at),
            ("d", "丙", "ＦＯＯ", at),
            ("e", "丁", "foo", at),
            ("f", "戊", "海边灯塔 A-1", at),
            ("g", "己", "海边灯塔 A-2", at),
            ("h", "甲", "海边灯塔 foo ", later),
        ] {
            book.record(time, id, &["add", "岸边", "巡检", detail, text])
                .unwrap();
        }
        let graph = book.graph(later).unwrap();
        let details: BTreeMap<_, _> = graph
            .nodes
            .values()
            .filter(|node| node.layer == 1)
            .map(|node| (node.label.as_str(), node.id.as_str()))
            .collect();
        let parent = graph.nodes.values().find(|node| node.layer == 2).unwrap();
        let parents = details
            .values()
            .map(|id| (id.to_string(), parent.id.clone()))
            .collect();
        let events = auto_events(&book, &graph.nodes, &parents);
        let exact_and_partial = &events[&pair(details["甲"], details["乙"])];
        let partial =
            Features::new("海边灯塔；ＦＯＯ").similarity(&Features::new("海边灯塔 foo 巡查"));
        assert_eq!(exact_and_partial.len(), 2);
        for ((time, evidence), expected) in exact_and_partial
            .iter()
            .zip([0.64 + 0.2 * 1.0, 0.64 + 0.2 * partial])
        {
            assert_eq!(*time, at);
            let Evidence::Permanent(strength, reason) = evidence else {
                panic!("details within a single event must retain permanent evidence");
            };
            assert_eq!(strength.to_bits(), expected.to_bits());
            assert_eq!(reason, "同一事件且细节重合");
        }
        assert!(!events.contains_key(&pair(details["丙"], details["丁"])));
        assert!(!events.contains_key(&pair(details["戊"], details["己"])));
    }

    #[test]
    fn the_same_hint_does_not_count_twice_and_hysteresis_survives_cooling() {
        let t = timestamp("2027-01-01T00:00:00Z").unwrap();
        let a = (t, Evidence::Temporary(0.42, "A".into()));
        let b = (t, Evidence::Temporary(0.42, "B".into()));
        assert!(weight(1, vec![a.clone(), a.clone()], t).is_none());
        let data = vec![a, b];
        assert!(weight(1, data.clone(), t).is_some());
        assert!(weight(3, data.clone(), t).is_none());
        assert!(weight(1, data.clone(), t + chrono::Duration::days(20)).is_some());
        assert!(weight(1, data, t + chrono::Duration::days(30)).is_none());
    }
    #[test]
    fn withdrawn_evidence_needs_new_direct_confirmation() {
        let t = timestamp("2027-01-01T00:00:00Z").unwrap();
        let mut data = vec![
            (t, Evidence::Permanent(0.92, "old".into())),
            (t, Evidence::Block),
            (t, Evidence::Temporary(0.95, "noise".into())),
        ];
        assert!(weight(2, data.clone(), t).is_none());
        data.push((t, Evidence::Permanent(0.92, "new".into())));
        assert_eq!(weight(2, data, t).unwrap().1, "new");
    }
}
