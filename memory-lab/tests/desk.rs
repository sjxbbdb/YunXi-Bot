use std::{
    fs,
    io::Write,
    path::PathBuf,
    process::{Command, Output, Stdio},
    sync::atomic::{AtomicUsize, Ordering},
};

const AT: &str = "2026-01-03T21:00:00+08:00";
const EXPIRES: &str = "2026-01-04T09:00:00+08:00";

struct Trial {
    dir: PathBuf,
    file: PathBuf,
}

impl Trial {
    fn new() -> Self {
        static SEQUENCE: AtomicUsize = AtomicUsize::new(0);
        let parent = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../data/acceptance");
        fs::create_dir_all(&parent).unwrap();
        let dir = parent.join(format!(
            "memory-net-desk-{}-{}",
            std::process::id(),
            SEQUENCE.fetch_add(1, Ordering::Relaxed)
        ));
        fs::create_dir(&dir).unwrap();
        let file = dir.join("fictional.mem");
        Self { dir, file }
    }

    fn output(&self, args: &[&str]) -> Output {
        self.command(args).output().unwrap()
    }

    fn command(&self, args: &[&str]) -> Command {
        let mut command = Command::new(env!("CARGO_BIN_EXE_memory-net"));
        command.arg(&self.file).args(args);
        command
    }

    fn input(&self, args: &[&str], text: &str) -> Output {
        let mut child = self
            .command(args)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        child
            .stdin
            .take()
            .unwrap()
            .write_all(text.as_bytes())
            .unwrap();
        child.wait_with_output().unwrap()
    }

    fn run(&self, at: &str, args: &[&str]) -> String {
        let mut command = vec!["--at", at];
        command.extend_from_slice(args);
        let output = self.output(&command);
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
        assert!(output.stderr.is_empty());
        String::from_utf8(output.stdout).unwrap()
    }
}

impl Drop for Trial {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.dir);
    }
}

fn sections(output: &str) -> ([&str; 3], &str) {
    let (records, rest) = output
        .strip_prefix("{\"records\":[")
        .unwrap()
        .split_once("],\"bin\":[")
        .unwrap();
    let (bin, rest) = rest.split_once("],\"expired\":[").unwrap();
    let (expired, revision) = rest.split_once("],\"revision\":\"").unwrap();
    let (revision, _) = revision.split_once("\",\"fragments\":[").unwrap();
    assert!(!revision.is_empty());
    ([records, bin, expired], revision)
}

