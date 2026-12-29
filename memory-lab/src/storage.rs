//! Small local file, one writer. Reject malformed or partial input in its entirety.
use super::{Book, ChatSource, Result, Time, requires_v4, timestamp};
use std::fs::{self, File, OpenOptions};
use std::io::{ErrorKind, Write};
use std::path::{Path, PathBuf};
const LEGACY: &str = "memory-net\t1\n";
const V2: &str = "memory-net\t2\ttags\t";
const HEADER: &str = "memory-net\t2\ttags\t0\n";
const V3: &str = "memory-net\t3\tsources\t";
const V4: &str = "memory-net\t4\tcontrols\t";

struct Layout<'a> {
    legacy: usize,
    v3: Option<usize>,
    v4: Option<usize>,
    body: &'a str,
}

// Each boundary is a zero-based row index so the original body can be copied as-is.
fn layout(raw: &str) -> Result<Layout<'_>> {
    if !raw.ends_with('\n') {
        return Err("末行不完整，拒绝载入".into());
    }
    let count = |s: &str| -> Result<usize> {
        let n = s.parse::<usize>().map_err(|_| "旧版记录数量无效")?;
        if n.to_string() != s {
            return Err("旧版记录数量无效".into());
        }
        Ok(n)
    };
    if let Some(body) = raw.strip_prefix(LEGACY) {
        return Ok(Layout {
            legacy: body.lines().count(),
            v3: None,
            v4: None,
            body,
        });
    }
    let (header, body) = raw.split_once('\n').ok_or("文件格式或版本不符")?;
    let (legacy, v3, v4) = if let Some(fields) = header.strip_prefix(V2) {
        (count(fields)?, None, None)
    } else if let Some(fields) = header.strip_prefix(V3) {
        let (legacy, v3) = fields.split_once('\t').ok_or("v3 文件头不完整")?;
        (count(legacy)?, Some(count(v3)?), None)
    } else if let Some(fields) = header.strip_prefix(V4) {
        let (legacy, newer) = fields.split_once('\t').ok_or("v4 文件头不完整")?;
        let (v3, v4) = newer.split_once('\t').ok_or("v4 文件头不完整")?;
        let v3 = if v3 == "-" { None } else { Some(count(v3)?) };
        (count(legacy)?, v3, Some(count(v4)?))
    } else {
        return Err("文件格式或版本不符".into());
    };
    if v3.is_some_and(|n| n < legacy)
        || v4.is_some_and(|n| n < legacy || v3.is_some_and(|prev| prev >= n))
    {
        return Err("旧版记录数量冲突".into());
    }
    Ok(Layout {
        legacy,
        v3,
        v4,
        body,
    })
}

fn decode(raw: &str) -> Result<Book> {
    use crate::tagging::Mode;
    let Layout {
        legacy,
        v3,
        v4,
        body,
    } = layout(raw)?;
    let first_source_field = v3.or(v4);
    let mut book = Book::default();
    for (i, raw_row) in body.lines().enumerate() {
        let (source, raw_row) = if first_source_field.is_some_and(|n| i >= n) {
            let (field, row) = raw_row
                .split_once('\t')
                .ok_or_else(|| format!("第 {} 行缺少来源字段", i + 2))?;
            let source =
                ChatSource::decode(field).map_err(|e| format!("第 {} 行无效，{e}", i + 2))?;
            if v3 == Some(i) && source.is_none() {
                return Err("v3 首次来源写入缺失".into());
            }
            (source, row)
        } else {
            (None, raw_row)
        };
        let (mode, row) = if i < legacy {
            (Mode::Legacy, raw_row)
        } else {
            let (tag, row) = raw_row
                .split_once('\t')
                .ok_or_else(|| format!("第 {} 行缺少标签字段", i + 2))?;
            (Mode::Stored(tag), row)
        };
        let fields: Vec<_> = row.split('\t').collect();
        let result = match fields.as_slice() {
            [t, id, args @ ..] => check_version(args, source.as_ref(), v4, i)
                .and_then(|()| timestamp(t))
                .and_then(|at| book.apply(at, id, args, mode, source)),
            _ => Err("缺少时间或消息 ID".into()),
        };
        match result {
            Ok(true) => (),
            Ok(false) => return Err(format!("第 {} 行 ID 重复", i + 2)),
            Err(e) => return Err(format!("第 {} 行无效，{e}", i + 2)),
        }
    }
    if book.count() < legacy || v4.or(v3).is_some_and(|n| book.count() <= n) {
        return Err("旧版记录不完整".into());
    }
    Ok(book)
}

