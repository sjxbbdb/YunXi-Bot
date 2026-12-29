use crate::Result;
use std::collections::{BTreeMap, BTreeSet};

pub(crate) type Rules = BTreeMap<String, Vec<BTreeSet<String>>>;

pub(crate) fn parse(expression: &str) -> Result<Vec<BTreeSet<String>>> {
    let mut clauses = BTreeSet::new();
    let mut ordered = Vec::new();
    for alternative in expression.split('|') {
        let mut clause = BTreeSet::new();
        for id in alternative.split('+') {
            // Use the same version ID grammar as Book::apply, including the byte limit.
            if id.is_empty()
                || id.len() > 80
                || !id
                    .chars()
                    .all(|c| c.is_alphanumeric() || matches!(c, '-' | '_'))
            {
                return Err("依据必须是有效的版本 ID".into());
            }
            if !clause.insert(id.to_owned()) {
                return Err("同一组依据中存在重复版本".into());
            }
        }
        if !clauses.insert(clause.clone()) {
            return Err("存在重复的依据组".into());
        }
        ordered.push(clause);
    }
    Ok(ordered)
}

// Each known premise activates its outgoing clauses once, so an unanchored cycle
// contributes nothing and a long chain does not require recursive calls.
struct ProofGraph<'a> {
    clauses: Vec<(&'a str, usize)>,
    dependents: BTreeMap<&'a str, Vec<usize>>,
}

impl<'a> ProofGraph<'a> {
    fn new(rules: impl Iterator<Item = (&'a String, &'a Vec<BTreeSet<String>>)>) -> Self {
        let mut graph = Self {
            clauses: Vec::new(),
            dependents: BTreeMap::new(),
        };
        for (target, alternatives) in rules {
            for clause in alternatives {
                if clause.is_empty() {
                    continue;
                }
                let index = graph.clauses.len();
                graph.clauses.push((target, clause.len()));
                for premise in clause {
                    graph.dependents.entry(premise).or_default().push(index);
                }
            }
        }
        graph
    }

