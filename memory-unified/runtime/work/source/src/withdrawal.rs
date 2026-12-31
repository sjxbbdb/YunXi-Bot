//! Atomic, logical withdrawal. A plan identifies versions and UTF-8 ranges, never
//! copies a secret into the command log. A proof edge is not a similarity edge.
use crate::{Book, Fact, Result, controls::grounded, graph, language, proof, tagging};
use std::collections::{BTreeMap, BTreeSet};

type Ids = BTreeSet<String>;
#[derive(Debug)]
pub struct Plan {
    pub token: String,
    pub withdraw: Vec<String>,
    pub retain: Vec<(String, usize, usize)>,
}

fn slices(text: &str, start: usize, raw: &str) -> Result<Vec<(usize, usize)>> {
    let mut next = start;
    let mut keep = Vec::new();
    let offset = |s: &str| s.parse::<usize>().map_err(|_| "片段需要字节位置");
    for span in raw.split(',') {
        let (left, right) = span.split_once("..").ok_or("需要起点..终点")?;
        let (a, b) = (offset(left)?, offset(right)?);
        if a < next
            || a >= b
            || b > (start + text.len())
            || text.get(a - start..b - start).is_none()
        {
            return Err("撤回区间越界、重叠、乱序或切断了 UTF-8 字符".into());
        }
        if !text[next - start..a - start].trim().is_empty() {
            keep.push((next, a));
        }
        next = b;
    }
    if !text[next - start..].trim().is_empty() {
        keep.push((next, start + text.len()));
    }
    Ok(keep)
}

fn only_prose_separators(text: &str) -> bool {
    let text = text.trim();
    !text.is_empty()
        && text.chars().all(|c| {
            c.is_whitespace()
                || matches!(
                    c,
                    '。' | '，' | '、' | '；' | '！' | '？' | '.' | ',' | ';' | '!' | '?'
                )
        })
}

impl Book {
    fn excerpt(&self, id: &str) -> (&str, usize) {
        self.provenance.by_event.get(id).map_or_else(
            || (self.facts[id].text.as_str(), 0),
            |src| (src.text.as_str(), src.start),
        )
    }
    /// Locate a unique phrase and include any orphaned boundary punctuation in its preview.
    pub fn locate(&self, key: &str, phrase: &str) -> Result<String> {
        let version = self.get(key)?.version;
        let (text, start) = self.excerpt(version);
        if phrase.trim().is_empty() {
            return Err("请明确要撤回的片段".into());
        }
        let pos = text.find(phrase).ok_or("找不到指定片段")?;
        if text.rfind(phrase) != Some(pos) {
            return Err("多处匹配，请缩小范围".into());
        }
        let (mut a, mut b) = (pos, pos + phrase.len());
        if !only_prose_separators(phrase) {
            // Bind orphaned separators into the new preview's explicit range.
            // Previously stored ranges must still replay with their original fragments and IDs.
            if only_prose_separators(&text[..a]) {
                a = 0;
            }
            let suffix = &text[b..];
            if only_prose_separators(suffix) {
                b = text.len();
            } else if pos == 0
                && !phrase.contains(['。', '！', '？'])
                && let Some(next) = suffix.strip_prefix(['。', '！', '？'])
                && next.trim_start().starts_with(char::is_alphanumeric)
            {
                // A single Chinese sentence ending between an initial sentence and more prose.
                b = text.len() - next.len();
            }
        }
        Ok(format!("{version}@{}..{}", start + a, start + b))
    }

    // A stable comparison of logical snapshots, not an authorization mechanism.
    // Do not use Rust's DefaultHasher: stored plans must replay across restarts.
    fn revision(&self, specs: &[&str], removed: &Ids) -> String {
        let mut state = 0xcbf29ce484222325u64;
        let mut field = |s: &str| {
            for b in s.bytes().chain([0xff]) {
                state = (state ^ u64::from(b)).wrapping_mul(0x100000001b3);
            }
        };
        for (line, tag) in &self.lines {
            field(line);
            field(tag)
        }
        for (id, source) in &self.provenance.by_event {
            field(id);
            field(&source.encode())
        }
        field("specs");
        for s in specs {
            field(s)
        }
        field("removed");
        for id in removed {
            field(id)
        }
        format!("{state:016x}")
    }

    /// This revision compares ledger histories even when their visible rows coincide.
    pub fn snapshot_revision(&self) -> String {
        self.revision(&["desktop-snapshot"], &Ids::new())
    }

