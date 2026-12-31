//! Bind a selected utterance to the immutable event that produced the note.
//! The graph never gets this text, so it cannot affect grouping, scoring or export.
use crate::{Book, Result, Source, Time, timestamp};
use std::{collections::BTreeMap, ops::Range};

pub const MAX_MESSAGE: usize = 64 * 1024;

#[derive(Clone, Debug)]
pub struct ChatSource {
    pub session: String,
    pub message: String,
    pub role: String,
    pub at: Time,
    pub start: usize,
    pub total: usize,
    pub text: String,
    pub(super) via: Vec<String>,
}

pub struct Evidence<'a> {
    pub version: &'a str,
    pub source: &'a ChatSource,
    pub historical: bool,
}

// Chrono compares instants in UTC. The local offset also belongs to the
// evidence, since it determines which day the speaker was referring to.
impl PartialEq for ChatSource {
    fn eq(&self, other: &Self) -> bool {
        self.session == other.session
            && self.message == other.message
            && self.same_turn_metadata(other)
            && self.start == other.start
            && self.text == other.text
            && self.via == other.via
    }
}
impl Eq for ChatSource {}

impl ChatSource {
    fn same_turn_metadata(&self, other: &Self) -> bool {
        self.role == other.role
            && self.at == other.at
            && self.at.offset() == other.at.offset()
            && self.total == other.total
    }
    /// Slice before storage. The rest of the utterance must never reach the ledger.
    pub fn select(
        session: &str,
        message: &str,
        role: &str,
        at: Time,
        raw: &str,
        range: Option<Range<usize>>,
    ) -> Result<Self> {
        let range = range.unwrap_or(0..raw.len());
        let text = raw
            .get(range.clone())
            .ok_or("来源片段超出范围或切断了 UTF-8 字符")?;
        let source = Self {
            session: session.into(),
            message: message.into(),
            role: role.into(),
            at,
            start: range.start,
            total: raw.len(),
            text: text.into(),
            via: Vec::new(),
        };
        source.validate()?;
        Ok(source)
    }

    pub fn end(&self) -> usize {
        self.start.saturating_add(self.text.len())
    }
    pub fn is_excerpt(&self) -> bool {
        self.start != 0 || self.end() != self.total
    }

    /// Pin additional evidence to specific earlier versions, never a floating #number.
    pub fn with_support(mut self, ids: &str) -> Result<Self> {
        if ids.len() > 16384 {
            return Err("依据列表超过 16 KiB".into());
        }
        self.via = ids.split(',').map(str::to_owned).collect();
        let mut seen = std::collections::BTreeSet::new();
        if self
            .via
            .iter()
            .any(|id| id.is_empty() || id.starts_with('#') || !seen.insert(id))
        {
            return Err("请提供互不重复的依据版本 ID".into());
        }
        Ok(self)
    }
    pub fn has_support(&self) -> bool {
        !self.via.is_empty()
    }

    fn validate(&self) -> Result<()> {
        for id in [&self.session, &self.message] {
            if id.is_empty()
                || id.len() > 128
                || !id
                    .chars()
                    .all(|c| c.is_alphanumeric() || matches!(c, '-' | '_' | '.' | ':'))
            {
                return Err(
                    "会话和消息编号限 1 至 128 字节的字母、数字、点、冒号、短横线或下划线".into(),
                );
            }
        }
        if !matches!(self.role.as_str(), "user" | "assistant") {
            return Err("来源角色须为 user 或 assistant".into());
        }
        if self.text.trim().is_empty() || self.total > MAX_MESSAGE || self.end() > self.total {
            return Err("来源内容为空、片段越界或原消息超过 64 KiB".into());
        }
        Ok(())
    }

    // One canonical, single-column encoding including tabs, whitespace and line breaks.
    pub(super) fn encode(&self) -> String {
        const HEX: &[u8] = b"0123456789abcdef";
        let mut s = format!(
            "s1|{}|{}|{}|{}|{}|{}|{}|",
            self.session,
            self.message,
            self.role,
            self.at.to_rfc3339(),
            self.start,
            self.end(),
            self.total
        );
        for &b in self.text.as_bytes() {
            s.push(HEX[(b >> 4) as usize] as char);
            s.push(HEX[(b & 15) as usize] as char);
        }
        if self.has_support() {
            s.push('|');
            s.push_str(&self.via.join(","));
        }
        s
    }