fn needs_v4(args: &[&str]) -> bool {
    args.first().is_some_and(|op| requires_v4(op))
}

fn check_version(
    args: &[&str],
    source: Option<&ChatSource>,
    v4: Option<usize>,
    index: usize,
) -> Result<()> {
    if needs_v4(args) {
        if v4.is_none_or(|start| index < start) {
            return Err("v4 操作位于旧版记录中".into());
        }
        if source.is_some() {
            return Err("v4 操作不能携带聊天来源".into());
        }
    } else if v4 == Some(index) {
        return Err("缺少触发升级的首条 v4 操作".into());
    }
    Ok(())
}
#[cfg(unix)]
fn read_regular(path: &Path) -> Result<String> {
    snapshot(path).map(|(_, _, raw)| raw)
}
#[cfg(not(unix))]
fn read_regular(path: &Path) -> Result<String> {
    let entry = fs::symlink_metadata(path).map_err(|e| format!("无法核验记录库，{e}"))?;
    if !entry.is_file() {
        return Err("记录路径必须是普通文件".into());
    }
    fs::read_to_string(path).map_err(|e| format!("无法读取记录，{e}"))
}
pub fn load(path: &Path) -> Result<Book> {
    decode(&read_regular(path)?)
}
/// A session rechecks bytes even for a same-size, same-timestamp replacement.
/// Only the replay is reusable. The graph clock and query scope still change.
#[derive(Default)]
pub struct ReadCache {
    snapshot: Option<(String, Book)>,
}
impl ReadCache {
    pub fn read(&mut self, path: &Path) -> Result<&Book> {
        let raw = read_regular(path)?;
        if self.snapshot.as_ref().is_none_or(|(prev, _)| prev != &raw) {
            self.snapshot = None;
            let book = decode(&raw)?;
            self.snapshot = Some((raw, book));
        }
        self.snapshot
            .as_ref()
            .map(|(_, book)| book)
            .ok_or_else(|| "缺少可用的记录快照".into())
    }
}
struct Temporary(PathBuf);
impl Drop for Temporary {
    fn drop(&mut self) {
        if !self.0.as_os_str().is_empty() {
            let _ = fs::remove_file(&self.0);
        }
    }
}
/// The exclusive temporary file is also the single-writer lock.
fn lock(path: &Path) -> Result<(Temporary, File)> {
    let mut name = path.as_os_str().to_owned();
    name.push(".writing");
    let tmp = PathBuf::from(name);
    let mut options = OpenOptions::new();
    options.write(true).create_new(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.mode(0o600);
    }
    let file = options
        .open(&tmp)
        .map_err(|e| format!("无法独占写入，检查目录和 .writing 文件，{e}"))?;
    Ok((Temporary(tmp), file))
}

/// Publish a complete empty header without replacing any existing directory entry.
pub fn create(path: &Path) -> Result<()> {
    let (guard, mut file) = lock(path)?;
    match fs::symlink_metadata(path) {
        Ok(_) => return Err("记录库已存在".into()),
        Err(e) if e.kind() == ErrorKind::NotFound => (),
        Err(e) => return Err(format!("无法核验记录库，{e}")),
    }
    file.write_all(HEADER.as_bytes())
        .and_then(|()| file.sync_all())
        .map_err(|e| format!("无法写入空库，{e}"))?;
    fs::hard_link(&guard.0, path).map_err(|e| format!("无法创建记录库，{e}"))
}

/// With no caller timestamp, the first successful write fixes the time for retries.
pub fn write_one(
    path: &Path,
    at: impl Into<Option<Time>>,
    id: &str,
    args: &[&str],
) -> Result<bool> {
    write_record(path, at.into(), id, args, WriteTarget::AllowMissing, None)
}

