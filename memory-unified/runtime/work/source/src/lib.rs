//! A single-user, offline multilayer memory experiment. No network or assistant runtime.
mod category;
mod controls;
mod graph;
mod language;
mod native;
mod ordinals;
mod proof;
mod provenance;
mod records;
mod relations;
mod retrieval;
mod salience;
mod search;
mod storage;
mod tagging;
mod time_query;
mod withdrawal;
use chrono::{DateTime, FixedOffset};
pub use graph::{Graph, Node, Source};
pub use provenance::{ChatSource, Evidence, MAX_MESSAGE};
pub use records::Record;
pub use relations::{Edge, Proof};
pub use retrieval::SearchCache;
pub use search::{ClassPass, Hit, Phase, Recall, Route};
use std::collections::{BTreeMap, BTreeSet};
pub use storage::{
    ReadCache, create, destroy, load, write_existing, write_if_revision, write_one, write_sourced,
};
pub use tagging::{Origin, Tag};

pub use controls::{ActivationRecord, BranchMeta, Decision, Suggestion, WakeRecord};
pub use withdrawal::Plan;
pub fn requires_v4(op: &str) -> bool {
    matches!(
        op,
        "mute" | "unmute" | "pin" | "unpin" | "expire" | "renew" | "confirm" | "derive" | "redact"
    )
}

pub type Time = DateTime<FixedOffset>;
pub type Result<T> = std::result::Result<T, String>;
pub fn timestamp(raw: &str) -> Result<Time> {
    DateTime::parse_from_rfc3339(raw)
        .map_err(|_| "需要带时区的时间，例如 2026-12-21T21:08:00+08:00".into())
}
#[derive(Clone, Debug)]
struct Fact {
    at: Time,
    root: String,
    // Keep the old grouping key to replay existing notebooks. Only ids[1..] are graph nodes.
    ids: [String; 3],
    classes: Vec<String>,
    origin: Origin,
    marks: tagging::Marks,
    discovered: Option<String>,
    labels: [String; 3],
    text: String,
    features: language::Features,
}
impl Fact {
    fn node_ids(&self) -> impl Iterator<Item = String> + '_ {
        self.ids[1..]
            .iter()
            .cloned()
            .chain(self.classes.iter().map(|label| category::id(label)))
    }
}
#[derive(Clone, Debug)]
struct Signal {
    id: String,
    at: Time,
    kind: String,
    a: String,
    b: String,
    proof: String,
    witnesses: [String; 2],
}
#[derive(Default, Debug, Clone)]
pub struct Book {
    facts: BTreeMap<String, Fact>,
    policies: BTreeMap<String, salience::Policy>,
    controls_enabled: bool,
    rules: proof::Rules,
    provenance: provenance::Provenance,
    current: BTreeMap<String, String>,
    family: BTreeMap<String, String>,
    hidden: BTreeSet<String>,
    trash: BTreeMap<String, String>,
    trashed_at: BTreeMap<String, Time>,
    roots: Vec<String>,
    labels: BTreeMap<(String, String), String>,
    // Keep query syntax stable when the last witness for a category leaves the graph.
    known_categories: BTreeSet<String>,
    generated: BTreeSet<String>,
    recent: BTreeMap<String, String>,
    votes: Vec<(String, f64)>,
    mentions: Vec<(Time, String, String)>,
    signals: Vec<Signal>,
    ids: BTreeMap<String, usize>,
    lines: Vec<(String, String)>,
    latest: Option<Time>,
}
impl Book {
    pub fn latest(&self) -> Option<Time> {
        self.latest
    }
    pub fn count(&self) -> usize {
        self.lines.len()
    }
    fn active(&self, id: &str) -> bool {
        self.facts
            .get(id)
            .is_some_and(|f| self.current.get(&f.root).is_some_and(|x| x == id))
    }
    fn witness(&self, node: &str) -> Result<String> {
        self.recent
            .get(node)
            .cloned()
            .ok_or_else(|| format!("找不到当前节点 {node}"))
    }
    fn endpoint(&self, key: &str, replay: bool) -> Result<(String, String)> {
        if key.starts_with('#') {
            let id = self.resolve_number(key, false, replay)?;
            return Ok((self.need_active(id)?.ids[2].clone(), id.to_owned()));
        }
        let witness = self.witness(key)?;
        Ok((self.resolve(key, &witness), witness))
    }
    fn resolve(&self, node: &str, witness: &str) -> String {
        // A v1 topic link only concerned its original branch. Never turn it into
        // a global connection between all facts and all episodes.
        if node.starts_with("t-") {
            self.facts[witness].ids[1].clone()
        } else {
            node.into()
        }
    }
    fn need_active(&self, id: &str) -> Result<&Fact> {
        self.facts
            .get(id)
            .filter(|_| self.active(id))
            .ok_or_else(|| format!("找不到有效原文 {id}，请核对是否已更正或撤下"))
    }
    fn seq(&self, id: &str) -> usize {
        self.ids[id]
    }
    fn ordered(&self) -> Vec<(&String, &Fact)> {
        let mut fs: Vec<_> = self.current.values().map(|k| (k, &self.facts[k])).collect();
        fs.sort_by_cached_key(|(id, _)| self.seq(id));
        fs
    }
    /// Only an explicit, unrestricted version question may use this second index.
    /// Group versions before ranking so old and new wording can point to the same fact.
    pub fn history_match(&self, query: &str) -> Option<&str> {
        self.history_candidate(query).0
    }

