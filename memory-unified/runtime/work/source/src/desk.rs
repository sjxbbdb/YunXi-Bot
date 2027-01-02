use crate::view::quote;
use memory_net::{Book, Record, Result, Time};
use std::{
    collections::BTreeSet,
    io::{self, Write},
};

fn rows<'a>(records: impl IntoIterator<Item = Record<'a>>, bin: Option<&Book>) -> String {
    records
        .into_iter()
        .map(|record| {
            let mut row = format!(
                r##"{{"id":{},"number":"#{}","text":{},"at":{},"tags":{}"##,
                quote(record.version),
                record.number,
                quote(record.text),
                quote(&record.at.to_rfc3339()),
                quote(&record.categories.join("+")),
            );
            if let Some(book) = bin {
                let at = book
                    .trashed_at(record.version)
                    .map_or_else(String::new, |at| at.to_rfc3339());
                row.push_str(r#","trashedAt":"#);
                row.push_str(&quote(&at));
            }
            row.push('}');
            row
        })
        .collect::<Vec<_>>()
        .join(",")
}

fn fragments(view: &Book, current: &[Record<'_>]) -> Result<String> {
    let mut fragments = Vec::new();
    for record in current {
        if let Some(source) = view.source(record.version)?.filter(|s| s.is_excerpt()) {
            fragments.push(format!(
                r#"{{"id":{},"session":{},"message":{},"start":"{}","end":"{}"}}"#,
                quote(record.version),
                quote(&source.session),
                quote(&source.message),
                source.start,
                source.end(),
            ));
        }
    }
    Ok(fragments.join(","))
}

pub(super) fn snapshot(book: &Book, at: Time) -> Result<()> {
    let view = book.for_query(at)?;
    let current = view.entries(false);
    let fragments = fragments(&view, &current)?;
    let numbers: BTreeSet<_> = current.iter().map(|record| record.number).collect();
    // The unfiltered current list omits permanently withdrawn records and the bin.
    let expired = book
        .entries(false)
        .into_iter()
        .filter(|record| !numbers.contains(&record.number));
    let json = format!(
        r#"{{"records":[{}],"bin":[{}],"expired":[{}],"revision":{},"fragments":[{fragments}]}}"#,
        rows(current, None),
        rows(book.entries(true), Some(book)),
        rows(expired, None),
        quote(&book.snapshot_revision()),
    );
    write_line(&json)
}

fn write_line(json: &str) -> Result<()> {
    // Other consumers can also recognize Unicode line and paragraph separators.
    let json = json
        .replace('\u{2028}', "\\u2028")
        .replace('\u{2029}', "\\u2029");
    writeln!(io::stdout().lock(), "{json}").map_err(|e| e.to_string())
}

pub(super) fn event_view(book: &Book, at: Time) -> Result<()> {
    let rows = book
        .event_view(at)?
        .into_iter()
        .map(|set| {
            let ids = set.iter().map(|id| quote(id)).collect::<Vec<_>>().join(",");
            format!("[{ids}]")
        })
        .collect::<Vec<_>>()
        .join(",");
    write_line(&format!(
        r#"{{"revision":{},"groups":[{}]}}"#,
        quote(&book.snapshot_revision()),
        rows
    ))
}

pub(super) fn turn_view(book: &Book, at: Time, history: bool) -> Result<()> {
    let rows = book
        .turn_view(at, history)?
        .into_iter()
        .map(|(id, source)| {
            format!(
                r#"{{"id":{},"session":{},"message":{},"role":"user","at":{},"text":{}}}"#,
                quote(id),
                quote(&source.session),
                quote(&source.message),
                quote(&source.at.to_rfc3339()),
                quote(&source.text),
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    write_line(&format!(
        r#"{{"revision":{},"records":[{rows}]}}"#,
        quote(&book.snapshot_revision()),
    ))
}

pub(super) fn branch_meta(book: &Book, at: Time) -> Result<()> {
    let rows = book
        .branch_meta(at)?
        .into_iter()
        .map(|row| {
            let ordinal = row
                .ordinal
                .map_or_else(|| "null".into(), |value| value.to_string());
            let source_date = row.source_date.map_or_else(
                || "null".into(),
                |date| quote(&date.format("%Y-%m-%d").to_string()),
            );
            format!(
                r#"{{"id":{},"ordinal":{ordinal},"source_date":{source_date}}}"#,
                quote(&row.id),
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    write_line(&format!(
        r#"{{"revision":{},"records":[{rows}]}}"#,
        quote(&book.snapshot_revision()),
    ))
}

pub(super) fn wake_view(book: &Book, at: Time) -> Result<()> {
    let mut rows = Vec::new();
    for r in book.wake_view(at)? {
        let categories = r
            .classes
            .iter()
            .map(|s| quote(s))
            .collect::<Vec<_>>()
            .join(",");
        let neighbors = r
            .neighbors
            .iter()
            .map(|((layer, id), weight)| {
                format!(
                    r#"{{"layer":{layer},"id":{},"weight":{weight}}}"#,
                    quote(id)
                )
            })
            .collect::<Vec<_>>()
            .join(",");
        rows.push(format!(
            r#"{{"id":{},"text":{},"at":{},"retention":{},"ambient":{},"group":{},"summary":{},"categories":[{categories}],"neighbors":[{neighbors}]}}"#,
            quote(&r.id),quote(&r.text),quote(&r.at.to_rfc3339()),r.retention,r.ambient,quote(&r.group),quote(&r.summary)
        ));
    }
    write_line(&format!(
        r#"{{"revision":{},"records":[{}]}}"#,
        quote(&book.snapshot_revision()),
        rows.join(",")
    ))
}

pub(super) fn draft_index(book: &Book, at: Time) -> Result<()> {
    let (until, records) = book.draft_index(at)?;
    let until = until.map_or_else(|| "null".into(), |at| quote(&at.to_rfc3339()));
    let records = records
        .into_iter()
        .map(|r| {
            format!(
                r#"{{"id":{},"at":{},"text":{},"ambient":true}}"#,
                quote(r.version),
                quote(&r.at.to_rfc3339()),
                quote(r.text)
            )
        })
        .collect::<Vec<_>>()
        .join(",");
    write_line(&format!(
        r#"{{"revision":{},"until":{until},"records":[{records}]}}"#,
        quote(&book.snapshot_revision()),
    ))
}

pub(super) fn activation_view(book: &Book, at: Time) -> Result<()> {
    let mut rows = Vec::new();
    for record in book.activation_view(at)? {
        let strings = |values: &[String]| {
            values
                .iter()
                .map(|value| quote(value))
                .collect::<Vec<_>>()
                .join(",")
        };
        let neighbors = record
            .neighbors
            .iter()
            .map(|(id, weight)| format!(r#"{{"id":{},"weight":{weight}}}"#, quote(id)))
            .collect::<Vec<_>>()
            .join(",");
        rows.push(format!(
            r##"{{"number":"#{}","id":{},"text":{},"ambient":{},"explicit":{},"muted":{},"categories":[{}],"summaries":[{}],"importance":{},"activity":{},"neighbors":[{neighbors}]}}"##,
            record.number,
            quote(&record.id),
            quote(&record.text),
            record.ambient,
            record.explicit,
            record.muted,
            strings(&record.categories),
            strings(&record.summaries),
            record.importance,
            record.activity,
        ));
    }
    let json = format!(
        r#"{{"revision":{},"records":[{}]}}"#,
        quote(&book.snapshot_revision()),
        rows.join(","),
    );
    write_line(&json)
}