pub fn write_existing(path: &Path, at: Time, id: &str, args: &[&str]) -> Result<bool> {
    write_record(path, Some(at), id, args, WriteTarget::Existing, None)
}

/// The selected source and its exact note version commit in a single rename.
pub fn write_sourced(
    path: &Path,
    at: impl Into<Option<Time>>,
    id: &str,
    args: &[&str],
    source: ChatSource,
) -> Result<bool> {
    write_record(
        path,
        at.into(),
        id,
        args,
        WriteTarget::AllowMissing,
        Some(source),
    )
}

/// Compare the operator's preview under the same lock as the write.
pub fn write_if_revision(
    path: &Path,
    at: impl Into<Option<Time>>,
    id: &str,
    args: &[&str],
    source: Option<ChatSource>,
    revision: &str,
) -> Result<bool> {
    write_record(
        path,
        at.into(),
        id,
        args,
        WriteTarget::Revision(revision),
        source,
    )
}

// Publish an independent, private copy before replacing an older ledger. A
// previous attempt may have synced the backup but failed before the rename.
fn backup_previous(path: &Path, raw: &str) -> Result<()> {
    let mut name = path.as_os_str().to_owned();
    let ext = if raw.starts_with(LEGACY) {
        ".v1.bak"
    } else if raw.starts_with(V3) {
        ".v3.bak"
    } else {
        ".v2.bak"
    };
    name.push(ext);
    let backup = PathBuf::from(name);
    match fs::symlink_metadata(&backup) {
        Ok(m) if m.file_type().is_file() && read_regular(&backup).is_ok_and(|b| b == raw) => {}
        Ok(_) => {
            return Err(format!(
                "已有不同内容或非普通文件的 {ext}，未覆盖备份或原库"
            ));
        }
        Err(e) if e.kind() == ErrorKind::NotFound => {
            let (temp, mut file) = lock(&backup)?;
            file.write_all(raw.as_bytes())
                .and_then(|()| file.sync_all())
                .map_err(|e| format!("旧版备份写入失败，{e}"))?;
            fs::hard_link(&temp.0, &backup).map_err(|e| format!("无法发布旧版备份，{e}"))?;
        }
        Err(e) => return Err(format!("无法检查旧版备份，{e}")),
    }
    #[cfg(unix)]
    {
        let parent = path
            .parent()
            .filter(|p| !p.as_os_str().is_empty())
            .unwrap_or_else(|| Path::new("."));
        File::open(parent)
            .and_then(|dir| dir.sync_all())
            .map_err(|e| format!("无法同步备份所在目录，{e}"))?;
    }
    if read_regular(path)? != raw {
        return Err("备份时原库已改变，未替换原库".into());
    }
    Ok(())
}

enum WriteTarget<'a> {
    AllowMissing,
    Existing,
    Revision(&'a str),
}

