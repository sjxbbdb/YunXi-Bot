//! Access is decided on version IDs, before generating titles, edges or search passages.
use crate::{
    Book, ChatSource, Phase, Record, Result, SearchCache, Time, graph, proof, salience::Policy,
};
use std::{
    borrow::Cow,
    collections::{BTreeMap, BTreeSet},
};

#[derive(Debug)]
pub struct Decision {
    pub importance: f64,
    pub days: usize,
    pub half_life: f64,
    pub retention: f64,
    pub pinned: bool,
    pub muted: bool,
    pub expired: bool,
    pub explicit: bool,
    pub ambient: bool,
}
#[derive(Debug)]
pub struct Suggestion {
    pub version: String,
    pub score: f64,
    pub text: String,
}

#[derive(Debug)]
pub struct WakeRecord {
    pub id: String,
    pub text: String,
    pub at: Time,
    pub retention: f64,
    pub ambient: bool,
    pub classes: Vec<String>,
    pub group: String,
    pub summary: String,
    pub neighbors: BTreeMap<(u8, String), f64>,
}

#[derive(Debug)]
pub struct BranchMeta {
    pub id: String,
    pub ordinal: Option<u64>,
    pub source_date: Option<chrono::NaiveDate>,
}

#[derive(Debug)]
pub struct ActivationRecord {
    pub number: usize,
    pub id: String,
    pub text: String,
    pub ambient: bool,
    pub explicit: bool,
    pub muted: bool,
    pub categories: Vec<String>,
    pub summaries: Vec<String>,
    pub importance: f64,
    pub activity: f64,
    pub neighbors: BTreeMap<String, f64>,
}

pub(super) fn grounded(mut available: BTreeSet<String>, rules: &proof::Rules) -> BTreeSet<String> {
    if rules.is_empty() {
        return available;
    }
    // Disabled intermediate results must not re-enter through an otherwise valid proof.
    let enabled = rules
        .iter()
        .filter(|(id, _)| available.remove(*id))
        .map(|(id, rule)| (id.clone(), rule.clone()))
        .collect();
    proof::derive(&available, &enabled)
}

impl Book {
    pub(super) fn bind_rule(&mut self, key: &str, expression: &str) -> Result<()> {
        let target = self.resolve_current(key)?;
        self.need_active(target)?;
        if self.rules.contains_key(target) {
            return Err("当前结论已经绑定依据".into());
        }
        let rule = proof::parse(expression)?;
        for id in rule.iter().flatten() {
            self.need_active(id)?;
            if self.seq(id) >= self.seq(target) {
                return Err("推导只能引用早于结论的有效版本".into());
            }
        }
        self.rules.insert(target.to_owned(), rule);
        Ok(())
    }
    /// Build the background draft index without generating graph edges or summaries.
    /// Its authorization ends at the earliest possible time-driven policy change.
    pub fn draft_index(&self, at: Time) -> Result<(Option<Time>, Vec<Record<'_>>)> {
        self.check_time(at)?;
        let allowed = self.allowed(at, true);
        let default = Policy::default();
        let controls = self
            .policies
            .values()
            .filter_map(|policy| policy.next_control_change(at));
        let cooling = self.current.iter().filter_map(|(root, id)| {
            let fact = &self.facts[id];
            self.policies
                .get(root)
                .unwrap_or(&default)
                .next_cooling_change(fact.at, at, graph::importance(&fact.text))
        });
        let until = controls.chain(cooling).min();
        let rows = self
            .entries(false)
            .into_iter()
            .filter(|row| allowed.contains(row.version))
            .collect();
        Ok((until, rows))
    }