    pub fn preview(&self, specs: &[&str]) -> Result<Plan> {
        let mut forced = Ids::new();
        let mut forbid = Ids::new();
        let mut protect = Ids::new();
        let mut retain = Vec::new();
        for spec in specs {
            let (targets, key) = if let Some(k) = spec.strip_prefix('!') {
                (&mut forbid, k)
            } else if let Some(k) = spec.strip_prefix('+') {
                (&mut protect, k)
            } else {
                (&mut forced, *spec)
            };
            let (key, ranges) = match key.split_once('@') {
                Some((k, r)) if key == *spec => (k, Some(r)),
                Some(_) => return Err("保留或推导目标不能附加区间".into()),
                None => (key, None),
            };
            // A whole record in the bin can be retired without first making it visible.
            let id = self
                .resolve_current(key)
                .or_else(|_| self.resolve_number(key, true, false))?;
            let fact = self
                .facts
                .get(id)
                .filter(|f| {
                    self.active(id)
                        || (ranges.is_none() && self.trash.get(&f.root).is_some_and(|v| v == id))
                })
                .ok_or("找不到当前或回收站中的目标版本")?;
            if !targets.insert(id.to_owned()) {
                return Err("同一目标只写一次，多个区间用逗号隔开".into());
            }
            if let Some(r) = ranges {
                let src = self.source(id)?;
                let (text, start) = self.excerpt(id);
                let kept = slices(text, start, r)?;
                // Only an already indexed utterance can be split automatically.
                // Never promote private context in a raw quote to searchable text.
                if !kept.is_empty()
                    && (self.rules.contains_key(id)
                        || src.is_some_and(|s| s.has_support())
                        || (text != fact.text
                            && kept
                                .iter()
                                .any(|(a, b)| !fact.text.contains(&text[a - start..b - start]))))
                {
                    return Err("混合提炼或有依赖的原话须先核对独立保留内容，未改库".into());
                }
                retain.extend(kept.into_iter().map(|(a, b)| (id.to_owned(), a, b)));
            }
        }
        if forced.is_empty() && forbid.is_empty() {
            return Err("未指定撤回目标".into());
        }
        // Include the recycle bin: restoring a premise later must not revive a conclusion.
        let possible: Ids = self
            .current
            .values()
            .chain(self.trash.values())
            .cloned()
            .collect();
        if !forced.is_disjoint(&forbid) {
            return Err("同一记录不能同时按来源和推导结论撤回".into());
        }
        let mut cut = forced.clone();
        if !forbid.is_empty() {
            cut.extend(self.forbidden_cut(&possible, &forced, &forbid, &protect)?);
            cut.extend(forbid);
        }
        let mut roots: Ids = cut.iter().map(|id| self.facts[id].root.clone()).collect();
        self.cascade(&possible, &mut roots);
        let remaining: Ids = possible
            .iter()
            .filter(|id| !roots.contains(&self.facts[*id].root))
            .cloned()
            .collect();
        if !protect.is_subset(&grounded(remaining, &self.rules)) {
            return Err("撤回会影响指定保留的记录，请重新核对".into());
        }
        let withdraw: Ids = possible
            .into_iter()
            .filter(|id| roots.contains(&self.facts[id].root))
            .collect();
        // If two bindings overlap, another selected range may contain withdrawn bytes.
        for (id, a, b) in &retain {
            let Some(src) = self.provenance.by_event.get(id) else {
                continue;
            };
            if self.provenance.by_event.iter().any(|(k, other)| {
                k != id
                    && roots.contains(&self.facts[k].root)
                    && other.session == src.session
                    && other.message == src.message
                    && other.start < *b
                    && *a < other.end()
            }) {
                return Err("保留片段与另一条撤回来源重叠，需核对".into());
            }
        }
        Ok(Plan {
            token: self.revision(specs, &withdraw),
            withdraw: withdraw.into_iter().collect(),
            retain,
        })
    }