fn write_record(
    path: &Path,
    at: Option<Time>,
    id: &str,
    args: &[&str],
    target: WriteTarget<'_>,
    source: Option<ChatSource>,
) -> Result<bool> {
    let (mut guard, mut file) = lock(path)?;
    let (raw, existed) = match fs::symlink_metadata(path) {
        Ok(meta) if meta.is_file() => (read_regular(path)?, true),
        Ok(_) => return Err("记录路径必须是普通文件".into()),
        Err(e) if e.kind() == ErrorKind::NotFound => match target {
            WriteTarget::AllowMissing => (HEADER.to_owned(), false),
            WriteTarget::Existing => return Err(e.to_string()),
            WriteTarget::Revision(_) => return Err("记录库不存在，请重新选择".into()),
        },
        Err(e) => return Err(e.to_string()),
    };
    let mut book = decode(&raw)?;
    if let WriteTarget::Revision(expected) = target
        && book.snapshot_revision() != expected
    {
        return Err("记录库版本已变化，请重新查看".into());
    }
    let prior = book.count();
    // Check the original command, including its arguments, under the writer lock.
    // Replaying an acknowledged delete must not delete a subsequently restored record.
    let at = match (at, book.ids.get(id)) {
        (Some(at), _) => at,
        (None, Some(&index)) => {
            let (stamp, _) = book.lines[index].0.split_once('\t').ok_or("记录缺少时间")?;
            timestamp(stamp)?
        }
        (None, None) => chrono::Local::now().fixed_offset(),
    };
    let original = layout(&raw)?;
    let upgrade_v4 = needs_v4(args) && original.v4.is_none();
    let upgrade_v3 = source.is_some() && original.v3.is_none() && original.v4.is_none();
    let v4 = original.v4.or(upgrade_v4.then_some(prior));
    check_version(args, source.as_ref(), v4, prior)?;
    let added = match source {
        Some(src) => book.record_from(at, id, args, src)?,
        None => book.record(at, id, args)?,
    };
    if !added {
        return Ok(false);
    }
    let upgrade = raw.starts_with(LEGACY) || upgrade_v3 || upgrade_v4;
    if upgrade {
        let Layout {
            legacy, v3, body, ..
        } = original;
        let header = if upgrade_v4 {
            let v3 = v3.map_or_else(|| "-".to_owned(), |n| n.to_string());
            format!("{V4}{legacy}\t{v3}\t{prior}")
        } else if upgrade_v3 {
            format!("{V3}{legacy}\t{prior}")
        } else {
            format!("{V2}{legacy}")
        };
        writeln!(file, "{header}")
            .and_then(|_| file.write_all(body.as_bytes()))
            .map_err(|e| e.to_string())?;
    } else {
        file.write_all(raw.as_bytes()).map_err(|e| e.to_string())?;
    }
    if upgrade_v3 || original.v3.is_some() || v4.is_some() {
        let field = book
            .provenance
            .by_event
            .get(id)
            .map_or_else(|| "-".to_owned(), ChatSource::encode);
        write!(file, "{field}\t").map_err(|e| e.to_string())?;
    }
    let (line, tags) = book.lines.last().ok_or("没有可保存的记录")?;
    writeln!(file, "{tags}\t{line}").map_err(|e| e.to_string())?;
    file.sync_all().map_err(|e| e.to_string())?;
    drop(file);
    if upgrade && existed {
        backup_previous(path, &raw)?;
    } else if matches!(target, WriteTarget::Revision(_)) && read_regular(path)? != raw {
        return Err("记录库版本已变化，请重新查看".into());
    }
    fs::rename(&guard.0, path).map_err(|e| e.to_string())?;
    // Once published the lock path can immediately be reused by another writer.
    guard.0.clear();
    Ok(true)
}

/// Revalidate the previewed file while holding the same lock that writers use.
#[cfg(unix)]
pub fn destroy(path: &Path, approve: impl FnOnce(&Book) -> Result<bool>) -> Result<bool> {
    let (_guard, _lock_file) = lock(path)?;
    let (_original_file, original, raw) = snapshot(path)?;
    let book = decode(&raw)?;
    if !approve(&book)? {
        return Ok(false);
    }
    let (_current_file, current, updated_raw) = snapshot(path)?;
    if raw != updated_raw || !same_version(&original, &current) {
        return Err("记录库在确认期间发生变化，请重新查看".into());
    }
    // The standard library does not offer a conditional unlink. The lock
    // serializes callers here, and this final check narrows the external race.
    let entry = fs::symlink_metadata(path).map_err(|e| format!("无法核验记录库，{e}"))?;
    if !entry.is_file() || !same_version(&original, &entry) {
        return Err("记录库在确认期间发生变化，请重新查看".into());
    }
    fs::remove_file(path).map_err(|e| format!("无法销毁记录库，{e}"))?;
    Ok(true)
}

#[cfg(not(unix))]
pub fn destroy(_path: &Path, _approve: impl FnOnce(&Book) -> Result<bool>) -> Result<bool> {
    Err("此平台无法核验待销毁文件的身份".into())
}