    fn closure(&self, active: impl Iterator<Item = &'a str>) -> BTreeSet<&'a str> {
        let mut remaining: Vec<_> = self.clauses.iter().map(|&(_, count)| count).collect();
        let mut known: BTreeSet<_> = active.collect();
        let mut pending: Vec<_> = known.iter().copied().collect();
        while let Some(premise) = pending.pop() {
            if let Some(clauses) = self.dependents.get(premise) {
                for &index in clauses {
                    remaining[index] -= 1;
                    let (target, _) = self.clauses[index];
                    if remaining[index] == 0 && known.insert(target) {
                        pending.push(target);
                    }
                }
            }
        }
        known
    }
}

pub(crate) fn derive(active: &BTreeSet<String>, rules: &Rules) -> BTreeSet<String> {
    ProofGraph::new(rules.iter())
        .closure(active.iter().map(String::as_str))
        .into_iter()
        .map(str::to_owned)
        .collect()
}

fn ancestors<'a>(targets: &'a BTreeSet<String>, rules: &'a Rules) -> BTreeSet<&'a str> {
    let mut seen: BTreeSet<_> = targets.iter().map(String::as_str).collect();
    let mut pending: Vec<_> = seen.iter().copied().collect();
    while let Some(target) = pending.pop() {
        if let Some(clauses) = rules.get(target) {
            for premise in clauses.iter().flatten().map(String::as_str) {
                if seen.insert(premise) {
                    pending.push(premise);
                }
            }
        }
    }
    seen
}

pub(crate) fn choose_cut(
    costs: &BTreeMap<String, u64>,
    rules: &Rules,
    forbid: &BTreeSet<String>,
    protect: &BTreeSet<String>,
    remove: &BTreeSet<String>,
) -> Result<BTreeSet<String>> {
    let declared = |id: &String| costs.contains_key(id) || rules.contains_key(id);
    if (forbid.is_empty() && remove.is_empty())
        || !forbid.iter().all(declared)
        || !remove.iter().all(|id| costs.contains_key(id))
        || costs.values().any(|&cost| cost == 0)
        || rules.iter().any(|(target, clauses)| {
            costs.contains_key(target)
                || clauses.is_empty()
                || clauses
                    .iter()
                    .any(|clause| clause.is_empty() || !clause.iter().all(declared))
        })
    {
        return Err("撤回范围、依据或代价不完整".into());
    }
    if !protect.iter().all(declared) {
        return Err("要求保留的内容没有依据".into());
    }
    if !protect.is_disjoint(forbid) || !protect.is_disjoint(remove) {
        return Err("保留与撤回要求冲突".into());
    }

    let mut relevant = ancestors(forbid, rules);
    let candidates: Vec<_> = relevant
        .iter()
        .copied()
        .filter(|&id| costs.contains_key(id) && !remove.contains(id) && !protect.contains(id))
        .collect();
    if candidates.len() > 12 {
        return Err("可选撤回依据超过 12 个，需缩小范围".into());
    }
    let candidate_bits: BTreeMap<_, _> = candidates
        .iter()
        .enumerate()
        .map(|(i, &id)| (id, 1usize << i))
        .collect();
    relevant.extend(ancestors(protect, rules));
    let graph = ProofGraph::new(relevant.iter().filter_map(|&id| rules.get_key_value(id)));
    let premises: Vec<_> = relevant
        .into_iter()
        .filter(|&id| costs.contains_key(id))
        .collect();
    let initially_known = graph.closure(premises.iter().copied());
    if !protect
        .iter()
        .all(|id| initially_known.contains(id.as_str()))
    {
        return Err("要求保留的内容没有依据".into());
    }
    let retained: Vec<_> = premises
        .into_iter()
        .filter(|&id| !remove.contains(id))
        .map(|id| (id, candidate_bits.get(id).copied().unwrap_or(0)))
        .collect();

    let mut best = None;
    let mut tied = false;
    for mask in 0..1usize << candidates.len() {
        // Forced removals are common to every plan; twelve u64 costs fit in u128.
        let score: u128 = candidates
            .iter()
            .enumerate()
            .filter(|(i, _)| mask & (1 << i) != 0)
            .map(|(_, &id)| u128::from(costs[id]))
            .sum();
        if best.is_some_and(|(best_score, _)| score > best_score) {
            continue;
        }
        let known = graph.closure(
            retained
                .iter()
                .filter_map(|&(id, bit)| (mask & bit == 0).then_some(id)),
        );
        if forbid.iter().any(|id| known.contains(id.as_str()))
            || !protect.iter().all(|id| known.contains(id.as_str()))
        {
            continue;
        }
        tied = best.is_some_and(|(best_score, _)| best_score == score);
        best = Some((score, mask));
        if score == 0 {
            break;
        }
    }
    let (_, mask) = best.ok_or("保留与撤回要求冲突")?;
    if tied {
        return Err("存在代价并列的撤回方案".into());
    }
    let mut lost = remove.clone();
    lost.extend(
        candidates
            .into_iter()
            .enumerate()
            .filter(|(i, _)| mask & (1 << i) != 0)
            .map(|(_, id)| id.to_owned()),
    );
    Ok(lost)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ids(values: &[&str]) -> BTreeSet<String> {
        values.iter().copied().map(str::to_owned).collect()
    }

    fn rules(values: &[(&str, &str)]) -> Rules {
        values
            .iter()
            .map(|&(id, expression)| (id.to_owned(), parse(expression).unwrap()))
            .collect()
    }

    #[test]
    fn parses_alternatives_and_rejects_invalid_or_duplicate_ids() {
        assert_eq!(
            parse("甲-1+_b|c").unwrap(),
            [ids(&["_b", "甲-1"]), ids(&["c"])]
        );
        for expression in [
            "", "a+", "|a", "a||b", "a++b", "a+a", "a+b|b+a", "a|a", "a+ b", "#1", "a\n",
        ] {
            assert!(parse(expression).is_err(), "{expression:?}");
        }
        assert!(parse(&"a".repeat(80)).is_ok());
        assert!(parse(&"a".repeat(81)).is_err());
    }

    #[test]
    fn only_anchored_cycles_and_complete_clauses_derive() {
        let rules = rules(&[("x", "y|a+b"), ("y", "x"), ("z", "y+c")]);
        assert_eq!(derive(&ids(&[]), &rules), ids(&[]));
        assert_eq!(derive(&ids(&["a", "c"]), &rules), ids(&["a", "c"]));
        assert_eq!(
            derive(&ids(&["a", "b", "c"]), &rules),
            ids(&["a", "b", "c", "x", "y", "z"])
        );
        let empty = [("empty".to_owned(), vec![ids(&[])])].into();
        assert_eq!(derive(&ids(&[]), &empty), ids(&[]));
    }

    #[test]
    fn cuts_every_route_at_the_unique_lowest_cost_and_preserves_protected_routes() {
        let costs = [
            ("comparison".into(), 2),
            ("amount".into(), 3),
            ("other".into(), 3),
            ("copy".into(), 1),
            ("safe".into(), 1),
        ]
        .into();
        let rules = rules(&[
            ("computed", "comparison+amount|comparison+other"),
            ("budget", "computed|copy"),
            ("keep", "safe|copy"),
        ]);
        assert_eq!(
            choose_cut(
                &costs,
                &rules,
                &ids(&["budget"]),
                &ids(&["keep"]),
                &ids(&[])
            ),
            Ok(ids(&["comparison", "copy"]))
        );
        assert_eq!(
            choose_cut(&costs, &rules, &ids(&[]), &ids(&["keep"]), &ids(&["copy"])),
            Ok(ids(&["copy"]))
        );
    }

    #[test]
    fn rejects_missing_evidence_conflicts_and_ties_without_exposing_ids() {
        let empty = ids(&[]);
        let costs = [("aa".to_owned(), 1), ("bb".to_owned(), 1)].into();
        let tied = rules(&[("conclusion", "aa+bb")]);
        let forbidden = ids(&["conclusion"]);
        let tie = choose_cut(&costs, &tied, &forbidden, &empty, &empty).unwrap_err();
        assert!(tie.contains("并列"));
        let conflict =
            choose_cut(&costs, &tied, &forbidden, &ids(&["aa", "bb"]), &empty).unwrap_err();
        assert!(conflict.contains("冲突"));
        for invalid_rules in [
            rules(&[("conclusion", "aa+secret")]),
            [("conclusion".into(), vec![empty.clone()])].into(),
            [("conclusion".into(), vec![])].into(),
        ] {
            let error = choose_cut(&costs, &invalid_rules, &forbidden, &empty, &empty).unwrap_err();
            assert!(!error.contains("secret") && !error.contains("conclusion"));
        }
        assert!(choose_cut(&costs, &tied, &ids(&["unknown"]), &empty, &empty).is_err());
        assert!(choose_cut(&costs, &tied, &empty, &empty, &forbidden).is_err());
        assert!(choose_cut(&costs, &tied, &empty, &empty, &empty).is_err());
        assert!(choose_cut(&costs, &tied, &forbidden, &ids(&["unknown"]), &empty).is_err());
        assert!(choose_cut(&costs, &tied, &empty, &ids(&["aa"]), &ids(&["aa"])).is_err());
        let zero = [("zero".into(), 0)].into();
        assert!(choose_cut(&zero, &Rules::new(), &ids(&["zero"]), &empty, &empty).is_err());
    }

    #[test]
    fn bounds_only_free_forbidden_ancestors_and_compares_costs_without_overflow() {
        let costs: BTreeMap<_, _> = (0..20).map(|i| (format!("v{i}"), u64::MAX)).collect();
        let empty = ids(&[]);
        let relevant = (0..13).map(|i| format!("v{i}")).collect::<BTreeSet<_>>();
        let rules = [("conclusion".to_owned(), vec![relevant])].into();
        let forbidden = ids(&["conclusion"]);
        assert!(
            choose_cut(&costs, &rules, &forbidden, &empty, &empty)
                .unwrap_err()
                .contains("12")
        );
        assert_eq!(
            choose_cut(&costs, &rules, &forbidden, &empty, &ids(&["v0", "v19"])),
            Ok(ids(&["v0", "v19"]))
        );
        let alternatives = [("conclusion".to_owned(), vec![ids(&["v0"]), ids(&["v1"])])].into();
        assert_eq!(
            choose_cut(&costs, &alternatives, &forbidden, &empty, &empty),
            Ok(ids(&["v0", "v1"]))
        );
    }

    #[test]
    fn follows_long_proof_chains_without_recursion() {
        let costs = [("v0".into(), 1)].into();
        let rules: Rules = (1..=5000)
            .map(|i| (format!("v{i}"), vec![[format!("v{}", i - 1)].into()]))
            .collect();
        assert_eq!(derive(&ids(&["v0"]), &rules).len(), 5001);
        assert_eq!(
            choose_cut(&costs, &rules, &ids(&["v5000"]), &ids(&[]), &ids(&[])),
            Ok(ids(&["v0"]))
        );
    }
}