#[test]
fn snapshot_reports_the_query_view_and_both_management_sections_without_history() {
    let f = Trial::new();
    f.run(AT, &["add", "a", "会到期的依据"]);
    f.run(AT, &["add", "b", "缺少依据后不可检索"]);
    f.run(AT, &["add", "c", "应留在回收站"]);
    f.run(AT, &["add", "d", "旧版本正文"]);
    f.run(
        AT,
        &["revise", "new_d", "#4", "引号\"\\路径</script>\u{2028}句末"],
    );
    f.run(AT, &["classify", "tag", "new_d", "情景记忆+偏好记忆"]);
    f.run(AT, &["add", "e", "已永久撤回的正文"]);
    f.run(AT, &["trash", "trash_c", "#3"]);
    f.run(AT, &["derive", "rule", "#2", "a"]);
    f.run(AT, &["expire", "expire_a", "#1", EXPIRES]);
    let plan = f.run(AT, &["plan", "e"]);
    let token = plan.lines().next().unwrap().strip_prefix("token ").unwrap();
    f.run(AT, &["redact", "redact_e", token, "--confirm", "e"]);

    let ledger = fs::read(&f.file).unwrap();
    let snapshot = f.run(EXPIRES, &["snapshot"]);
    let ([records, bin, expired], revision) = sections(&snapshot);
    assert_eq!(snapshot.lines().count(), 1);
    assert!(!snapshot.contains('\u{2028}'));
    assert_eq!(
        records,
        r##"{"id":"new_d","number":"#4","text":"引号\"\\路径\u003c/script>\u2028句末","at":"2026-01-03T21:00:00+08:00","tags":"偏好记忆+情景记忆"}"##,
    );
    assert!(bin.contains(r##""id":"c","number":"#3","text":"应留在回收站""##));
    assert!(expired.contains(r##""id":"a","number":"#1","text":"会到期的依据""##));
    assert!(expired.contains(r##""id":"b","number":"#2","text":"缺少依据后不可检索""##));
    assert!(!snapshot.contains("旧版本正文"));
    assert!(!snapshot.contains("已永久撤回的正文"));
    let earlier = f.run(AT, &["snapshot"]);
    let ([earlier_records, earlier_bin, earlier_expired], earlier_revision) = sections(&earlier);
    assert!(earlier_records.contains("会到期的依据"));
    assert_eq!(bin, earlier_bin);
    assert!(earlier_expired.is_empty());
    assert_eq!(revision, earlier_revision);
    assert_eq!(ledger, fs::read(&f.file).unwrap());
}

#[test]
fn snapshot_revision_tracks_history_even_when_visible_rows_are_identical() {
    let f = Trial::new();
    f.run(AT, &["create"]);
    let empty = f.run(AT, &["snapshot"]);
    let (rows, _) = sections(&empty);
    assert_eq!(rows, ["", "", ""]);
    let local = f.output(&["snapshot"]);
    assert!(local.status.success());
    assert_eq!(local.stdout, empty.as_bytes());

    f.run(AT, &["add", "a", "同一个正文"]);
    let initial = f.run(AT, &["snapshot"]);
    f.run(AT, &["vote", "v", "a", "+"]);
    let updated = f.run(AT, &["snapshot"]);
    let (previous_rows, previous_revision) = sections(&initial);
    let (current_rows, current_revision) = sections(&updated);
    assert_eq!(previous_rows, current_rows);
    assert_ne!(previous_revision, current_revision);
    assert_eq!(updated, f.run(AT, &["snapshot"]));
}

#[test]
fn bin_snapshot_uses_the_latest_successful_trash_time_across_corrections_and_restores() {
    const CORRECTED: &str = "2026-01-04T08:00:00+08:00";
    const FIRST_TRASH: &str = "2026-01-04T01:15:00+00:00";
    const RESTORED: &str = "2026-01-04T10:00:00+08:00";
    const SECOND_TRASH: &str = "2026-01-05T08:30:00+08:00";
    const RETRY: &str = "2026-01-05T09:00:00+08:00";
    let f = Trial::new();
    f.run(AT, &["add", "a", "原记忆"]);
    f.run(CORRECTED, &["revise", "corrected", "#1", "更正后"]);
    assert_rejected(
        f.output(&["--at", FIRST_TRASH, "trash", "stale", "a"]),
        "记录状态或版本已变",
    );
    f.run(FIRST_TRASH, &["trash", "first", "#1"]);
    let first = f.run(FIRST_TRASH, &["snapshot"]);
    let ([records, bin, expired], _) = sections(&first);
    assert_eq!(records, "");
    assert_eq!(expired, "");
    assert!(bin.contains(r##""id":"corrected","number":"#1""##));
    assert!(bin.contains(&format!(r#""at":"{CORRECTED}""#)));
    assert!(bin.contains(&format!(r#""trashedAt":"{FIRST_TRASH}""#)));

    f.run(RESTORED, &["restore", "restore", "corrected"]);
    let restored = f.run(RESTORED, &["snapshot"]);
    let ([records, bin, _], _) = sections(&restored);
    assert!(bin.is_empty());
    assert!(records.contains(r#""id":"corrected""#));
    assert!(!restored.contains("trashedAt"));

    f.run(SECOND_TRASH, &["trash", "second", "corrected"]);
    assert_eq!(
        f.run(FIRST_TRASH, &["trash", "first", "#1"]),
        "相同消息已存在，未重复写入\n"
    );
    assert_rejected(
        f.output(&["--at", RETRY, "trash", "again", "corrected"]),
        "记录状态或版本已变",
    );
    let ledger = fs::read(&f.file).unwrap();
    let second = f.run(RETRY, &["snapshot"]);
    let ([_, bin, _], _) = sections(&second);
    assert!(bin.contains(&format!(r#""at":"{CORRECTED}""#)));
    assert!(bin.contains(&format!(r#""trashedAt":"{SECOND_TRASH}""#)));
    assert!(!bin.contains(FIRST_TRASH));
    assert_eq!(ledger, fs::read(&f.file).unwrap());
}

#[test]
fn bin_snapshot_reads_trash_times_from_legacy_number_references() {
    let f = Trial::new();
    let old_ledger = format!("memory-net\t1\n{AT}\ta\tadd\t旧版记录\n{EXPIRES}\tt\ttrash\t#+1\n");
    fs::write(&f.file, &old_ledger).unwrap();
    let snapshot = f.run(EXPIRES, &["snapshot"]);
    let ([_, bin, _], _) = sections(&snapshot);
    assert!(bin.contains(r##""id":"a","number":"#1""##));
    assert!(bin.contains(&format!(r#""trashedAt":"{EXPIRES}""#)));
    assert_eq!(old_ledger, fs::read_to_string(&f.file).unwrap());
}

#[test]
fn snapshot_refuses_missing_corrupt_future_or_unexpected_inputs() {
    let f = Trial::new();
    let missing = f.output(&["snapshot"]);
    assert!(!missing.status.success());
    assert!(missing.stdout.is_empty());
    assert!(!f.file.exists());
    f.run(EXPIRES, &["add", "a", "较晚的记录"]);
    let ledger = fs::read(&f.file).unwrap();
    for args in [
        &["--at", AT, "snapshot"][..],
        &["--at", "bad-time", "snapshot"],
        &["snapshot", "--confirm"],
    ] {
        let result = f.output(args);
        assert!(!result.status.success());
        assert!(result.stdout.is_empty());
        assert_eq!(ledger, fs::read(&f.file).unwrap());
    }
    fs::write(&f.file, b"corrupt test fixture\n").unwrap();
    let corrupt = f.output(&["snapshot"]);
    assert!(!corrupt.status.success());
    assert!(corrupt.stdout.is_empty());
}

fn assert_rejected(output: Output, diagnostic: &str) {
    assert!(!output.status.success());
    assert!(output.stdout.is_empty());
    let error = String::from_utf8_lossy(&output.stderr);
    assert!(error.contains(diagnostic), "{error}");
}

#[test]
fn conditional_writes_compare_the_full_ledger_before_running_existing_operations() {
    let f = Trial::new();
    f.run(AT, &["add", "a", "记录"]);
    let snapshot = f.run(AT, &["snapshot"]);
    let (rows, old) = sections(&snapshot);
    f.run(AT, &["vote", "v", "a", "+"]);
    let current = f.run(AT, &["snapshot"]);
    let (current_rows, revision) = sections(&current);
    assert_eq!(rows, current_rows);
    let ledger = fs::read(&f.file).unwrap();
    assert_rejected(
        f.output(&["--at", AT, "--if-revision", old, "trash", "move", "#1"]),
        "记录库版本已变化",
    );
    assert_eq!(ledger, fs::read(&f.file).unwrap());
    assert_eq!(
        f.run(AT, &["--if-revision", revision, "trash", "move", "#1"]),
        "已记录\n"
    );
    let written = f.run(AT, &["snapshot"]);
    let (written_rows, written_revision) = sections(&written);
    assert!(written_rows[0].is_empty());
    assert!(written_rows[1].contains("\"id\":\"a\""));
    assert_rejected(
        f.output(&["--at", AT, "--if-revision", revision, "trash", "move", "#1"]),
        "记录库版本已变化",
    );

    assert_eq!(
        f.run(
            AT,
            &["--if-revision", written_revision, "trash", "move", "#1"]
        ),
        "相同消息已存在，未重复写入\n"
    );
    assert_eq!(written, f.run(AT, &["snapshot"]));
}

#[test]
fn conditional_sourced_writes_commit_only_with_the_latest_snapshot() {
    let f = Trial::new();
    f.run(AT, &["create"]);
    let initial = f.run(AT, &["snapshot"]);
    let (_, revision) = sections(&initial);
    let add = |id, expected| {
        f.input(
            &[
                "--at",
                AT,
                "--if-revision",
                expected,
                "--source",
                "room",
                id,
                "user",
                AT,
                "add",
                id,
                "提炼正文",
            ],
            "临时原话",
        )
    };
    let written = add("record", revision);
    assert!(
        written.status.success(),
        "{}",
        String::from_utf8_lossy(&written.stderr)
    );
    assert!(f.run(AT, &["source", "record"]).contains("临时原话"));
    let ledger = fs::read(&f.file).unwrap();
    assert_rejected(add("other", revision), "记录库版本已变化");
    assert_eq!(ledger, fs::read(&f.file).unwrap());
}

#[test]
fn conditional_option_requires_an_existing_library_and_a_ledger_write() {
    let f = Trial::new();
    f.run(AT, &["create"]);
    let initial = f.run(AT, &["snapshot"]);
    let (_, revision) = sections(&initial);
    let ledger = fs::read(&f.file).unwrap();
    for op in ["create", "destroy", "talk", "snapshot", "status"] {
        assert_rejected(
            f.output(&["--at", AT, "--if-revision", revision, op]),
            "--if-revision 仅用于写入操作",
        );
        assert_eq!(ledger, fs::read(&f.file).unwrap());
    }
    assert_rejected(
        f.output(&["--at", AT, "--if-revision"]),
        "--if-revision 需要快照版本",
    );
    fs::remove_file(&f.file).unwrap();
    assert_rejected(
        f.output(&[
            "--at",
            AT,
            "--if-revision",
            revision,
            "add",
            "a",
            "不能重建",
        ]),
        "记录库不存在",
    );
    assert!(!f.file.exists());
    assert_eq!(fs::read_dir(&f.dir).unwrap().count(), 0);
}

#[test]
fn competing_conditional_writes_cannot_both_use_the_same_snapshot() {
    let f = Trial::new();
    f.run(AT, &["create"]);
    let initial = f.run(AT, &["snapshot"]);
    let (_, revision) = sections(&initial);
    let spawn = |id| {
        f.command(&["--at", AT, "--if-revision", revision, "add", id, "模拟写入"])
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap()
    };
    let first = spawn("first");
    let second = spawn("second");
    let results = [
        first.wait_with_output().unwrap(),
        second.wait_with_output().unwrap(),
    ];
    assert_eq!(
        results
            .iter()
            .filter(|output| output.status.success())
            .count(),
        1,
        "{results:?}"
    );
    let snapshot = f.run(AT, &["snapshot"]);
    let (rows, _) = sections(&snapshot);
    assert_eq!(rows[0].matches("\"number\":").count(), 1);
}

#[test]
fn snapshot_fragment_metadata_only_covers_visible_source_excerpts() {
    let f = Trial::new();
    let sourced = |id, message, text, span: Option<(&str, &str)>, raw| {
        let mut args = vec!["--at", AT, "--source", "room", message, "user", AT];
        if let Some((start, end)) = span {
            args.extend(["--span", start, end]);
        }
        args.extend(["add", id, text]);
        let output = f.input(&args, raw);
        assert!(
            output.status.success(),
            "{}",
            String::from_utf8_lossy(&output.stderr)
        );
    };
    sourced(
        "split",
        "origin",
        "甲地点秘密乙地点",
        None,
        "甲地点秘密乙地点",
    );
    sourced(
        "expire",
        "expired_message",
        "到期摘要",
        Some(("0", "6")),
        "过期原话剩余字节",
    );
    sourced(
        "trash",
        "trashed_message",
        "回收站摘要",
        Some(("0", "6")),
        "回收原话剩余字节",
    );
    sourced("full", "full_message", "全文摘要", None, "全文原话");
    let plan = f.run(AT, &["plan", "split@9..15"]);
    let token = plan.lines().next().unwrap().strip_prefix("token ").unwrap();
    f.run(AT, &["redact", "cut", token, "--confirm", "split@9..15"]);
    f.run(AT, &["expire", "expiry", "expire", EXPIRES]);
    f.run(AT, &["trash", "move", "#3"]);

    let snapshot = f.run(EXPIRES, &["snapshot"]);
    let (_, fragments) = snapshot.split_once(",\"fragments\":[").unwrap();
    assert_eq!(
        fragments,
        concat!(
            r#"{"id":"cut_1","session":"room","message":"origin","start":"0","end":"9"},"#,
            r#"{"id":"cut_2","session":"room","message":"origin","start":"15","end":"24"}]}"#,
            "\n"
        )
    );
    for never_logged in ["秘密", "过期原话", "回收原话", "全文原话"] {
        assert!(!snapshot.contains(never_logged));
    }
}