    /// Returns an active version and whether semantic matching was degraded.
    /// Only call after an unrestricted retrieval with explicit history intent.
    pub fn history_candidate(&self, query: &str) -> (Option<&str>, bool) {
        if !search::asks_history(query) {
            return (None, false);
        }
        let mut chains = BTreeMap::new();
        for (id, f) in &self.facts {
            if let Some(active) = self.current.get(&f.root)
                && id != active
                && !self.hidden.contains(&f.root)
            {
                let text = chains
                    .entry(active.as_str())
                    .or_insert_with(|| self.facts[active].text.clone());
                text.push('。');
                text.push_str(&f.text);
            }
        }
        let docs: Vec<_> = chains
            .values()
            .map(|text| retrieval::Passage {
                text,
                title: "",
                detail: "",
                excerpt: "",
                prior: None,
                classes: vec![],
            })
            .collect();
        // Never put historic wording in the active corpus or its session cache.
        let (ranks, degraded) = retrieval::rank(query, &docs, &mut SearchCache::default(), false);
        let mut candidates: Vec<_> = chains
            .keys()
            .copied()
            .zip(ranks)
            .filter_map(|(id, r)| r.map(|r| (id, r.score)))
            .collect();
        candidates.sort_by(|a, b| b.1.total_cmp(&a.1));
        // An ambiguous choice would expose the wrong chain as a single history.
        let winner = candidates.first().filter(|top| {
            top.1 >= 0.55
                && candidates
                    .get(1)
                    .is_none_or(|second| top.1 - second.1 >= 0.01)
        });
        (winner.map(|v| v.0), degraded)
    }
    fn visible_root(&self, id: &str) -> Option<&String> {
        self.family
            .get(id)
            .filter(|r| !self.hidden.contains(*r) && self.current.contains_key(*r))
    }
    pub fn history(&self, id: &str) -> Result<Vec<Source>> {
        let root = self
            .visible_root(self.resolve_current(id)?)
            .ok_or("没有可查看的记录")?;
        let mut fs: Vec<_> = self.facts.iter().filter(|(_, f)| &f.root == root).collect();
        fs.sort_by_key(|(k, _)| self.seq(k));
        Ok(fs.into_iter().map(|(k, f)| Source::new(k, f)).collect())
    }
    /// An input event is the unit of deduplication. Reads never call this method.
    pub fn record(&mut self, at: Time, id: &str, op: &[&str]) -> Result<bool> {
        // Resolve explicit message IDs under the writer lock. Persist the existing
        // ordinal syntax so that a node with the same name can never take its place.
        let endpoint = |key: &str| -> Result<String> {
            match key.strip_prefix("id:") {
                Some(id) if id.starts_with('#') => Err("id: 后请填写消息 ID".into()),
                Some(id) => Ok(format!("#{}", self.get(id)?.number)),
                None => Ok(key.to_owned()),
            }
        };
        let mode = tagging::Mode::Write;
        match op {
            ["mention", key] if key.starts_with("id:") => {
                self.apply(at, id, &["mention", &endpoint(key)?], mode, None)
            }
            ["link", a, b, kind, reason] if a.starts_with("id:") || b.starts_with("id:") => self
                .apply(
                    at,
                    id,
                    &["link", &endpoint(a)?, &endpoint(b)?, kind, reason],
                    mode,
                    None,
                ),
            _ => self.apply(at, id, op, mode, None),
        }
    }