#[cfg(unix)]
fn snapshot(path: &Path) -> Result<(File, fs::Metadata, String)> {
    use std::io::Read;
    let entry = fs::symlink_metadata(path).map_err(|e| format!("无法核验记录库，{e}"))?;
    if !entry.is_file() {
        return Err("记录路径必须是普通文件".into());
    }
    let mut file = File::open(path).map_err(|e| format!("无法读取记录库，{e}"))?;
    let opened = file
        .metadata()
        .map_err(|e| format!("无法核验记录库，{e}"))?;
    if !opened.is_file() || !same_version(&entry, &opened) {
        return Err("读取期间记录库发生变化".into());
    }
    let mut raw = String::new();
    file.read_to_string(&mut raw)
        .map_err(|e| format!("无法读取记录库，{e}"))?;
    let current = fs::symlink_metadata(path).map_err(|e| format!("无法核验记录库，{e}"))?;
    if !current.is_file() || !same_version(&entry, &current) {
        return Err("读取期间记录库发生变化".into());
    }
    Ok((file, entry, raw))
}

#[cfg(unix)]
fn same_version(left: &fs::Metadata, right: &fs::Metadata) -> bool {
    use std::os::unix::fs::MetadataExt;
    left.dev() == right.dev()
        && left.ino() == right.ino()
        && left.len() == right.len()
        && left.mtime() == right.mtime()
        && left.mtime_nsec() == right.mtime_nsec()
        && left.ctime() == right.ctime()
        && left.ctime_nsec() == right.ctime_nsec()
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};

    struct Fixture(PathBuf);

    impl Fixture {
        fn new() -> Self {
            static NEXT: AtomicUsize = AtomicUsize::new(0);
            let parent =
                Path::new(env!("CARGO_MANIFEST_DIR")).join("../data/acceptance/memory-net-ops");
            fs::create_dir_all(&parent).unwrap();
            let dir = parent.join(format!(
                "storage-{}-{}",
                std::process::id(),
                NEXT.fetch_add(1, Ordering::Relaxed)
            ));
            fs::create_dir(&dir).unwrap();
            Self(dir)
        }

        fn path(&self) -> PathBuf {
            self.0.join("fictional.mem")
        }
    }

    impl Drop for Fixture {
        fn drop(&mut self) {
            fs::remove_dir_all(&self.0).unwrap();
        }
    }

    fn add_fiction(path: &Path) -> Result<bool> {
        let at = timestamp("2026-03-01T00:00:00Z").unwrap();
        write_existing(path, at, "fiction", &["add", "虚构的月球种子"])
    }

    #[test]
    fn replay_cache_rechecks_bytes_and_never_falls_back_on_error() {
        let fixture = Fixture::new();
        let file = fixture.path();
        create(&file).unwrap();
        add_fiction(&file).unwrap();
        let mut cache = ReadCache::default();
        for name in ["月球", "水星", "水星"] {
            let raw = fs::read_to_string(&file).unwrap().replace("月球", name);
            fs::write(&file, &raw).unwrap();
            assert!(
                cache
                    .read(&file)
                    .unwrap()
                    .get("#1")
                    .unwrap()
                    .text
                    .contains(name)
            );
        }
        let good = fs::read_to_string(&file).unwrap();
        fs::write(&file, good.trim_end()).unwrap();
        assert!(cache.read(&file).is_err());
        fs::write(&file, &good).unwrap();
        assert_eq!(cache.read(&file).unwrap().count(), 1);
        fs::remove_file(&file).unwrap();
        assert!(cache.read(&file).is_err());
    }

    #[test]
    fn create_publishes_an_empty_book_without_clobbering_existing_records() {
        let fixture = Fixture::new();
        let path = fixture.path();
        assert!(add_fiction(&path).is_err());
        assert!(!path.exists());
        create(&path).unwrap();
        assert_eq!(fs::read_to_string(&path).unwrap(), HEADER);
        assert_eq!(load(&path).unwrap().count(), 0);
        assert!(add_fiction(&path).unwrap());
        let expected = fs::read(&path).unwrap();
        assert!(create(&path).is_err());
        assert_eq!(fs::read(&path).unwrap(), expected);
    }

    #[cfg(unix)]
    #[test]
    fn destroy_waits_for_approval_under_the_writer_lock_and_preserves_copies() {
        let fixture = Fixture::new();
        let path = fixture.path();
        let copy = fixture.0.join("copy.mem");
        create(&path).unwrap();
        assert!(add_fiction(&path).unwrap());
        fs::copy(&path, &copy).unwrap();
        let expected = fs::read(&path).unwrap();
        assert!(
            !destroy(&path, |book| {
                assert_eq!(book.count(), 1);
                assert!(add_fiction(&path).is_err());
                let at = timestamp("2026-03-01T00:00:00Z").unwrap();
                assert!(write_one(&path, at, "other", &["add", "虚构记录"]).is_err());
                assert!(create(&path).is_err());
                assert!(destroy(&path, |_| panic!("nested approval while locked")).is_err());
                Ok(false)
            })
            .unwrap()
        );
        assert_eq!(fs::read(&path).unwrap(), expected);
        assert!(destroy(&path, |_| Err("确认失败".into())).is_err());
        assert_eq!(fs::read(&path).unwrap(), expected);
        assert!(destroy(&path, |_| Ok(true)).unwrap());
        assert!(!path.exists());
        assert_eq!(fs::read(&copy).unwrap(), expected);
    }

    #[cfg(unix)]
    #[test]
    fn destroy_rejects_in_place_edits_and_same_contents_on_a_replacement_inode() {
        let fixture = Fixture::new();
        let path = fixture.path();
        create(&path).unwrap();
        let replacement = fixture.0.join("replacement.mem");
        fs::write(&replacement, HEADER).unwrap();
        assert!(
            destroy(&path, |_| {
                fs::rename(&replacement, &path).unwrap();
                Ok(true)
            })
            .is_err()
        );
        assert_eq!(fs::read_to_string(&path).unwrap(), HEADER);
        let edited = format!("{HEADER}2026-03-01T00:00:00Z\tfiction\tadd\t虚构记录\n");
        assert!(
            destroy(&path, |_| {
                fs::write(&path, &edited).unwrap();
                Ok(true)
            })
            .is_err()
        );
        assert_eq!(fs::read_to_string(&path).unwrap(), edited);
    }

    #[cfg(unix)]
    #[test]
    fn destroy_rejects_missing_foreign_corrupt_directory_and_symlink_targets_before_approval() {
        let fixture = Fixture::new();
        let path = fixture.path();
        fn unexpected(_: &Book) -> Result<bool> {
            panic!("unverified target reached approval")
        }
        assert!(destroy(&path, unexpected).is_err());
        let directory = fixture.0.join("directory");
        fs::create_dir(&directory).unwrap();
        assert!(destroy(&directory, unexpected).is_err());
        for raw in ["foreign", "memory-net\t2\n", "memory-net\t1\nbad"] {
            fs::write(&path, raw).unwrap();
            assert!(destroy(&path, unexpected).is_err());
            assert_eq!(fs::read_to_string(&path).unwrap(), raw);
        }
        let verified = fixture.0.join("verified.mem");
        create(&verified).unwrap();
        let link = fixture.0.join("link.mem");
        std::os::unix::fs::symlink(&verified, &link).unwrap();
        assert!(create(&link).is_err());
        assert!(add_fiction(&link).is_err());
        assert!(destroy(&link, unexpected).is_err());
        assert_eq!(fs::read_link(&link).unwrap(), verified);
        assert!(
            destroy(&verified, |_| {
                fs::rename(&verified, &path).unwrap();
                std::os::unix::fs::symlink(&path, &verified).unwrap();
                Ok(true)
            })
            .is_err()
        );
        assert_eq!(fs::read_link(&verified).unwrap(), path);
        assert_eq!(fs::read_to_string(&path).unwrap(), HEADER);
    }

    #[test]
    fn corrupt_rows_and_partial_tail_do_not_produce_a_graph() {
        let row = "2026-03-01T00:00:00Z\tm\tadd\t细节\n";
        let ok = format!("{LEGACY}{row}");
        assert_eq!(decode(&ok).unwrap().count(), 1);
        for s in [
            ok.trim_end().to_string(),
            format!("{ok}{row}"),
            format!("{ok}bad\n"),
            format!("{ok}\n"),
            row.into(),
        ] {
            assert!(decode(&s).is_err())
        }
    }
}
