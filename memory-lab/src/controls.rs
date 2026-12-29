//! Access is decided on version IDs, before generating titles, edges or search passages.
use crate::{Book, Phase, Result, SearchCache, Time, graph, proof, salience::Policy};
use std::{borrow::Cow, collections::BTreeSet};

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
    fn check_time(&self, at: Time) -> Result<()> {
        if self.latest.is_some_and(|t| t > at) {
            return Err("查看时刻早于最新记录，不能混用未来信息".into());
        }
        Ok(())
    }
    fn allowed(&self, at: Time, ambient: bool) -> BTreeSet<String> {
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
                || (ambient && !policy.assess(f.at, at, graph::importance(&f.text)).eligible)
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
        let excluded: BTreeSet<_> = self
            .current
            .iter()
            .filter(|(_, id)| !allowed.contains(*id))
            .map(|(r, _)| r.clone())
            .collect();
        if excluded.is_empty() {
            return Ok(Cow::Borrowed(self));
        }
        let mut b = self.clone();
        b.detach(&excluded);
        b.regroup();
        b.refresh_labels();
        Ok(Cow::Owned(b))
    }
    /// Low-level Book methods also serve history and administration. Apply this view
    /// before listing, quoting or searching current evidence.
    pub fn for_query(&self, at: Time) -> Result<Cow<'_, Self>> {
        self.filtered(at, false)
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