    fn forbidden_cut(
        &self,
        possible: &Ids,
        forced: &Ids,
        forbid: &Ids,
        protect: &Ids,
    ) -> Result<Ids> {
        // An unpublished intermediate can still be inferred. Deduction starts at
        // the remaining independent premises and traverses every declared rule.
        let mut pending: Vec<_> = forbid.iter().collect();
        let mut seen = Ids::new();
        while let Some(id) = pending.pop() {
            if !seen.insert(id.clone()) {
                continue;
            }
            if let Some(rule) = self.rules.get(id) {
                pending.extend(rule.iter().flatten());
            } else if self
                .provenance
                .by_event
                .get(id)
                .is_some_and(|s| s.has_support())
            {
                return Err("上下文引用未声明充分依据，请先核对证据组合".into());
            }
        }

        // Each non-withdrawn chain offers all of its historical base versions.
        // A virtual premise represents the cost of withdrawing that chain just once.
        // '@' is outside the event ID alphabet.
        let mut all = self.rules.clone();
        let mut costs = BTreeMap::new();
        let mut protected = protect.clone();
        for id in possible.difference(forced) {
            let chain = format!("@{id}");
            if protect.contains(id) {
                protected.insert(chain.clone());
            }
            let cost = 1 + (graph::importance(&self.facts[id].text) * 1000.).round() as u64;
            costs.insert(chain, cost);
        }
        for (version, fact) in &self.facts {
            if self.rules.contains_key(version) {
                continue;
            }
            if let Some(id) = self
                .current
                .get(&fact.root)
                .or_else(|| self.trash.get(&fact.root))
                && !forced.contains(id)
            {
                all.insert(version.clone(), vec![Ids::from([format!("@{id}")])]);
            }
        }
        let reachable = proof::derive(&costs.keys().cloned().collect(), &all);
        let pending = forbid.intersection(&reachable).cloned().collect::<Ids>();
        if pending.is_empty() {
            return Ok(Ids::new());
        }
        all.retain(|_, clauses| {
            clauses.retain(|c| c.is_subset(&reachable));
            !clauses.is_empty()
        });
        let chosen = proof::choose_cut(&costs, &all, &pending, &protected, &Ids::new())?;
        Ok(chosen.into_iter().map(|id| id[1..].to_owned()).collect())
    }

    fn cascade(&self, possible: &Ids, roots: &mut Ids) {
        let before = grounded(possible.clone(), &self.rules);
        loop {
            let n = roots.len();
            let remaining = possible
                .iter()
                .filter(|id| !roots.contains(&self.facts[*id].root))
                .cloned()
                .collect();
            let known = grounded(remaining, &self.rules);
            for (id, groups) in &self.rules {
                if self.hidden.contains(&self.facts[id].root) {
                    continue;
                }
                // Superseded versions may still appear in history. A version which
                // was already unsupported cannot rely on a now withdrawn premise.
                if (before.contains(id) && !known.contains(id))
                    || (!before.contains(id)
                        && groups
                            .iter()
                            .flatten()
                            .any(|k| roots.contains(&self.facts[k].root)))
                {
                    roots.insert(self.facts[id].root.clone());
                }
            }
            for (id, src) in &self.provenance.by_event {
                if self.hidden.contains(&self.facts[id].root) {
                    continue;
                }
                if src.via.iter().any(|k| roots.contains(&self.facts[k].root)) {
                    roots.insert(self.facts[id].root.clone());
                }
                if roots.contains(&self.facts[id].root) {
                    for other in self.provenance.overlaps(src) {
                        // An old, already hidden full turn must not connect disjoint excerpts.
                        if !self.hidden.contains(&self.facts[other].root) {
                            roots.insert(self.facts[other].root.clone());
                        }
                    }
                }
            }
            if n == roots.len() {
                break;
            }
        }
    }

    pub(super) fn withdraw(&mut self, event: &str, token: &str, specs: &[&str]) -> Result<()> {
        let plan = self.preview(specs)?;
        if plan.token != token {
            return Err("撤回范围或库版本已变化，请重新预览".into());
        }
        // Resolve all fallible work first, including the last fragment ID.
        let mut fragments = Vec::new();
        for (index, (old, a, b)) in plan.retain.into_iter().enumerate() {
            let id = format!("{event}_{}", index + 1);
            if id.len() > 80 || self.ids.contains_key(&id) {
                return Err("保留片段编号冲突或过长".into());
            }
            let (body, start) = self.excerpt(&old);
            let text = body[a - start..b - start].to_owned();
            let src = self.provenance.by_event.get(&old).cloned().map(|mut s| {
                s.start = a;
                s.text = text.clone();
                s
            });
            let tags = tagging::Mode::Write.prepare(Some(&text), true)?;
            let original = &self.facts[&old];
            let mut policy = self
                .policies
                .get(&original.root)
                .cloned()
                .unwrap_or_default();
            policy.reset_confirmations();
            let fact = Fact {
                at: original.at,
                root: id.clone(),
                ids: ["t", "e", "d"].map(|p| format!("{p}-{id}")),
                labels: language::group(&text, &[]),
                classes: tags.classes,
                origin: tags.origin,
                marks: tags.marks,
                discovered: None,
                features: language::Features::new(&text),
                text,
            };
            fragments.push((id, src, fact, policy));
        }
        let roots: Ids = plan
            .withdraw
            .iter()
            .map(|id| self.facts[id].root.clone())
            .collect();
        self.detach(&roots);
        self.hidden.extend(roots);
        for (id, src, fact, policy) in fragments {
            self.generated.extend(fact.ids.iter().cloned());
            self.ids.insert(id.clone(), self.lines.len());
            self.roots.push(id.clone());
            self.policies.insert(id.clone(), policy);
            self.put(&id, fact);
            if let Some(src) = src {
                self.provenance.insert(&id, src);
            }
        }
        Ok(())
    }
}
