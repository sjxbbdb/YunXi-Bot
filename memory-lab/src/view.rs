use memory_net::{Book, Graph, Phase, Result, timestamp};
const TEMPLATE: &str = include_str!("../view.html");

pub(super) fn quote(s: &str) -> String {
    let mut v = String::from("\"");
    for c in s.chars() {
        match c {
            '<' => v.push_str("\\u003c"),
            '"' => v.push_str("\\\""),
            '\\' => v.push_str("\\\\"),
            c if c.is_control() => v.push_str(&format!("\\u{:04x}", c as u32)),
            c => v.push(c),
        }
    }
    v.push('"');
    v
}
fn frame(g: &Graph, title: &str, query: &str) -> Result<String> {
    let nodes=g.nodes.values().map(|n|{
        let sources=n.sources.iter().map(|s|format!(r#"{{"id":{},"at":{},"text":{}}}"#,
            quote(&s.id),quote(&s.at.to_rfc3339()),quote(&s.text))).collect::<Vec<_>>().join(",");
        format!(r#"{{"id":{},"label":{},"summary":{},"layer":{},"mentions":{},"radius":{:.4},"importance":{:.5},"activity":{:.5},"detail":{:.5},"sources":[{}]}}"#,
            quote(&n.id),quote(&n.label),quote(&n.summary),n.layer,n.mentions,n.radius,n.importance,n.activity,n.detail,sources)
    }).collect::<Vec<_>>().join(",");
    let edges = g
        .edges
        .iter()
        .map(|e| {
            format!(
                r#"{{"from":{},"to":{},"kind":"{}","weight":{:.5},"reason":{}}}"#,
                quote(&e.from),
                quote(&e.to),
                if e.source { "source" } else { "association" },
                e.weight,
                quote(&e.reason)
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    let recall = g.retrieve(query, None, None, true)?;
    if recall.degraded {
        eprintln!("degraded · 系统语义模型未提供完整向量，本次仅能使用可用线索");
    }
    let hits = recall
        .hits
        .iter()
        .map(|h| {
            let phase = match h.phase {
                Phase::Original => "记忆",
                Phase::Context => "归属",
                Phase::Related => "扩散",
            };
            format!(
                r#"{{"id":{},"score":{:.5},"reason":{},"phase":"{}","excerpt":{}}}"#,
                quote(h.id),
                h.score,
                quote(&h.reason),
                phase,
                quote(h.sources.first().map_or("", |s| &s.text))
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    Ok(format!(
        r#"{{"at":{},"title":{},"nodes":[{}],"edges":[{}],"query":{},"hits":[{}]}}"#,
        quote(&g.at.to_rfc3339()),
        quote(title),
        nodes,
        edges,
        quote(query),
        hits
    ))
}
fn html(frames: &[String]) -> String {
    TEMPLATE.replacen("__MEMORY_FRAMES__", &format!("[{}]", frames.join(",")), 1)
}
pub fn export(g: &Graph, query: &str) -> Result<String> {
    Ok(html(&[frame(g, "当前记忆", query)?]))
}

/// The fixture goes through exactly the same commands and retrieval as user input.
pub fn demo() -> Result<String> {
    let mut b = Book::default();
    let mut frames = Vec::new();
    for (line_no, line) in include_str!("../example.tsv").lines().enumerate() {
        let fields: Vec<_> = line.split('\t').collect();
        let [raw, title, query, id, op @ ..] = fields.as_slice() else {
            return Err(format!("样例第 {} 行缺少字段", line_no + 1));
        };
        let at = timestamp(raw)?;
        if !op.is_empty() {
            b.record(at, id, op)?;
        }
        if !title.is_empty() {
            frames.push(frame(&b.graph(at)?, title, query)?);
        }
    }
    Ok(html(&frames))
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn script_delimiters_are_json_escaped() {
        assert_eq!(quote("</script>\n\""), r#""\u003c/script>\u000a\"""#);
        assert_eq!(TEMPLATE.matches("__MEMORY_FRAMES__").count(), 1);
        assert!(!demo().unwrap().contains("__MEMORY_FRAMES__"));
    }
}