    pub(super) fn decode(field: &str) -> Result<Option<Self>> {
        if field == "-" {
            return Ok(None);
        }
        const BAD: &str = "来源元数据无效";
        let fields: Vec<_> = field.splitn(9, '|').collect();
        let ["s1", session, message, role, at, start, end, total, hex] = fields.as_slice() else {
            return Err(BAD.into());
        };
        let (hex, via) = hex
            .split_once('|')
            .map_or((*hex, None), |(h, ids)| (h, Some(ids)));
        if !hex.is_ascii() || hex.len() > 2 * MAX_MESSAGE || hex.len() % 2 != 0 {
            return Err(BAD.into());
        }
        let bytes = (0..hex.len())
            .step_by(2)
            .map(|i| u8::from_str_radix(&hex[i..i + 2], 16).map_err(|_| BAD))
            .collect::<std::result::Result<Vec<_>, _>>()?;
        let source = Self {
            session: session.to_string(),
            message: message.to_string(),
            role: role.to_string(),
            at: timestamp(at)?,
            start: start.parse().map_err(|_| BAD)?,
            total: total.parse().map_err(|_| BAD)?,
            text: String::from_utf8(bytes).map_err(|_| BAD)?,
            via: Vec::new(),
        };
        let source = match via {
            Some(ids) => source.with_support(ids)?,
            None => source,
        };
        source.validate()?;
        if source.end().to_string() != *end || source.encode() != field {
            return Err(BAD.into());
        }
        Ok(Some(source))
    }
}

#[derive(Clone, Debug, Default)]
pub(super) struct Provenance {
    pub(super) by_event: BTreeMap<String, ChatSource>,
    by_turn: BTreeMap<(String, String), Vec<String>>,
}

impl Provenance {
    pub(super) fn overlaps<'a>(
        &'a self,
        source: &'a ChatSource,
    ) -> impl Iterator<Item = &'a String> {
        self.by_turn
            .get(&(source.session.clone(), source.message.clone()))
            .into_iter()
            .flatten()
            .filter(|id| {
                let other = &self.by_event[*id];
                other.start < source.end() && source.start < other.end()
            })
    }

    pub(super) fn insert(&mut self, id: &str, source: ChatSource) {
        self.by_turn
            .entry((source.session.clone(), source.message.clone()))
            .or_default()
            .push(id.to_owned());
        self.by_event.insert(id.to_owned(), source);
    }
}

impl Book {
    pub fn record_from(
        &mut self,
        at: Time,
        id: &str,
        op: &[&str],
        source: ChatSource,
    ) -> Result<bool> {
        self.apply(at, id, op, crate::tagging::Mode::Write, Some(source))
    }
    /// Ordinary lookup never falls back to another version, even in the same chain.
    pub fn source(&self, key: &str) -> Result<Option<&ChatSource>> {
        let id = self.resolve_current(key)?;
        self.need_active(id)?;
        Ok(self.provenance.by_event.get(id))
    }
    /// Only explicit evidence requests may see superseded context. Recheck
    /// visibility at read time, without copying or following a second hop.
    pub fn supporting_sources(&self, key: &str) -> Result<Vec<Option<Evidence<'_>>>> {
        let primary = self.source(key)?.ok_or("未绑定来源")?;
        Ok(primary
            .via
            .iter()
            .map(|id| {
                self.visible_root(id)?;
                Some(Evidence {
                    version: id,
                    source: self.provenance.by_event.get(id)?,
                    historical: !self.active(id),
                })
            })
            .collect())
    }
    pub fn history_with_sources(&self, key: &str) -> Result<Vec<(Source, Option<&ChatSource>)>> {
        Ok(self
            .history(key)?
            .into_iter()
            .map(|s| {
                let original = self.provenance.by_event.get(&s.id);
                (s, original)
            })
            .collect())
    }

    pub(super) fn check_source(&self, at: Time, op: &[&str], source: &ChatSource) -> Result<()> {
        source.validate()?;
        if !matches!(op.first(), Some(&("add" | "append" | "revise"))) || source.at > at {
            return Err("仅新增、补充、更正可绑定来源，发言不能晚于写入".into());
        }
        for id in &source.via {
            self.source(id)?.ok_or("引用依据须为已绑定来源的有效版本")?;
        }
        let key = (source.session.clone(), source.message.clone());
        for id in self.provenance.by_turn.get(&key).into_iter().flatten() {
            let old = &self.provenance.by_event[id];
            if !old.same_turn_metadata(source) {
                return Err("同一会话消息的角色、时间或长度冲突".into());
            }
            if source.start >= old.end() || old.start >= source.end() {
                continue;
            }
            // Allow a retained fragment of an active utterance before forgetting
            // the original. Never expand an excerpt or rebind withdrawn text.
            if !self.active(id)
                || source.text.len() >= old.text.len()
                || source.start < old.start
                || old
                    .text
                    .get(source.start - old.start..source.end() - old.start)
                    != Some(&source.text)
            {
                return Err("来源与已有片段冲突、重复或已撤回".into());
            }
        }
        Ok(())
    }
}
