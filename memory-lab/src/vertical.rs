//! Follow only the source edges in the already filtered tree. A summary
//! nominates an event; each proposed answer still needs its own witness.
use super::{Hit, Phase, Route, Source, Tree, category, retrieval, routing};
use crate::language::normalize;
use std::collections::{BTreeMap, BTreeSet};

struct Clue {
    letters: BTreeSet<char>,
    terms: BTreeSet<String>,
    classes: BTreeSet<String>,
}

impl Clue {
    fn new(q: &str, tree: &Tree<'_>, plan: &Route<'_>) -> Self {
        let text = retrieval::content(q);
        let cues = category::cues(&text);
        let classes = plan
            .classes
            .iter()
            .filter(|c| routing::intent(&tree.graph.nodes[c.id].label, q, &cues) > 0)
            .map(|c| c.id.to_string())
            .collect();
        Self {
            letters: text
                .chars()
                .filter(|&c| retrieval::salient(c))
                .take(64)
                .collect(),
            terms: retrieval::terms(&text).into_iter().take(64).collect(),
            classes,
        }
    }
    fn overlap(&self, text: &str) -> usize {
        self.letters.iter().filter(|&&c| text.contains(c)).count()
            + 2 * self
                .terms
                .iter()
                .filter(|w| text.contains(w.as_str()))
                .take(4)
                .count()
    }
    // Knowing that a passage is a fact does not specify which attribute
    // is requested. Only a narrower intent can stand in for missing words.
    fn specific_role(&self, s: &Source) -> bool {
        s.categories.iter().any(|k| {
            self.classes.contains(k)
                && !matches!(
                    k.as_str(),
                    "c-fact" | "c-relation" | "c-episode" | "c-working"
                )
        })
    }
    fn supports(&self, s: &Source) -> bool {
        s.categories.iter().any(|k| self.classes.contains(k))
    }
}

// Never resolve an ambiguous question by the order in the ledger.
fn unique_best(options: impl Iterator<Item = (usize, usize)>) -> Option<usize> {
    let mut best = None;
    let mut winner = None;
    for (score, index) in options {
        if Some(score) > best {
            best = Some(score);
            winner = Some(index);
        } else if Some(score) == best {
            winner = None;
        }
    }
    winner
}

fn parts(q: &str) -> Vec<&str> {
    let question = |s: &str| {
        s.contains(['哪', '什', '几', '谁', '怎']) || s.contains("多少") || s.contains("多久")
    };
    let mut out = Vec::new();
    let mut start = 0;
    for (i, c) in q.char_indices() {
        if "，,、；;？?".contains(c) && question(&q[start..i]) {
            out.push(&q[start..i]);
            start = i + c.len_utf8();
        }
    }
    if question(&q[start..]) {
        out.push(&q[start..]);
    }
    if (2..=3).contains(&out.len()) {
        out
    } else {
        vec![q]
    }
}

