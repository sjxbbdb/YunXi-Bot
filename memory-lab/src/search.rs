use super::{
    Graph, Node, Result, Source, Time, category,
    language::{Features, relevance},
    retrieval::{self, Passage, SearchCache},
    time_query,
};
#[path = "routing.rs"]
mod routing;
#[path = "vertical.rs"]
mod vertical;
use chrono::NaiveDate;
pub use routing::{ClassPass, Route};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug, PartialEq, Eq, PartialOrd, Ord, Clone, Copy)]
pub enum Phase {
    Original,
    Context,
    Related,
}
#[derive(Debug, PartialEq)]
pub struct Hit<'a> {
    pub id: &'a str,
    pub score: f64,
    pub reason: String,
    pub sources: Vec<&'a Source>,
    pub phase: Phase,
    pub path: Vec<&'a str>,
}

#[derive(Default, Debug)]
pub struct Recall<'a> {
    pub hits: Vec<Hit<'a>>,
    pub degraded: bool,
    pub history: bool,
    pub constrained: bool,
    pub route: Option<Route<'a>>,
}

#[derive(Default, Clone, Copy)]
struct Scope {
    day: Option<NaiveDate>,
    window: Option<(Time, Time)>,
}
impl Scope {
    fn includes(&self, t: Time) -> bool {
        self.day.is_none_or(|d| d == t.date_naive())
            && self.window.is_none_or(|(from, to)| from <= t && t < to)
    }
}
/// A query sees a forest rooted at the selected categories. Several paths can
/// end at the same leaf. Source membership, not just a shared parent, decides visibility.
struct Branch<'a> {
    summary: &'a Node,
    detail: &'a Node,
    classes: BTreeSet<&'a str>,
    sources: Vec<&'a Source>,
}
struct Tree<'a> {
    graph: &'a Graph,
    leaves: BTreeMap<&'a str, Branch<'a>>,
    below: BTreeMap<&'a str, BTreeSet<&'a str>>,
    scope: Scope,
    visible: BTreeSet<&'a str>,
    masked_labels: BTreeSet<&'a str>,
}
fn split_query<'a>(graph: &Graph, query: &'a str) -> (Vec<String>, &'a str) {
    let q = query.trim();
    let (head, tail) = q.split_once(char::is_whitespace).unwrap_or((q, ""));
    if let Ok(cats) = category::parse(head) {
        let ids: Vec<_> = cats.iter().map(|c| category::id(c)).collect();
        if ids.len() == 1
            && !graph.known_categories.contains(&cats[0])
            && tail.trim().is_empty()
            && graph
                .nodes
                .values()
                .filter(|n| n.layer == 1)
                .any(|n| n.sources.iter().any(|s| s.text.contains(q)))
        {
            return (vec![], q);
        }
        return (ids, tail.trim());
    }
    (vec![], q)
}
impl<'a> Tree<'a> {
    fn build(graph: &'a Graph, scope: Scope, required: &[String], version: Option<&str>) -> Self {
        let visible = |s: &Source| {
            version.is_none_or(|v| v == s.id)
                && scope.includes(s.at)
                && required.iter().all(|k| s.categories.contains(k))
        };
        // An automatic title can quote a sibling outside the selected day or categories.
        let mut masked_labels = BTreeSet::new();
        if scope.day.is_some()
            || scope.window.is_some()
            || !required.is_empty()
            || version.is_some()
        {
            for node in graph.nodes.values().filter(|n| n.generated) {
                if node.sources.iter().any(|s| !visible(s)) {
                    masked_labels.insert(node.id.as_str());
                }
            }
        }
        let mut down = BTreeMap::<&str, Vec<&str>>::new();
        for edge in graph.edges.iter().filter(|e| e.source) {
            down.entry(&edge.to).or_default().push(&edge.from);
        }
        let mut leaves = BTreeMap::<&str, Branch<'a>>::new();
        let mut below = BTreeMap::<&str, BTreeSet<&str>>::new();
        for category in graph.nodes.values().filter(|n| n.layer == 3) {
            if !required.is_empty() && !required.contains(&category.id) {
                continue;
            }
            let root = category.id.as_str();
            for &mid in down.get(root).into_iter().flatten() {
                for &leaf in down.get(mid).into_iter().flatten() {
                    let detail = &graph.nodes[leaf];
                    let sources: Vec<_> = detail.sources.iter().filter(|s| visible(s)).collect();
                    if !sources.iter().any(|s| s.categories.contains(&category.id)) {
                        continue;
                    }
                    leaves
                        .entry(leaf)
                        .or_insert_with(|| Branch {
                            summary: &graph.nodes[mid],
                            detail,
                            classes: BTreeSet::new(),
                            sources,
                        })
                        .classes
                        .insert(root);
                    for id in [root, mid, leaf] {
                        below.entry(id).or_default().insert(leaf);
                    }
                }
            }
        }
        Self {
            graph,
            visible: leaves
                .values()
                .flat_map(|l| l.sources.iter().map(|s| s.id.as_str()))
                .collect(),
            leaves,
            below,
            masked_labels,
            scope,
        }
    }
    fn label(&self, n: &'a Node) -> &'a str {
        if self.masked_labels.contains(n.id.as_str()) {
            return if n.layer == 2 {
                "概括"
            } else {
                "详细记忆"
            };
        }
        &n.label
    }
    /// A booking and its instructions can be separate messages within one
    /// event. Only fetch timed siblings when the direct hit lacks that field.
    fn complete_time(&self, query: &str, hits: &mut Vec<Hit<'a>>) {
        let asks_when = [
            "什么时候",
            "几时",
            "几点",
            "哪天",
            "几号",
            "哪一天",
            "什么时间",
            "星期几",
            "周几",
        ]
        .iter()
        .any(|cue| query.contains(cue));
        if !asks_when || !Features::new(query).identifiers.is_empty() {
            return;
        }
        let has_time = |s: &Source| {
            let t = &s.text;
            [
                "周一", "周二", "周三", "周四", "周五", "周六", "周日", "周末", "星期", "上午",
                "下午", "晚上", "明天", "后天", "今天",
            ]
            .iter()
            .any(|cue| t.contains(cue))
                || t.chars().zip(t.chars().skip(1)).any(|(a, b)| {
                    (a.is_numeric() || "零一二三四五六七八九十两".contains(a))
                        && "点时月号日:：".contains(b)
                })
        };
        let Some(seed) = hits.first() else { return };
        if hits.iter().any(|h| h.sources.iter().any(|s| has_time(s))) {
            return;
        }
        let summary = self.leaves[seed.id].summary;
        let score = seed.score * 0.88;
        let mut extra = Vec::new();
        for &leaf in &self.below[summary.id.as_str()] {
            let branch = &self.leaves[leaf];
            let sources: Vec<_> = branch
                .sources
                .iter()
                .copied()
                .filter(|s| has_time(s))
                .collect();
            let Some(first) = sources.first() else {
                continue;
            };
            let Some(&root) = branch
                .classes
                .iter()
                .find(|&&c| first.categories.iter().any(|k| k == c))
            else {
                continue;
            };
            extra.push(Hit {
                id: leaf,
                score,
                reason: format!(
                    "同一概括下的时间线索，需核对 · {} → {}",
                    self.label(summary),
                    self.label(branch.detail)
                ),
                phase: Phase::Original,
                path: vec![root, &summary.id, leaf],
                sources,
            });
        }
        extra.sort_by_key(|h| std::cmp::Reverse(h.sources[0].at));
        for h in extra.into_iter().take(2) {
            if let Some(existing) = hits.iter_mut().find(|v| v.id == h.id) {
                existing.sources.extend(h.sources);
            } else {
                hits.push(h)
            }
        }
    }
    fn excerpt(&self, n: &'a Node) -> &'a str {
        if n.sources
            .iter()
            .all(|s| self.visible.contains(s.id.as_str()))
        {
            &n.summary
        } else {
            ""
        }
    }
    fn global_matches(
        &self,
        query: &str,
        cache: &mut SearchCache,
        mut route: Option<&mut Route<'a>>,
    ) -> (Vec<Hit<'a>>, bool) {
        let timed = self.scope.window.is_some() || self.scope.day.is_some();
        let mut hits = Vec::new();
        let mut docs = Vec::new();
        for branch in self.leaves.values() {
            for s in &branch.sources {
                docs.push(Passage {
                    text: &s.text,
                    title: self.label(branch.summary),
                    detail: self.label(branch.detail),
                    excerpt: self.excerpt(branch.summary),
                    prior: route
                        .as_ref()
                        .map(|r| r.prior(&branch.summary.id, &s.categories)),
                    classes: s
                        .categories
                        .iter()
                        .map(|c| self.graph.nodes[c].label.as_str())
                        .collect(),
                });
            }
        }
        let (ranks, degraded) = if query.is_empty() {
            let why = if timed {
                "按时间回查"
            } else {
                "按类别回查"
            };
            (
                vec![Some(retrieval::Match { score: 1., why }); docs.len()],
                false,
            )
        } else {
            let (ranks, degraded) = retrieval::rank(query, &docs, cache, true);
            if let Some(plan) = &mut route {
                for (m, d) in ranks.iter().zip(&docs) {
                    if m.is_some() {
                        plan.shortlisted += 1;
                        if d.prior.is_some_and(|p| !p.nominated) {
                            plan.rescued += 1;
                        }
                    }
                }
            }
            (ranks, degraded)
        };
        let mut scores = ranks.into_iter();
        for (&leaf, branch) in &self.leaves {
            let mut matched = Vec::new();
            for &source in &branch.sources {
                if let Some(Some(rank)) = scores.next() {
                    matched.push((source, rank))
                }
            }
            matched.sort_by(|(a, x), (b, y)| y.score.total_cmp(&x.score).then(b.at.cmp(&a.at)));
            let Some((_, rank)) = matched.first() else {
                continue;
            };
            let quality = rank.score;
            let why = rank.why;
            let sources: Vec<_> = matched.into_iter().map(|(s, _)| s).collect();
            let eligible = |k: &str| {
                branch.classes.contains(k) && sources[0].categories.iter().any(|id| id == k)
            };
            let Some(root) = route
                .as_deref()
                .and_then(|r| r.classes.iter().map(|pass| pass.id).find(|k| eligible(k)))
                .or_else(|| branch.classes.iter().copied().find(|k| eligible(k)))
            else {
                continue;
            };
            let class_names = branch
                .classes
                .iter()
                .filter(|&&id| sources.iter().any(|s| s.categories.iter().any(|k| k == id)))
                .map(|&id| self.graph.nodes[id].label.as_str())
                .collect::<Vec<_>>()
                .join(" / ");
            let path = vec![root, branch.summary.id.as_str(), leaf];
            let score = quality
                * (0.96 + 0.025 * branch.detail.activity + 0.015 * branch.detail.importance);
            let reason = format!(
                "{why} · {class_names} → {} → {}",
                self.label(branch.summary),
                self.label(branch.detail)
            );
            hits.push(Hit {
                id: leaf,
                score,
                reason,
                sources,
                phase: Phase::Original,
                path,
            });
        }
        hits.sort_by(|a, b| b.score.total_cmp(&a.score).then(a.id.cmp(b.id)));
        (hits, degraded)
    }
    fn descend(
        &self,
        query: &str,
        cache: &mut SearchCache,
        mut route: Option<&mut Route<'a>>,
    ) -> (Vec<Hit<'a>>, bool) {
        let mut local = route
            .as_deref_mut()
            .map_or_else(Vec::new, |plan| self.follow(query, plan));
        let local_only = route.as_ref().is_some_and(|plan| plan.local_only);
        let (mut hits, degraded) = if local_only {
            (Vec::new(), false)
        } else {
            self.global_matches(query, cache, route.as_deref_mut())
        };
        if !query.is_empty() {
            // For an inferred event, require corroboration for the *parent*.
            // A child may still be recovered even with no global text match.
            if !local_only && let Some(mid) = route.as_ref().and_then(|p| p.followed) {
                let summary = &self.graph.nodes[mid];
                let confirmed = hits.first().is_some_and(|h| h.path[1] == mid)
                    || (!summary.generated
                        && hits.iter().any(|h| h.path[1] == mid && h.score >= 0.70));
                if !confirmed {
                    local.clear();
                }
            }
            self.complete_time(query, &mut hits);
            hits.sort_by(|a, b| b.score.total_cmp(&a.score));
            // A repeated form with a different shop or name should not fill
            // the whole window for a question made of several clues.
            if hits.len() > 5
                && query.chars().count() > 6
                && Features::new(query).identifiers.is_empty()
            {
                diversify(&mut hits);
            }
            // A request for a pair still descends first, but reserve room in
            // the first five results for both ends of a confirmed connection.
            let limit = if asks_pair(query) { 3 } else { 5 };
            hits.truncate(limit);
            let preferred = route
                .as_deref()
                .and_then(|plan| self.preferred(query, plan, &hits, &local));
            vertical::reserve(&mut hits, local, limit, preferred);
            if let Some(plan) = route {
                plan.local
                    .retain(|id| hits.iter().any(|h| h.sources.iter().any(|s| s.id == *id)));
            }
        }
        let mut positions = BTreeMap::<&str, usize>::new();
        let mut context = Vec::<Hit<'a>>::new();
        for hit in &hits {
            let branch = &self.leaves[hit.id];
            for id in
                std::iter::once(branch.summary.id.as_str()).chain(branch.classes.iter().copied())
            {
                let category = self.graph.nodes[id].layer == 3;
                let mut witnesses = hit
                    .sources
                    .iter()
                    .copied()
                    .filter(|s| !category || s.categories.iter().any(|c| c == id))
                    .peekable();
                if witnesses.peek().is_none() {
                    continue;
                }
                let i = *positions.entry(id).or_insert_with(|| {
                    let mut path = hit.path.clone();
                    if category {
                        path[0] = id;
                    }
                    context.push(Hit {
                        id,
                        score: hit.score,
                        reason: format!("来源 · {}", self.label(branch.detail)),
                        sources: Vec::new(),
                        phase: Phase::Context,
                        path,
                    });
                    context.len() - 1
                });
                context[i].sources.extend(witnesses);
            }
        }
        hits.extend(context);
        (hits, degraded)
    }

    fn usable(&self, e: &crate::Edge) -> bool {
        !e.source
            && self.below.contains_key(e.from.as_str())
            && self.below.contains_key(e.to.as_str())
            && (!e.proofs.is_empty()
                || [&e.from, &e.to].iter().all(|id| {
                    self.graph.nodes[*id]
                        .sources
                        .iter()
                        .all(|s| self.visible.contains(s.id.as_str()))
                }))
            && e.proofs.iter().chain(&e.hints).all(|p| {
                self.scope.includes(p.at)
                    && p.sources.iter().all(|s| self.visible.contains(s.as_str()))
            })
    }

    /// A user-confirmed reason may be the only place where the intent was stated.
    fn reverse_links(&self, hits: &mut Vec<Hit<'a>>, query: &str, cache: &mut SearchCache) -> bool {
        let mut seen: BTreeSet<&str> = hits
            .iter()
            .filter(|h| h.phase != Phase::Context)
            .flat_map(|h| h.sources.iter().map(|s| s.id.as_str()))
            .collect();
        let mut remaining =
            5usize.saturating_sub(hits.iter().filter(|h| h.phase == Phase::Related).count());
        let asks_relation = asks_relation(query);
        let proofs: Vec<_> = self
            .graph
            .edges
            .iter()
            .filter(|e| !e.proofs.is_empty() && self.usable(e))
            .flat_map(|e| e.proofs.iter().map(move |p| (e, p)))
            .collect();
        let docs: Vec<_> = proofs
            .iter()
            .map(|(_, p)| Passage {
                text: &p.reason,
                title: "",
                detail: "",
                excerpt: "",
                prior: None,
                classes: vec![],
            })
            .collect();
        // Rank direct, visible proof text before weaker associative hops
        // take the evidence budget. Do not treat a hint as a proof.
        let (ranks, degraded) = if asks_relation {
            retrieval::rank(query, &docs, cache, false)
        } else {
            (vec![None; docs.len()], false)
        };
        let mut ordered: Vec<_> = proofs
            .into_iter()
            .zip(ranks)
            .map(|((e, p), rank)| {
                let direct = relevance(query, &p.reason);
                let score = direct.max(rank.map_or(0., |r| r.score));
                (e, p, score, direct)
            })
            .collect();
        ordered.sort_by(|a, b| b.2.total_cmp(&a.2));
        for (index, (e, proof, score, direct)) in ordered.into_iter().enumerate() {
            if remaining == 0 {
                break;
            }
            let matches_reason = direct >= 0.23 || (index == 0 && asks_relation && score >= 0.55);
            // If both sides have already been found by the text search, keep
            // the actual link evidence without repeating either message.
            if proof.sources.iter().all(|id| seen.contains(id.as_str())) {
                if (asks_relation || matches_reason)
                    && proof.sources.iter().all(|id| {
                        hits.iter().any(|h| {
                            h.phase == Phase::Original && h.sources.iter().any(|s| s.id == *id)
                        })
                    })
                    && let Some(h) = hits.iter_mut().find(|h| {
                        h.phase == Phase::Original
                            && h.sources.iter().any(|s| s.id == proof.sources[0])
                    })
                {
                    h.reason.push_str(&format!(
                        " · 关系依据 {} {} · {} ↔ {} · {}",
                        proof.id,
                        proof.at.to_rfc3339(),
                        proof.sources[0],
                        proof.sources[1],
                        proof.reason
                    ));
                    remaining -= 1;
                }
                continue;
            }
            if !matches_reason {
                continue;
            }
            if proof
                .sources
                .iter()
                .filter(|s| !seen.contains(s.as_str()))
                .count()
                > remaining
            {
                continue;
            }
            for src in &proof.sources {
                if !seen.insert(src.as_str()) {
                    continue;
                }
                let Some((&id, s)) = self
                    .leaves
                    .iter()
                    .find_map(|(id, b)| b.sources.iter().find(|s| s.id == *src).map(|s| (id, *s)))
                else {
                    continue;
                };
                remaining -= 1;
                hits.push(Hit {
                    id,
                    score: 0.75 * e.weight,
                    phase: Phase::Related,
                    reason: format!(
                        "关系依据 {} {} · {} ↔ {} · {}",
                        proof.id,
                        proof.at.to_rfc3339(),
                        self.label(&self.graph.nodes[&e.from]),
                        self.label(&self.graph.nodes[&e.to]),
                        proof.reason
                    ),
                    sources: vec![s],
                    path: vec![&e.from, &e.to, id],
                });
            }
        }
        degraded
    }
    /// A sideways hop is never an answer by itself. Descend again to original evidence.
    fn expand(&self, hits: &mut Vec<Hit<'a>>) {
        let Some(best) = hits
            .iter()
            .filter(|h| h.phase == Phase::Original)
            .map(|h| h.score)
            .max_by(f64::total_cmp)
        else {
            return;
        };
        let mut related = BTreeMap::<&str, Hit<'a>>::new();
        let seeds: BTreeMap<_, _> = hits
            .iter()
            .filter(|h| h.phase != Phase::Related)
            .map(|h| (h.id, h))
            .collect();
        let reserved: BTreeSet<_> = hits
            .iter()
            .filter(|h| h.phase == Phase::Related)
            .map(|h| h.id)
            .collect();
        let remaining =
            5usize.saturating_sub(hits.iter().filter(|h| h.phase == Phase::Related).count());
        let edges: Vec<_> = self.graph.edges.iter().filter(|e| self.usable(e)).collect();
        let mut fan = BTreeMap::<&str, f64>::new();
        for e in &edges {
            for id in [&e.from, &e.to] {
                *fan.entry(id).or_default() += e.weight;
            }
        }
        let mut edges = edges;
        edges.sort_by(|a, b| b.weight.total_cmp(&a.weight));
        let mut traversed = BTreeMap::<&str, usize>::new();
        for e in edges {
            for (a, b) in [(&e.from, &e.to), (&e.to, &e.from)] {
                let Some(seed) = seeds.get(a.as_str()) else {
                    continue;
                };
                if seed.score < best * 0.75 || seeds.contains_key(b.as_str()) {
                    continue;
                }
                if seed.score < 0.60 {
                    continue;
                }
                let n = traversed.entry(a).or_default();
                if *n >= 3 {
                    continue;
                }
                *n += 1;
                let hub = if self.graph.nodes[b].layer == 3 {
                    let summaries = self.below[b.as_str()]
                        .iter()
                        .map(|leaf| &self.leaves[leaf].summary.id)
                        .collect::<BTreeSet<_>>();
                    (1. + (summaries.len().max(1) as f64).ln()).sqrt()
                } else {
                    1.
                };
                let score = seed.score * 0.8 * e.weight / fan[a.as_str()].max(1.) / hub;
                // Text similarity alone is particularly noisy on repeated forms.
                // It must not displace an explicit link or a specific shared event.
                let text_only = e.proofs.is_empty() && e.hints.is_empty() && e.evidence.is_empty();
                if score < 0.12 || (text_only && (score < 0.27 || seed.score < best * 0.92)) {
                    continue;
                }
                let target = &self.graph.nodes[b];
                for &leaf in &self.below[b.as_str()] {
                    if seeds.contains_key(leaf)
                        || reserved.contains(leaf)
                        || related.get(leaf).is_some_and(|h| h.score >= score)
                    {
                        continue;
                    }
                    let branch = &self.leaves[leaf];
                    let sources: Vec<_> = branch
                        .sources
                        .iter()
                        .copied()
                        .rev()
                        .filter(|s| {
                            if !e.proofs.is_empty() {
                                return e.proofs.iter().any(|proof| {
                                    let (left, right) = if a == &e.from { (0, 1) } else { (1, 0) };
                                    proof.sources[right] == s.id
                                        && seed
                                            .sources
                                            .iter()
                                            .any(|src| src.id == proof.sources[left])
                                });
                            }
                            if target.layer != 3 {
                                return true;
                            }
                            // A category can cover thousands of unrelated episodes. Only the two
                            // specific messages supporting the category link may bridge this hop.
                            s.categories.contains(b)
                                && e.evidence.iter().any(|(l, r)| {
                                    let (left, right) = if a == &e.from { (l, r) } else { (r, l) };
                                    right == &s.id && seed.sources.iter().any(|src| src.id == *left)
                                })
                        })
                        .collect();
                    if sources.is_empty() {
                        continue;
                    }
                    let mut path = vec![a.as_str(), b.as_str()];
                    if target.layer == 3 {
                        path.push(&branch.summary.id);
                    }
                    if target.layer > 1 {
                        path.push(leaf);
                    }
                    let trail = path[1..]
                        .iter()
                        .map(|&id| self.label(&self.graph.nodes[id]))
                        .collect::<Vec<_>>()
                        .join(" → ");
                    let why = if e.proofs.is_empty() {
                        format!("间接线索，需核对 · {}", e.reason)
                    } else {
                        e.proofs
                            .iter()
                            .filter(|proof| {
                                let (left, right) = if a == &e.from { (0, 1) } else { (1, 0) };
                                seed.sources.iter().any(|s| s.id == proof.sources[left])
                                    && sources.iter().any(|s| s.id == proof.sources[right])
                            })
                            .map(|p| format!("{} ({} {})", p.reason, p.id, p.at.to_rfc3339()))
                            .collect::<Vec<_>>()
                            .join(" · ")
                    };
                    let reason = format!(
                        "沿关联 {} ↔ {trail} · {}",
                        self.label(&self.graph.nodes[a]),
                        why
                    );
                    related.insert(
                        leaf,
                        Hit {
                            id: leaf,
                            score,
                            reason,
                            sources,
                            phase: Phase::Related,
                            path,
                        },
                    );
                }
            }
        }
        let mut more: Vec<_> = related.into_values().collect();
        more.sort_by(|a, b| b.score.total_cmp(&a.score));
        let extra: Vec<_> = more.into_iter().take(remaining).collect();
        drop(seeds);
        hits.extend(extra);
    }
}
fn diversify(hits: &mut Vec<Hit<'_>>) {
    let mut kept = Vec::new();
    hits.retain(|h| {
        if kept.len() >= 5 {
            return false;
        }
        let text = &h.sources[0].text;
        if h.score >= 0.95 || text.chars().count() < 12 {
            return true;
        }
        let pairs: BTreeSet<_> = text
            .chars()
            .zip(text.chars().skip(1))
            .filter(|(a, b)| a.is_alphanumeric() && b.is_alphanumeric())
            .collect();
        if pairs.len() >= 10
            && kept.iter().any(|used: &BTreeSet<_>| {
                let overlap = pairs.intersection(used).count();
                overlap * 4 >= pairs.len() + used.len()
            })
        {
            return false;
        }
        kept.push(pairs);
        true
    })
}

fn asks_relation(query: &str) -> bool {
    asks_pair(query)
        || [
            "关系",
            "相关",
            "有关",
            "关联",
            "联系",
            "用途",
            "原因",
            "为什么",
            "哪几",
            "什么用",
            "拼",
            "搭配",
            "搭上",
            "凑",
            "两个",
            "各用",
            "分别",
            "一块",
            "拿来",
            "用什么",
            "干什么",
            "一起",
            "哪种材料",
        ]
        .iter()
        .any(|cue| query.contains(cue))
}

fn asks_pair(q: &str) -> bool {
    [
        "哪两",
        "两样",
        "两件",
        "配合",
        "配什么",
        "合起来",
        "组合",
        "搭什么",
        "拼成",
    ]
    .iter()
    .any(|s| q.contains(s))
}

// A request about current plans alone does not authorize showing earlier values.
pub(super) fn asks_history(q: &str) -> bool {
    let has = |xs: &[&str]| xs.iter().any(|s| q.contains(s));
    if has(&[
        "历次",
        "历史版本",
        "变更记录",
        "改了几次",
        "改过",
        "旧版",
        "变更前",
        "修改前",
        "改动前",
        "改前",
        "前后两",
    ]) {
        return true;
    }
    let change = has(&[
        "改",
        "变",
        "换",
        "挪",
        "移到",
        "搬到",
        "更正",
        "纠正",
        "重新定",
        "调整",
        "替换",
    ]);
    let previous = has(&[
        "最早",
        "最初",
        "原先",
        "原定",
        "当初",
        "原来",
        "原本",
        "起初",
        "本来",
        "一开始",
        "初稿",
        "原话",
    ]);
    let comparison = has(&[
        "最终", "最后", "后来", "之后", "现在", "以后", "先后", "前后", "早先",
    ]);
    let starts_before = has(&["先", "以前", "之前", "前后", "刚开始", "早期"]);
    let questions = q.matches(['哪', '谁', '几', '什']).count();
    if asks_pair(q) && !(change && comparison) {
        return false;
    }
    if has(&["最早"])
        && !change
        && !comparison
        && has(&["哪年", "哪一年", "几点", "几月", "发现", "看到"])
    {
        return false;
    }
    // A sequence of independent actions is not a request to expose a prior value.
    previous
        || (change
            && (starts_before
                || has(&["从哪", "从谁", "从什", "从几"])
                || (questions >= 2 && has(&["后来", "最后", "之后", "前后", "最终", "先后"]))))
        || (has(&["先", "起初"]) && comparison && questions >= 2 && !q.contains('谁'))
}

impl Graph {
    /// Filter the allowed sources before matching, including time-only requests.
    pub fn retrieve(
        &self,
        query: &str,
        day: Option<NaiveDate>,
        range: Option<(Time, Time)>,
        expand: bool,
    ) -> Result<Recall<'_>> {
        self.retrieve_cached(query, day, range, expand, &mut SearchCache::default())
    }

    pub fn retrieve_cached(
        &self,
        query: &str,
        day: Option<NaiveDate>,
        range: Option<(Time, Time)>,
        expand: bool,
        cache: &mut SearchCache,
    ) -> Result<Recall<'_>> {
        if query.trim().is_empty() && day.is_none() && range.is_none() {
            return Ok(Recall::default());
        }
        let (required, terms) = split_query(self, query);
        let parsed = time_query::parse(terms, self.at)?;
        let mut scope = Scope { day, window: range };
        if let Some(ref w) = parsed {
            scope.window =
                Some(range.map_or((w.from, w.to), |(a, b)| (w.from.max(a), w.to.min(b))));
        }
        if scope.window.is_some_and(|(from, to)| from >= to) {
            return Err("时间条件没有有效交集".into());
        }
        let terms = parsed.as_ref().map_or(terms, |w| w.remaining.as_str());
        // Never reinterpret a missing or out-of-scope notebook number as a quantity.
        if let Some(num) = terms
            .strip_prefix('#')
            .filter(|v| v.chars().all(|c| c.is_ascii_digit()))
        {
            let n = num.parse::<usize>().map_err(|_| "编号无效")?;
            let mut recall = Recall {
                constrained: true,
                ..Recall::default()
            };
            if let Some(version) = self.numbers.get(&n) {
                let tree = Tree::build(self, scope, &required, Some(version));
                let (all, _) = tree.descend("", cache, None);
                for mut hit in all {
                    hit.reason = format!("编号 #{n}");
                    recall.hits.push(hit);
                }
            }
            return Ok(recall);
        }
        let tree = Tree::build(self, scope, &required, None);
        let mut route = (!terms.is_empty() && retrieval::identifiers(terms).is_empty())
            .then(|| tree.breadth(terms, &required));
        let (mut hits, mut degraded) = tree.descend(terms, cache, route.as_mut());
        let constrained = day.is_some() || scope.window.is_some() || !required.is_empty();
        let history = !constrained && asks_history(terms);
        if expand
            && !terms.is_empty()
            && !route.as_ref().is_some_and(|p| p.local_only)
            && Features::new(terms).identifiers.is_empty()
        {
            degraded |= tree.reverse_links(&mut hits, terms, cache);
            tree.expand(&mut hits);
        }
        if hits.is_empty()
            && let Some(w) = &parsed
            && Features::new(terms).identifiers.is_empty()
            && (w.to - w.from).num_minutes() <= 120
            && terms.contains(['谁', '哪', '什', '？', '?'])
        {
            let (mut timed, _) = tree.descend("", cache, None);
            timed.retain(|h| h.phase == Phase::Original);
            timed.truncate(5);
            for h in &mut timed {
                h.reason = format!("仅时间命中，内容待核实 · {}", h.reason)
            }
            hits = timed;
        }
        Ok(Recall {
            hits,
            degraded,
            history,
            constrained,
            route,
        })
    }
    pub fn deep_search(&self, query: &str, day: Option<NaiveDate>) -> Vec<Hit<'_>> {
        self.retrieve(query, day, None, false)
            .map(|r| r.hits)
            .unwrap_or_default()
    }
    pub fn search(&self, query: &str, day: Option<NaiveDate>) -> Vec<Hit<'_>> {
        self.retrieve(query, day, None, true)
            .map(|r| r.hits)
            .unwrap_or_default()
    }
}
#[cfg(test)]
mod tests {
    use crate::{Book, timestamp};
    #[test]
    fn midnight_filters_sources_before_traversal_and_never_heats() {
        let mut b = Book::default();
        let a = timestamp("2026-12-31T23:59:00+08:00").unwrap();
        let z = timestamp("2027-01-01T00:01:00+08:00").unwrap();
        b.record(a, "a", &["add", "项目", "开发", "样机", "旧版橘子汽水"])
            .unwrap();
        b.record(z, "b", &["add", "项目", "开发", "样机", "新版苹果果汁"])
            .unwrap();
        let g = b.graph(z).unwrap();
        assert!(g.search("苹果", Some(a.date_naive())).is_empty());
        for _ in 0..50 {
            assert_eq!(g.search("汽水", Some(a.date_naive()))[0].sources.len(), 1);
        }
        assert_eq!(g.search("", Some(z.date_naive()))[0].sources[0].id, "b");
        assert_eq!(g, b.graph(z).unwrap());
    }
}