    fn apply(
        &mut self,
        at: Time,
        id: &str,
        op: &[&str],
        mode: tagging::Mode<'_>,
        source: Option<ChatSource>,
    ) -> Result<bool> {
        if id.is_empty()
            || id.len() > 80
            || !id
                .chars()
                .all(|c| c.is_alphanumeric() || matches!(c, '-' | '_'))
        {
            return Err("消息 ID 只能包含字母、数字、下划线和短横线，最长 80 字节".into());
        }
        if op
            .iter()
            .any(|v| v.trim().is_empty() || v.len() > 16384 || v.chars().any(char::is_control))
        {
            return Err("字段不可为空、超过 16 KiB 或包含换行、制表符等控制字符".into());
        }
        let line = format!("{}\t{id}\t{}", at.to_rfc3339(), op.join("\t"));
        if let Some(i) = self.ids.get(id) {
            if self.lines[*i].0 == line && self.provenance.by_event.get(id) == source.as_ref() {
                return Ok(false);
            }
            return Err(format!("消息 ID {id} 已被使用，请检查时间、内容或来源"));
        }
        if self.latest.is_some_and(|last| at < last) {
            return Err("时间不可倒退，请按记录时间顺序写入".into());
        }
        if let Some(src) = &source {
            self.check_source(at, op, src)?;
        }
        // Stable references are resolved under the same lock as the write. Replayed
        // commands see exactly the same ordinal table at this position in the file.
        let replay = !matches!(mode, tagging::Mode::Write);
        let mut fields = op.to_vec();
        let resolved;
        if let [
            kind @ ("append" | "revise" | "trash" | "restore" | "vote" | "classify" | "forget"),
            target,
            ..,
        ] = op
            && target.starts_with('#')
        {
            resolved = self
                .resolve_number(target, *kind == "restore", replay)?
                .to_owned();
            fields[1] = &resolved;
        }
        let op = fields.as_slice();
        let manual_path = |group: &str| group.trim().ends_with("记忆") || group.contains("记忆+");
        let automatic = match op {
            ["add", text] | ["append", _, text] => Some(*text),
            ["add", group, _, _, text] if !manual_path(group) => Some(*text),
            ["revise", target, text] if self.need_active(target)?.origin != Origin::Manual => {
                Some(*text)
            }
            ["classify", target, "自动"] => Some(self.need_active(target)?.text.as_str()),
            _ => None,
        };
        let labels_op = matches!(
            op.first(),
            Some(&("add" | "append" | "revise" | "classify"))
        );
        let tagging::Assignment {
            classes,
            origin,
            marks,
            metadata,
        } = mode.prepare(automatic, labels_op)?;
        match op {
            ["append", target, text] => {
                self.supplement(at, id, target, text, (classes, origin, marks))?
            }
            ["trash", target] => self.move_record(target, false, at)?,
            ["restore", target] => self.move_record(target, true, at)?,
            ["add", text] | ["add", _, _, _, text] => {
                let mut classes = classes;
                let labels = if let ["add", group, summary, detail, _] = op {
                    let key = if manual_path(group) {
                        classes = category::parse(group)?;
                        category::SCOPE
                    } else {
                        *group
                    };
                    [key, *summary, *detail].map(|v| v.trim().to_owned())
                } else {
                    let prior = self.ordered();
                    let rows: Vec<_> = prior
                        .iter()
                        .map(|(_, f)| {
                            (
                                f.labels[0].as_str(),
                                f.labels[1].as_str(),
                                f.labels[2].as_str(),
                                f.text.as_str(),
                            )
                        })
                        .collect();
                    language::group_indexed(text, &rows, prior.iter().map(|(_, f)| &f.features))
                };
                if labels
                    .iter()
                    .any(|v| v.trim().is_empty() || v.chars().count() > 80)
                {
                    return Err("标签必须为 1 至 80 字".into());
                }
                let mut parent = String::new();
                let ids = std::array::from_fn(|i| {
                    let key = (parent.clone(), labels[i].clone());
                    let key_id = self.labels.entry(key).or_insert_with(|| {
                        let generated = format!("{}-{id}", ["t", "e", "d"][i]);
                        if op.len() == 2 {
                            self.generated.insert(generated.clone());
                        }
                        generated
                    });
                    parent = key_id.clone();
                    parent.clone()
                });
                self.put(
                    id,
                    Fact {
                        at,
                        root: id.into(),
                        ids,
                        classes,
                        origin,
                        marks,
                        discovered: None,
                        labels,
                        text: (*text).into(),
                        features: language::Features::new(text),
                    },
                );
            }
            ["revise", target, text] => {
                let mut old = self.need_active(target)?.clone();
                if let Some(policy) = self.policies.get_mut(&old.root) {
                    policy.reset_confirmations();
                }
                if let Some(rule) = self.rules.get(*target).cloned() {
                    self.rules.insert(id.into(), rule);
                }
                if old.origin != Origin::Manual {
                    old.discovered = None;
                    old.classes = classes;
                    old.origin = origin;
                    old.marks = marks;
                }
                // Replace a fact without creating a second vote for its old value.
                self.put(
                    id,
                    Fact {
                        at,
                        text: (*text).into(),
                        features: language::Features::new(text),
                        ..old
                    },
                );
            }
            ["redact", token, "--confirm", specs @ ..] => self.withdraw(id, token, specs)?,
            ["derive", key, expression] => self.bind_rule(key, expression)?,
            [action, key, params @ ..] if requires_v4(action) => {
                let root = self.need_active(self.resolve_current(key)?)?.root.clone();
                let mut policy = self.policies.get(&root).cloned().unwrap_or_default();
                policy.update(at, action, params)?;
                self.policies.insert(root, policy);
            }
            ["forget", _] if self.controls_enabled => {
                return Err("v4 请先用 plan 核对撤回范围，再用 redact 确认".into());
            }
            ["forget", target] => {
                let root = self.need_active(target)?.root.clone();
                self.current.remove(&root);
                self.hidden.insert(root);
            }
            ["classify", target, spec] => {
                let mut fact = self.need_active(target)?.clone();
                fact.origin = origin;
                fact.marks = marks;
                let next = if origin == Origin::Manual {
                    category::parse(spec)?
                } else {
                    classes
                };
                fact.discovered = None;
                fact.classes = next;
                self.known_categories.extend(fact.classes.iter().cloned());
                self.facts.insert((*target).into(), fact);
            }
            ["mention", node] => {
                let (node, witness) = self.endpoint(node, replay)?;
                self.mentions.push((at, node, witness));
            }
            ["vote", target, v @ ("+" | "-")] => {
                self.need_active(target)?;
                self.votes
                    .push(((*target).into(), if *v == "+" { 1.0 } else { -1.0 }));
            }
            ["link", a, b, kind @ ("direct" | "hint" | "deny"), reason] => {
                let (a, left) = self.endpoint(a, replay)?;
                let (b, right) = self.endpoint(b, replay)?;
                if a == b || a.split('-').next() != b.split('-').next() {
                    return Err("关联需两个不同的同层节点".into());
                }
                let witnesses = [left, right];
                self.signals.push(Signal {
                    id: id.to_owned(),
                    at,
                    kind: (*kind).into(),
                    a,
                    b,
                    proof: (*reason).into(),
                    witnesses,
                });
            }
            _ => return Err("未知写入操作或参数数量不符，请运行 --help".into()),
        }
        if matches!(op[0], "add" | "append") {
            self.roots.push(id.into());
        }
        if let Some(src) = source {
            self.provenance.insert(id, src);
        }
        self.ids.insert(id.into(), self.lines.len());
        self.lines.push((line, metadata));
        self.latest = Some(at);
        self.controls_enabled |= requires_v4(op[0]);
        if matches!(
            op[0],
            "classify" | "redact" | "forget" | "revise" | "trash" | "restore" | "append"
        ) || (op[0] == "add" && category::role(&self.facts[id].text).is_some())
        {
            self.regroup();
            if let ["classify", target, _] = op {
                // Editing the classification retracts the old judgement. A trip to
                // the bin only suspends its evidence while the source is absent.
                let valid = |source: &str, node: &str| {
                    source != *target || self.facts[*target].node_ids().any(|n| n == node)
                };
                self.signals.retain(|s| {
                    s.kind == "deny"
                        || (valid(&s.witnesses[0], &s.a) && valid(&s.witnesses[1], &s.b))
                });
                self.mentions
                    .retain(|(_, node, witness)| valid(witness, node));
            }
            let mut recent = BTreeMap::new();
            for (k, f) in self.ordered() {
                for n in f.node_ids().chain(std::iter::once(f.ids[0].clone())) {
                    recent.insert(n, k.clone());
                }
            }
            self.recent = recent;
        }
        if matches!(
            op[0],
            "redact" | "forget" | "revise" | "trash" | "restore" | "append"
        ) {
            self.refresh_labels();
        }
        Ok(true)
    }
    fn regroup(&mut self) {
        let mut discovered = category::discovered(self);
        for id in self.current.values() {
            let Some(f) = self.facts.get_mut(id) else {
                continue;
            };
            if let Some(old) = f.discovered.take() {
                f.classes.retain(|c| c != &old);
            }
            if let Some(name) = discovered.remove(id)
                && !f.classes.contains(&name)
            {
                self.known_categories.insert(name.clone());
                f.classes.push(name.clone());
                f.discovered = Some(name);
            }
        }
    }
    // A generated title may itself quote the old fact. Re-anchor it to live text.
    fn refresh_labels(&mut self) {
        let mut labels = BTreeMap::<String, String>::new();
        let mut names = BTreeMap::new();
        // Editing the original should not give its title to a later supplement.
        for version in self.roots.iter().filter_map(|root| self.current.get(root)) {
            let f = &self.facts[version];
            let fresh = std::cell::OnceCell::new();
            let mut parent = String::new();
            for (i, n) in f.ids.iter().enumerate() {
                let name = labels.entry(n.clone()).or_insert_with(|| {
                    let base = if self.generated.contains(n) {
                        fresh.get_or_init(|| language::group(&f.text, &[]))[i].clone()
                    } else {
                        f.labels[i].clone()
                    };
                    let mut name = base.clone();
                    let mut k = 2;
                    while names.contains_key(&(parent.clone(), name.clone())) {
                        name = format!("{base} · {k}");
                        k += 1;
                    }
                    names.insert((parent.clone(), name.clone()), n.clone());
                    name
                });
                parent = n.clone();
                debug_assert!(!name.is_empty());
            }
        }
        for key in self.current.values() {
            if let Some(f) = self.facts.get_mut(key) {
                f.labels = std::array::from_fn(|i| labels[&f.ids[i]].clone());
            }
        }
        self.labels = names;
    }
    fn put(&mut self, id: &str, f: Fact) {
        self.known_categories.extend(f.classes.iter().cloned());
        for node in f.node_ids().chain(std::iter::once(f.ids[0].clone())) {
            self.recent.insert(node, id.into());
        }
        self.current.insert(f.root.clone(), id.into());
        self.family.insert(id.into(), f.root.clone());
        self.facts.insert(id.into(), f);
    }
    /// Restrict current evidence before computing any neighbors. Corrections remain binding.
    pub fn between(&self, now: Time, from: Time, to: Time) -> Result<Graph> {
        if from >= to {
            return Err("截止时间需晚于起始时间".into());
        }
        let mut subset = self.for_query(now)?.into_owned();
        let inside = |time: Time| from <= time && time < to;
        subset.current.retain(|_, id| inside(self.facts[id].at));
        subset.mentions.retain(|(at, _, _)| inside(*at));
        subset.signals.retain(|e| e.kind == "deny" || inside(e.at));
        // Category membership comes from the current book. A time filter limits
        // the evidence returned, just like a day filter, without retraining it.
        subset.refresh_labels();
        Ok(graph::project(&subset, now))
    }
    pub fn graph(&self, now: Time) -> Result<Graph> {
        Ok(graph::project(self.for_query(now)?.as_ref(), now))
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn validation_and_duplicate_writes_are_atomic() {
        let at = timestamp("2026-01-02T10:00:00Z").unwrap();
        let mut b = Book::default();
        assert!(timestamp("2026-02-30").is_err());
        assert!(b.record(at, "s", &["add", "第一条"]).unwrap());
        assert!(!b.record(at, "s", &["add", "第一条"]).unwrap());
        for cmd in [
            &["add", ""][..],
            &["add", "x\ty"],
            &["link", "d-s", "t-s", "direct", "错层"],
            &["forget", "missing"],
            &["vote", "s", "?"],
        ] {
            assert!(b.record(at, "test", cmd).is_err())
        }
        assert!(b.record(at, "s", &["add", "重复编号"]).is_err());
        assert_eq!(b.count(), 1);
    }
}