impl<'a> Tree<'a> {
    pub(super) fn follow(&self, query: &str, plan: &mut Route<'a>) -> Vec<Hit<'a>> {
        // Preserve the stricter identifier and first-occurrence checks in rank().
        if query.chars().count() <= 4
            || query.contains("第一次")
            || query.contains("第一回")
            || !retrieval::identifiers(query).is_empty()
        {
            return vec![];
        }
        let clue = Clue::new(query, self, plan);
        let mut nominations = BTreeMap::new();
        for pass in &plan.classes {
            for (i, &mid) in pass.summaries.iter().enumerate() {
                let slot = nominations.entry(mid).or_insert((0usize, usize::MAX));
                slot.0 += usize::from(pass.priority);
                slot.1 = slot.1.min(i);
            }
        }
        // Compare events on their visible summary and title before opening any
        // branch. Repeated votes do not turn a shared heading into new evidence.
        let mut events = Vec::new();
        for (mid, (votes, pos)) in nominations {
            let node = &self.graph.nodes[mid];
            let label = self.label(node);
            let named = label.chars().count() >= 3
                && query.contains(label)
                && !self.masked_labels.contains(mid);
            if !named
                && votes < 2
                && self.below[mid].len() == 1
                && self.below[mid]
                    .iter()
                    .all(|id| self.leaves[id].sources.len() == 1)
            {
                continue;
            }
            let heading = clue.overlap(&normalize(label));
            let coverage = clue.overlap(&normalize(&format!("{} {}", label, self.excerpt(node))));
            if !named && (coverage < 2 || (votes == 0 && heading < 2)) {
                continue;
            }
            let score = coverage + heading.min(4) + votes.min(2);
            events.push((named, score, std::cmp::Reverse(pos), mid));
        }
        events.sort_by(|a, b| b.cmp(a));
        let questions = parts(query);
        let needs: Vec<_> = if questions.len() == 1 {
            vec![]
        } else {
            questions.iter().map(|p| Clue::new(p, self, plan)).collect()
        };
        let needs = if needs.is_empty() {
            std::slice::from_ref(&clue)
        } else {
            &needs[..]
        };
        let unique_name = events.iter().filter(|e| e.0).count() == 1;
        // A category may select an event on the strength of a word shared
        // only by its title. Try another branch if the sources do not back it.
        for (named, _, _, mid) in events.into_iter().take(3) {
            let label = self.label(&self.graph.nodes[mid]);
            let heading = clue.overlap(&normalize(label));
            let explicit = named && unique_name;
            let hits = self.read_event(mid, &clue, needs, plan, explicit);
            if !hits.is_empty() {
                plan.followed = Some(mid);
                // Two distinct, complementary answers can close the search.
                // A request about a link or an earlier version still needs its
                // separate evidence pass, even if the topic was named.
                let anchored = explicit
                    || (!self.graph.nodes[mid].generated
                        && (heading >= 2 || heading > 0 && plan.intersection.contains(&mid)));
                let distinct = needs.len() == plan.local.len() && needs.len() == hits.len();
                let specific = needs.iter().zip(&hits).all(|(need, h)| {
                    need.supports(h.sources[0]) || need.overlap(&normalize(&h.sources[0].text)) >= 3
                });
                plan.local_only = anchored
                    && distinct
                    && specific
                    && (needs.len() > 1 || explicit && clue.specific_role(hits[0].sources[0]))
                    && !super::asks_relation(query)
                    && !super::asks_history(query);
                return hits;
            }
        }
        vec![]
    }

    pub(super) fn preferred(
        &self,
        query: &str,
        plan: &Route<'a>,
        global: &[Hit<'a>],
        local: &[Hit<'a>],
    ) -> Option<&'a str> {
        let first = local.first()?;
        let current = global.first()?;
        if self.graph.nodes[first.path[1]].generated
            || global.iter().any(|h| h.id == first.id)
            || parts(query).len() != 1
        {
            return None;
        }
        let clue = Clue::new(query, self, plan);
        (clue.specific_role(first.sources[0])
            && !clue.specific_role(current.sources[0])
            && clue.overlap(&normalize(self.label(&self.graph.nodes[first.path[1]]))) > 0)
            .then_some(first.id)
    }

    fn read_event(
        &self,
        mid: &'a str,
        clue: &Clue,
        needs: &[Clue],
        plan: &mut Route<'a>,
        named: bool,
    ) -> Vec<Hit<'a>> {
        let mut rows = Vec::new();
        for &leaf in &self.below[mid] {
            for &source in &self.leaves[leaf].sources {
                rows.push((leaf, source, normalize(&source.text)));
            }
        }
        plan.examined += rows.len();
        let mut picks = Vec::new();
        for need in needs {
            // In a named event a unique answer type can be more specific
            // than the title, which may occur in a different source.
            if named && needs.len() == 1 {
                let mut by_role = rows
                    .iter()
                    .enumerate()
                    .filter(|(_, (_, s, _))| need.specific_role(s));
                if let Some((i, _)) = by_role.next()
                    && by_role.next().is_none()
                {
                    picks.push(i);
                    continue;
                }
            }
            let ranked = rows
                .iter()
                .enumerate()
                .filter_map(|(i, (_, source, body))| {
                    let overlap = need.overlap(body);
                    let class = need.supports(source);
                    (overlap >= 2 || class && overlap > 0)
                        .then_some((overlap + usize::from(class) * 3, i))
                });
            // When two source passages share the same literal clue, retain
            // both for inspection. A broad tie is not a specific answer.
            if needs.len() == 1
                && let Some(top) = ranked.clone().map(|(score, _)| score).max()
            {
                let tied: Vec<_> = ranked
                    .clone()
                    .filter(|(score, _)| *score == top)
                    .take(3)
                    .map(|(_, i)| i)
                    .collect();
                if tied.len() == 2
                    && need
                        .terms
                        .iter()
                        .any(|term| tied.iter().all(|&i| rows[i].2.contains(term)))
                {
                    picks.extend(tied);
                    break;
                }
            }
            let chosen = if let Some(i) = unique_best(ranked) {
                Some(i)
            } else if needs.len() > 1 {
                // A short answer may omit the very words used to ask
                // about it. Break a role tie only with event-specific text.
                let matching = rows
                    .iter()
                    .enumerate()
                    .filter(|(i, (_, s, _))| !picks.contains(i) && need.specific_role(s))
                    .map(|(i, (_, _, body))| (clue.overlap(body), i));
                unique_best(matching)
            } else {
                None
            };
            if let Some(i) = chosen {
                picks.push(i);
            }
        }
        // A matching purpose alone cannot establish which event the user meant.
        if !named && !picks.iter().any(|&i| clue.overlap(&rows[i].2) >= 2) {
            return vec![];
        }

        if needs.len() == 1 && !named {
            // A sibling often names the object while a different message holds
            // the requested habit, preference, decision, etc.
            let mut by_role = rows
                .iter()
                .enumerate()
                .filter(|(_, (_, s, body))| clue.supports(s) && clue.overlap(body) > 0);
            if let Some((i, _)) = by_role.next()
                && by_role.next().is_none()
            {
                picks.insert(0, i);
            }
        }
        let mut result = Vec::<Hit<'a>>::new();
        for i in picks {
            let (leaf, s, _) = &rows[i];
            if plan.local.contains(&s.id.as_str()) {
                continue;
            }
            let branch = &self.leaves[leaf];
            let Some(root) = plan
                .classes
                .iter()
                .find(|c| branch.classes.contains(c.id) && s.categories.iter().any(|k| k == c.id))
            else {
                continue;
            };
            plan.local.push(&s.id);
            if let Some(existing) = result.iter_mut().find(|h| h.id == *leaf) {
                existing.sources.push(s);
            } else {
                result.push(Hit {
                    id: leaf,
                    sources: vec![s],
                    path: vec![root.id, mid, leaf],
                    phase: Phase::Original,
                    // A local candidate alone must not start another graph hop.
                    score: 0.55,
                    reason: format!(
                        "沿概括回查，需核对 · {} → {} → {}",
                        self.graph.nodes[root.id].label,
                        self.label(branch.summary),
                        self.label(branch.detail)
                    ),
                });
            }
        }
        result
    }
}

// Preserve the direct evidence budget. A low global rank must not discard
// an already identified answer to one part of a question.
pub(super) fn reserve<'a>(
    hits: &mut Vec<Hit<'a>>,
    direct: Vec<Hit<'a>>,
    limit: usize,
    preferred: Option<&str>,
) {
    let mut kept = Vec::new();
    for mut pick in direct.into_iter().take(limit) {
        if let Some(pos) = hits.iter().position(|h| h.id == pick.id) {
            let old = &mut hits[pos];
            old.sources.retain(|s| !pick.sources.contains(s));
            pick.sources.append(&mut old.sources);
            old.sources = pick.sources;
            kept.push(old.id);
            continue;
        }
        if hits.len() == limit {
            let Some(i) = hits
                .iter()
                .rposition(|h| !kept.contains(&h.id) && h.score < 0.95)
            else {
                continue;
            };
            hits.remove(i);
        }
        kept.push(pick.id);
        if Some(pick.id) == preferred && hits.first().is_some_and(|h| h.score < 0.95) {
            hits.insert(0, pick);
        } else {
            hits.push(pick);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_tie_is_not_a_unique_recollection() {
        assert_eq!(unique_best([(3, 5), (3, 6)].into_iter()), None);
        assert_eq!(unique_best([(3, 6), (3, 5), (4, 7)].into_iter()), Some(7));
    }

    #[test]
    fn keep_context_attached_to_the_first_question_and_bound_work() {
        assert_eq!(
            parts("去试车的时候，我带了什么，谁坐后排？"),
            ["去试车的时候，我带了什么", "谁坐后排"]
        );
        assert_eq!(parts("去哪，谁来，做什么，多少钱？").len(), 1);
    }
}
