//! A stable notebook number follows a piece of evidence through all its versions.
use crate::{Book, Fact, Result, Time};
#[derive(Debug)]
pub struct Record<'a> {
    pub number: usize,
    pub version: &'a str,
    pub text: &'a str,
    pub at: Time,
    pub summary: &'a str,
    pub detail: &'a str,
    pub categories: &'a [String],
}

impl Book {
    fn entry<'a>(&'a self, index: usize, version: &'a str) -> Record<'a> {
        let f = &self.facts[version];
        Record {
            number: index + 1,
            version,
            text: &f.text,
            at: f.at,
            summary: &f.ids[1],
            detail: &f.ids[2],
            categories: &f.classes,
        }
    }
    pub fn entries(&self, deleted: bool) -> Vec<Record<'_>> {
        let index = if deleted { &self.trash } else { &self.current };
        self.roots
            .iter()
            .enumerate()
            .filter_map(|(i, root)| Some(self.entry(i, index.get(root)?)))
            .collect()
    }
    /// The recycle-bin date comes from the successful move, independently of the note date.
    pub fn trashed_at(&self, version: &str) -> Option<Time> {
        self.trashed_at.get(version).copied()
    }
    pub fn get(&self, key: &str) -> Result<Record<'_>> {
        let id = self.resolve_current(key)?;
        let fact = self.need_active(id)?;
        // Roots stay in event order across corrections, deletions and restores.
        // A withdrawal may retain multiple roots in a single event.
        let seq = self.seq(&fact.root);
        let start = self.roots.partition_point(|root| self.seq(root) < seq);
        let i = start
            + self.roots[start..]
                .iter()
                .take_while(|root| self.seq(root) == seq)
                .position(|root| *root == fact.root)
                .ok_or("找不到记录编号")?;
        Ok(self.entry(i, &self.current[&fact.root]))
    }
    pub(crate) fn resolve_current<'a>(&'a self, key: &'a str) -> Result<&'a str> {
        if key.starts_with('#') {
            self.resolve_number(key, false, false)
        } else {
            Ok(key)
        }
    }
    pub(crate) fn resolve_number(&self, key: &str, deleted: bool, replay: bool) -> Result<&str> {
        let number = key.strip_prefix('#').ok_or("库内编号缺少 #")?;
        // Earlier releases accepted a leading plus through usize parsing.
        // Keep those ledgers readable without accepting new ambiguous targets.
        if !replay && !number.bytes().all(|c| c.is_ascii_digit()) {
            return Err("库内编号请使用 # 加正整数".into());
        }
        let index = if deleted { &self.trash } else { &self.current };
        number
            .parse::<usize>()
            .ok()
            .and_then(|n| n.checked_sub(1))
            .and_then(|i| self.roots.get(i))
            .and_then(|root| index.get(root))
            .map(String::as_str)
            .ok_or_else(|| {
                format!(
                    "{}中没有编号 {key}",
                    if deleted { "回收站" } else { "当前库" }
                )
            })
    }

    /// Supplementary evidence shares a summary, not a revision chain.
    pub(crate) fn supplement(
        &mut self,
        at: Time,
        id: &str,
        target: &str,
        text: &str,
        tags: (Vec<String>, crate::Origin, crate::tagging::Marks),
    ) -> Result<()> {
        let parent = self.need_active(target)?;
        let (classes, origin, marks) = tags;
        let mut labels = parent.labels.clone();
        let mut ids = parent.ids.clone();
        labels[2] = crate::language::group(text, &[])[2].clone();
        ids[2] = format!("d-{id}");
        self.generated.insert(ids[2].clone());
        self.put(
            id,
            Fact {
                at,
                root: id.into(),
                ids,
                labels,
                classes,
                origin,
                marks,
                discovered: None,
                text: text.into(),
                features: crate::language::Features::new(text),
            },
        );
        Ok(())
    }
    pub(crate) fn move_record(&mut self, target: &str, restore: bool, at: Time) -> Result<()> {
        let root = self.family.get(target).ok_or("找不到该消息")?;
        let (from, to) = if restore {
            (&mut self.trash, &mut self.current)
        } else {
            (&mut self.current, &mut self.trash)
        };
        if from.get(root).is_none_or(|live| live != target) || to.contains_key(root) {
            return Err("记录状态或版本已变，请重新查看列表或回收站".into());
        }
        from.remove(root);
        to.insert(root.clone(), target.into());
        if restore {
            self.trashed_at.remove(target);
        } else {
            self.trashed_at.insert(target.into(), at);
        }
        Ok(())
    }
    pub(crate) fn supports_node(&self, source: &str, node: &str) -> bool {
        self.active(source) && self.facts[source].node_ids().any(|k| k == node)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn numbers_are_not_reused_and_message_versions_stay_strict() {
        let mut b = Book::default();
        let at = crate::timestamp("2026-01-01T00:00:00Z").unwrap();
        b.record(at, "a", &["add", "第一句"]).unwrap();
        b.record(at, "b", &["revise", "#1", "更正第一句"]).unwrap();
        assert!(b.record(at, "stale", &["trash", "a"]).is_err());
        assert!(b.record(at, "zero", &["trash", "#0"]).is_err());
        b.record(at, "c", &["trash", "#1"]).unwrap();
        b.record(at, "d", &["add", "第二句"]).unwrap();
        assert_eq!(b.entries(false)[0].number, 2);
        assert_eq!(b.entries(true)[0].version, "b");
        assert!(b.get("#1").is_err());
        assert!(b.get("b").is_err());
        b.record(at, "e", &["restore", "#1"]).unwrap();
        assert_eq!(b.get("#1").unwrap().text, "更正第一句");
        assert_eq!(b.get("#2").unwrap().text, "第二句");
    }
}