    fn check_time(&self, at: Time) -> Result<()> {
        if self.latest.is_some_and(|t| t > at) {
            return Err("查看时刻早于最新记录，不能混用未来信息".into());
        }
        Ok(())
    }
    fn allowed(&self, at: Time, ambient: bool) -> BTreeSet<String> {
        self.eligible_sources(at, ambient, false)
    }
    // Only an explicit history query may ignore age. Keep all proof and mute checks.
    fn eligible_sources(&self, at: Time, ambient: bool, include_cold: bool) -> BTreeSet<String> {
        let default = Policy::default();
        let mut candidates = BTreeSet::new();
        let mut rules = self.rules.clone();
        // A prior version can still be historical context. Propagate expiry in
        // event order, including via an intermediate version later superseded.
        let mut expired = BTreeSet::new();
        if self.policies.values().any(|p| p.expired(at)) {
            let mut contexts: Vec<_> = self.provenance.by_event.iter().collect();
            contexts.sort_by_cached_key(|(id, _)| self.seq(id));
            for (id, src) in contexts {
                if self
                    .policies
                    .get(&self.facts[id].root)
                    .is_some_and(|p| p.expired(at))
                    || src.via.iter().any(|k| expired.contains(k))
                {
                    expired.insert(id.clone());
                }
            }
        }
        for (root, id) in &self.current {
            let f = &self.facts[id];
            let policy = self.policies.get(root).unwrap_or(&default);
            if policy.expired(at)
                || expired.contains(id)
                || (ambient
                    && (policy.muted(at)
                        || (!include_cold
                            && !policy.assess(f.at, at, graph::importance(&f.text)).eligible)))
            {
                continue;
            }
            // v3 context is not a formal proof. Suppress indirect suggestions when
            // any context is unavailable. Explicit v3 evidence can still show gaps.
            if let Some(src) = self
                .provenance
                .by_event
                .get(id)
                .filter(|src| src.has_support())
            {
                let priors = rules
                    .entry(id.clone())
                    .or_insert_with(|| vec![BTreeSet::new()]);
                for clause in priors.iter_mut() {
                    clause.extend(
                        src.via
                            .iter()
                            .filter(|k| ambient || self.active(k))
                            .cloned(),
                    );
                }
                // An empty clause here means all the v3 references were historical.
                // They explain the note but are not current evidence.
                if priors.iter().any(BTreeSet::is_empty) {
                    rules.remove(id);
                }
            }
            candidates.insert(id.clone());
        }
        grounded(candidates, &rules)
    }
    pub fn decision(&self, at: Time, key: &str) -> Result<Decision> {
        self.check_time(at)?;
        let id = self.resolve_current(key)?;
        let f = self.need_active(id)?;
        let policy = self.policies.get(&f.root).cloned().unwrap_or_default();
        let importance = graph::importance(&f.text);
        let a = policy.assess(f.at, at, importance);
        Ok(Decision {
            importance,
            days: a.days,
            half_life: a.half_life,
            retention: a.retention,
            muted: policy.muted(at),
            expired: policy.expired(at),
            pinned: a.pinned,
            explicit: self.allowed(at, false).contains(id),
            ambient: self.allowed(at, true).contains(id),
        })
    }
    pub(super) fn detach(&mut self, roots: &BTreeSet<String>) {
        for root in roots {
            if let Some(version) = self
                .current
                .remove(root)
                .or_else(|| self.trash.remove(root))
            {
                self.trashed_at.remove(&version);
                // A manually written title may also repeat a withdrawn detail.
                self.generated
                    .extend(self.facts[&version].ids.iter().cloned());
            }
        }
        self.signals.retain(|s| {
            !s.witnesses
                .iter()
                .any(|id| roots.contains(&self.facts[id].root))
        });
    }
    fn filtered(&self, at: Time, ambient: bool) -> Result<Cow<'_, Self>> {
        self.check_time(at)?;
        if !ambient && self.policies.is_empty() && self.rules.is_empty() {
            return Ok(Cow::Borrowed(self));
        }
        let allowed = self.allowed(at, ambient);
        Ok(self.project_allowed(&allowed))
    }
    fn project_allowed(&self, allowed: &BTreeSet<String>) -> Cow<'_, Self> {
        let excluded: BTreeSet<_> = self
            .current
            .iter()
            .filter(|(_, id)| !allowed.contains(*id))
            .map(|(r, _)| r.clone())
            .collect();
        if excluded.is_empty() {
            return Cow::Borrowed(self);
        }
        let mut b = self.clone();
        b.detach(&excluded);
        b.regroup();
        b.refresh_labels();
        Cow::Owned(b)
    }

    fn wake_membership(&self, at: Time) -> Result<(BTreeSet<String>, BTreeSet<String>)> {
        self.check_time(at)?;
        Ok((
            self.eligible_sources(at, true, true),
            self.allowed(at, true),
        ))
    }

    /// Read-only local projection. Only the age gate differs from automatic recall.
    /// Project after proof closure so even titles and fanout counts respect exclusions.
    pub fn wake_view(&self, at: Time) -> Result<Vec<WakeRecord>> {
        let (eligible, warm) = self.wake_membership(at)?;
        let mut allowed = self.project_allowed(&eligible);
        if let Cow::Owned(ref mut view) = allowed {
            // Preserve denials. The graph checks witnesses for positive links.
            view.signals.clone_from(&self.signals);
        }
        let graph = graph::project(&allowed, at);
        let mut rows = BTreeMap::new();
        for (id, f) in allowed.ordered() {
            let policy = self.policies.get(&f.root).cloned().unwrap_or_default();
            let state = policy.assess(f.at, at, graph::importance(&f.text));
            let summary = &graph.nodes[&f.ids[1]];
            rows.insert(
                id.to_owned(),
                WakeRecord {
                    id: id.to_owned(),
                    text: f.text.clone(),
                    at: f.at,
                    retention: state.retention,
                    ambient: warm.contains(id),
                    classes: f.classes.clone(),
                    group: summary.sources.first().ok_or("empty summary")?.id.clone(),
                    summary: summary.summary.clone(),
                    neighbors: BTreeMap::new(),
                },
            );
        }
        for edge in graph.edges.iter().filter(|e| !e.source) {
            let a = &graph.nodes[&edge.from];
            let b = &graph.nodes[&edge.to];
            let mut link = |x: &str, y: &str| {
                if x == y || !eligible.contains(x) || !eligible.contains(y) {
                    return;
                }
                for (from, to) in [(x, y), (y, x)] {
                    if let Some(r) = rows.get_mut(from) {
                        let w = r.neighbors.entry((a.layer, to.to_owned())).or_default();
                        *w = w.max(edge.weight);
                    }
                }
            };
            if a.layer == 3 {
                for (x, y) in &edge.evidence {
                    link(x, y);
                }
            } else {
                for x in &a.sources {
                    for y in &b.sources {
                        link(&x.id, &y.id);
                    }
                }
            }
        }
        Ok(rows.into_values().collect())
    }
    /// Low-level Book methods also serve history and administration. Apply this view
    /// before listing, quoting or searching current evidence.
    pub fn for_query(&self, at: Time) -> Result<Cow<'_, Self>> {
        self.filtered(at, false)
    }

    /// Project only metadata for versions currently eligible in the wake view.
    pub fn branch_meta(&self, at: Time) -> Result<Vec<BranchMeta>> {
        let (eligible, warm) = self.wake_membership(at)?;
        warm.into_iter()
            .filter(|id| eligible.contains(id))
            .map(|id| {
                // Automatic grouping, supplements and revisions may reuse
                // labels from other rows. Only the original explicit input
                // belongs to this exact version.
                let ordinal = self.lines[self.seq(&id)]
                    .0
                    .split_once('\t')
                    .and_then(|(_, line)| {
                        let mut fields = line.split('\t');
                        if fields.next()? != id || fields.next()? != "add" {
                            return None;
                        }
                        let summary = fields.nth(1)?;
                        fields.next()?;
                        fields.next()?;
                        crate::ordinals::ordinal(summary)
                    });
                let source_date = self
                    .current_user_source(&id)?
                    .map(|source| source.at.date_naive());
                Ok(BranchMeta {
                    id,
                    ordinal,
                    source_date,
                })
            })
            .collect()
    }

    fn current_user_source(&self, id: &str) -> Result<Option<&ChatSource>> {
        Ok(self.source(id)?.filter(|source| source.role == "user"))
    }

    /// Project exact current user excerpts that are eligible for ambient recall.
    pub fn turn_view(&self, at: Time, history: bool) -> Result<Vec<(&str, &ChatSource)>> {
        self.check_time(at)?;
        let allowed = self.eligible_sources(at, true, history);
        let mut turns = Vec::new();
        for id in self.current.values().filter(|id| allowed.contains(*id)) {
            if let Some(source) = self.current_user_source(id)? {
                turns.push((id.as_str(), source));
            }
        }
        turns.sort_by(|(a_id, a), (b_id, b)| {
            (a.at, &a.session, &a.message, a.start, a_id)
                .cmp(&(b.at, &b.session, &b.message, b.start, b_id))
        });
        Ok(turns)
    }

    /// Explicit search may follow an event without revealing its original root, text or muted members.
    pub fn event_view(&self, at: Time) -> Result<Vec<Vec<String>>> {
        self.check_time(at)?;
        let valid = self.allowed(at, false);
        let mut groups: BTreeMap<&str, Vec<String>> = BTreeMap::new();
        for id in self.current.values().filter(|k| valid.contains(*k)) {
            let fact = &self.facts[id];
            if self.policies.get(&fact.root).is_some_and(|p| p.muted(at)) {
                continue;
            }
            groups.entry(&fact.ids[1]).or_default().push(id.clone());
        }
        let mut rows: Vec<_> = groups.into_values().filter(|r| r.len() > 1).collect();
        for row in &mut rows {
            row.sort();
        }
        rows.sort();
        Ok(rows)
    }

    /// Project active associations and summaries only from sources eligible for ambient recall.
    pub fn activation_view(&self, at: Time) -> Result<Vec<ActivationRecord>> {
        let explicit = self.for_query(at)?;
        let mut ambient = self.filtered(at, true)?;
        if let Cow::Owned(view) = &mut ambient {
            // The graph checks current witnesses for positive signals. A denial
            // must still close an existing edge even when its witness is muted.
            view.signals.clone_from(&self.signals);
        }
        let graph = graph::project(&ambient, at);
        let mut neighbors = BTreeMap::<String, BTreeMap<String, f64>>::new();
        for edge in graph.edges.iter().filter(|edge| !edge.source) {
            let from = &graph.nodes[&edge.from];
            let to = &graph.nodes[&edge.to];
            let mut connect = |a: &str, b: &str| {
                if a == b || !ambient.active(a) || !ambient.active(b) {
                    return;
                }
                for (left, right) in [(a, b), (b, a)] {
                    let weight = neighbors
                        .entry(left.to_owned())
                        .or_default()
                        .entry(right.to_owned())
                        .or_default();
                    *weight = weight.max(edge.weight);
                }
            };
            if from.layer == 3 {
                for (a, b) in &edge.evidence {
                    connect(a, b);
                }
            } else {
                for a in &from.sources {
                    for b in &to.sources {
                        connect(&a.id, &b.id);
                    }
                }
            }
        }

        Ok(explicit
            .entries(false)
            .into_iter()
            .map(|record| {
                let fact = &self.facts[record.version];
                let active = ambient.active(record.version);
                let mut row = ActivationRecord {
                    number: record.number,
                    id: record.version.to_owned(),
                    text: record.text.to_owned(),
                    ambient: active,
                    explicit: true,
                    muted: self.policies.get(&fact.root).is_some_and(|p| p.muted(at)),
                    categories: record.categories.to_vec(),
                    summaries: Vec::new(),
                    importance: graph::importance(record.text),
                    activity: graph::activity(&mut [record.at], at),
                    neighbors: BTreeMap::new(),
                };
                if active {
                    let fact = &ambient.facts[record.version];
                    let detail = &graph.nodes[&fact.ids[2]];
                    let summary = &graph.nodes[&fact.ids[1]].summary;
                    row.categories = fact.classes.clone();
                    if !summary.is_empty() {
                        row.summaries.push(summary.clone());
                    }
                    row.importance = detail.importance;
                    row.activity = detail.activity;
                    row.neighbors = neighbors.remove(record.version).unwrap_or_default();
                }
                row
            })
            .collect())
    }

    /// Only the strongest direct source per hit, without chat quotes, history or expansion.
    pub fn suggest(
        &self,
        at: Time,
        cue: &str,
        cache: &mut SearchCache,
    ) -> Result<(Vec<Suggestion>, bool)> {
        if cue.trim().is_empty() {
            return Err("主动联想需要线索".into());
        }
        let view = self.filtered(at, true)?;
        let g = graph::project(&view, at);
        let recall = g.retrieve_cached(cue, None, None, false, cache)?;
        let suggestions = recall
            .hits
            .iter()
            .filter(|hit| hit.phase == Phase::Original && hit.score >= 0.65)
            .filter_map(|hit| Some((hit.score, hit.sources.first()?)))
            .map(|(score, src)| Suggestion {
                version: src.id.clone(),
                score,
                text: src.text.clone(),
            })
            .collect();
        Ok((suggestions, recall.degraded))
    }
}
