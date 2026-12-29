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
    // Other consumers can also recognize Unicode line and paragraph separators.
    let json = json
        .replace('\u{2028}', "\\u2028")
        .replace('\u{2029}', "\\u2029");
    writeln!(io::stdout().lock(), "{json}").map_err(|e| e.to_string())
}
