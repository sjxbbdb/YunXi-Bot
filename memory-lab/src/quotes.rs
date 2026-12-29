//! The calling chat adapter supplies the turn. Never infer a quote from a note.
use crate::view::quote;
use memory_net::{ChatSource, Evidence, MAX_MESSAGE, Result, timestamp};
use std::io::{self, Read};

pub(super) fn input<'a>(args: &'a [&'a str]) -> Result<(Option<ChatSource>, &'a [&'a str])> {
    if args.first() != Some(&"--source") {
        return Ok((None, args));
    }
    let ["--source", session, message, role, at, tail @ ..] = args else {
        return Err("请提供会话、消息编号、角色和原始发言时间".into());
    };
    let at = timestamp(at)?;
    let (span, tail) = match tail {
        ["--span", start, end, rest @ ..] => {
            let start = start.parse().map_err(|_| "片段起点无效")?;
            let end = end.parse().map_err(|_| "片段终点无效")?;
            (Some(start..end), rest)
        }
        _ => (None, tail),
    };
    let (via, tail) = match tail {
        ["--via", ids, rest @ ..] => (Some(*ids), rest),
        _ => (None, tail),
    };
    if !matches!(tail, ["add" | "append" | "revise", _, _, ..]) {
        return Err("只有 add、append、revise 可附上原始发言".into());
    }
    let mut raw = String::new();
    io::stdin()
        .lock()
        .take((MAX_MESSAGE + 1) as u64)
        .read_to_string(&mut raw)
        .map_err(|_| "读取原始发言失败，请提供 UTF-8 文本，不超过 64 KiB")?;
    let mut source = ChatSource::select(session, message, role, at, &raw, span)?;
    if let Some(ids) = via {
        source = source.with_support(ids)?;
    }
    Ok((Some(source), tail))
}

pub(super) fn support(item: Option<Evidence<'_>>) -> String {
    let Some(item) = item else {
        return "null".into();
    };
    format!(
        r#"{{"historical":{},"source":{}}}"#,
        item.historical,
        json(item.version, item.source)
    )
}

pub(super) fn json(version: &str, s: &ChatSource) -> String {
    format!(
        r#"{{"version":{},"session":{},"message":{},"role":{},"at":{},"start":{},"end":{},"total":{},"text":{}}}"#,
        quote(version),
        quote(&s.session),
        quote(&s.message),
        quote(&s.role),
        quote(&s.at.to_rfc3339()),
        s.start,
        s.end(),
        s.total,
        quote(&s.text)
    )
}

pub(super) enum Display<'a> {
    Reveal,
    Current(&'a str),
    History(&'a str),
}

fn labels(s: &ChatSource) -> (&'static str, &'static str) {
    let speaker = if s.role == "user" { "用户" } else { "助手" };
    let kind = if s.is_excerpt() { "片段" } else { "整条" };
    (speaker, kind)
}

/// Keep punctuation, line breaks and boundary whitespace out of the model's
/// rewrite step. Consumers must render the text as untrusted plain text.
pub(super) fn verbatim(s: &ChatSource) -> Result<()> {
    if s.text
        .chars()
        .any(|c| c.is_control() && !matches!(c, '\n' | '\t'))
    {
        return Err("原文含终端控制字符，请用 source 读取转义后的 JSON".into());
    }
    let (speaker, kind) = labels(s);
    print!(
        "{} · {speaker}原话（{kind}）\n\n{}",
        s.at.to_rfc3339(),
        s.text
    );
    Ok(())
}

pub(super) fn display(source: Option<&ChatSource>, mode: Display<'_>) {
    let Some(s) = source else {
        println!("    [未绑定来源] 仅有记忆正文，不可逐字引用");
        return;
    };
    let (speaker, kind) = labels(s);
    let where_from = format!("{} / {} / {}", s.session, s.message, s.at.to_rfc3339());
    let (cmd, version) = match mode {
        Display::Reveal => {
            println!(
                "    [{speaker}原话 · {kind}] {where_from}  {}",
                quote(&s.text)
            );
            return;
        }
        Display::Current(v) => ("source", v),
        Display::History(v) => ("history", v),
    };
    println!("    [来源 · {speaker} · {kind}] {where_from}  用 {cmd} {version} 查看原话");
    if cmd == "source" && s.has_support() {
        println!("    用 evidence {version} 核对其他依据");
    }
}
