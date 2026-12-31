//! Query-time breadth search. No memberships, edges or activity weights are changed.
use super::{Tree, category, retrieval};
use crate::language::normalize;
use std::collections::{BTreeMap, BTreeSet};

#[derive(Debug)]
pub struct ClassPass<'a> {
    pub id: &'a str,
    pub priority: bool,
    pub summaries: Vec<&'a str>,
}
#[derive(Debug, Default)]
pub struct Route<'a> {
    pub classes: Vec<ClassPass<'a>>,
    pub intersection: Vec<&'a str>,
    pub visible: usize,
    pub followed: Option<&'a str>,
    pub examined: usize,
    pub local: Vec<&'a str>,
    pub local_only: bool,
    pub shortlisted: usize,
    pub rescued: usize,
}

pub(super) fn intent(name: &str, query: &str, cues: &[String]) -> u8 {
    if name
        .strip_suffix("记忆")
        .is_some_and(|stem| stem.chars().count() >= 2 && query.contains(stem))
    {
        return 4;
    }
    if cues.iter().any(|c| c == name) {
        return 3;
    }
    let implicit: &[&str] = match name {
        category::RELATION => &["哪位", "谁", "陪着", "交给", "托付"],
        category::WORK => &["要带", "要去", "该做", "还剩", "没做", "要拿"],
        category::EPISODE => &["那回", "那场", "那阵", "那时候", "记不记得"],
        category::FACT => &["几号", "多少", "叫什么", "什么颜色", "在哪", "是什么"],
        "偏好记忆" => &["爱吃", "爱喝", "更爱", "偏爱", "喜欢", "讨厌"],
        "习惯记忆" => &["一般会", "平时", "通常", "老是", "每回", "常用", "总会"],
        "承诺记忆" => &["说好", "约好", "答应", "应下", "揽下"],
        "决策记忆" => &["最后选", "最终定", "定的", "定了", "敲定", "拍板"],
        "技能记忆" => &[
            "做法",
            "方法",
            "办法",
            "怎么做",
            "操作步骤",
            "技巧",
            "怎么处理",
        ],
        "目标记忆" => &["争取", "想实现", "愿望", "努力方向", "想达到"],
        "情绪记忆" => &["担心", "难受", "感觉", "心情", "害怕", "当时的感受", "开心"],
        "边界记忆" => &["允许", "不让", "界线", "底线", "不准", "不能给"],
        _ => &[],
    };
    if implicit.iter().any(|s| query.contains(s)) {
        2
    } else {
        0
    }
}

impl<'a> Tree<'a> {
    pub(super) fn breadth(&self, query: &str, required: &[String]) -> Route<'a> {
        let cues = category::cues(query);
        let mut categories: Vec<_> = self
            .graph
            .nodes
            .values()
            .filter(|n| n.layer == 3 && self.below.contains_key(n.id.as_str()))
            .map(|n| {
                let strength = if required.contains(&n.id) {
                    5
                } else {
                    intent(&n.label, query, &cues)
                };
                (n.id.as_str(), strength)
            })
            .collect();
        categories.sort_by_key(|(id, weight)| (std::cmp::Reverse(*weight), *id));
        let mut route = Route {
            visible: self.visible.len(),
            ..Route::default()
        };
        let mut ranked_classes = Vec::new();
        let mut scored = BTreeMap::new();
        let text = retrieval::content(query);
        let terms = retrieval::terms(&text);
        let chars: BTreeSet<_> = text
            .chars()
            .filter(|c| retrieval::salient(*c))
            .take(64)
            .collect();
        // Search sibling summaries independently inside each visible category.
        // Never read a generated label or excerpt that could quote a hidden child.
        for (id, strength) in categories {
            let priority = strength > 0;
            let mut ranked = Vec::new();
            let mut visited = BTreeSet::new();
            for leaf in &self.below[id] {
                let branch = &self.leaves[leaf];
                let mid = branch.summary.id.as_str();
                if !visited.insert(mid) {
                    continue;
                }
                let score = *scored.entry(mid).or_insert_with(|| {
                    let passage = normalize(&format!(
                        "{} {}",
                        self.label(branch.summary),
                        self.excerpt(branch.summary)
                    ));
                    let matched = terms
                        .iter()
                        .filter(|s| passage.contains(s.as_str()))
                        .count();
                    let letters = chars.iter().filter(|&&c| passage.contains(c)).count();
                    if matched == 0 && letters < 2 && !passage.contains(text.trim()) {
                        return 0;
                    }
                    matched * 4 + letters
                });
                if score > 0 {
                    ranked.push((mid, score));
                }
            }
            ranked.sort_unstable_by_key(|(mid, n)| (std::cmp::Reverse(*n), *mid));
            ranked_classes.push((id, priority, ranked));
        }
        // A colloquial question can name an event without saying what type
        // of memory it is. Let the most distinctive summaries nominate up to
        // two additional roots, without treating generic character overlap as intent.
        let mut suggestions: Vec<_> = ranked_classes
            .iter()
            .filter_map(|(id, priority, ranked)| {
                let &(_, score) = ranked.first()?;
                (!priority && score >= 10).then_some((*id, score))
            })
            .collect();
        suggestions.sort_by_key(|&(_, score)| std::cmp::Reverse(score));
        let best = ranked_classes
            .iter()
            .filter_map(|(_, _, ranked)| ranked.first().map(|p| p.1))
            .max()
            .unwrap_or(0);
        let promoted: Vec<_> = suggestions
            .into_iter()
            .take(2)
            .filter(|(_, score)| score * 4 >= best * 3)
            .map(|(id, _)| id)
            .collect();
        ranked_classes.sort_by_key(|(id, priority, _)| {
            if *priority {
                0
            } else {
                1 + promoted.iter().position(|c| c == id).unwrap_or(2)
            }
        });
        let mut votes = BTreeMap::new();
        for (index, (id, explicit, ranked)) in ranked_classes.into_iter().enumerate() {
            let priority = explicit || promoted.contains(&id);
            let limit = if priority && index == 0 {
                16
            } else if priority {
                12
            } else {
                6
            };
            let summaries: Vec<_> = ranked.into_iter().take(limit).map(|(mid, _)| mid).collect();
            if priority {
                for &mid in &summaries {
                    *votes.entry(mid).or_insert(0) += 1;
                }
            }
            route.classes.push(ClassPass {
                id,
                priority,
                summaries,
            });
        }
        route.intersection = votes
            .into_iter()
            .filter(|(_, n)| *n >= 2)
            .map(|(id, _)| id)
            .collect();
        route
    }
}

impl Route<'_> {
    // Shared summaries can contain two separately classified records. Boost
    // the common source more, but never assign it a sibling's categories.
    pub(super) fn prior(&self, mid: &str, classes: &[String]) -> retrieval::Prior {
        let mut nominated = false;
        let mut joint = 0;
        for pass in &self.classes {
            if !classes.iter().any(|s| s == pass.id) {
                continue;
            }
            if pass.summaries.contains(&mid) {
                nominated = true;
                joint += usize::from(pass.priority);
            }
        }
        let shared = joint > 0 && self.intersection.binary_search(&mid).is_ok();
        let bonus = if joint >= 2 {
            1.0
        } else if shared {
            0.6
        } else {
            0.
        };
        retrieval::Prior {
            nominated,
            weight: bonus,
            shared,
        }
    }
}
