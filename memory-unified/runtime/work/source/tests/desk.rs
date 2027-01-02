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

#[test]
fn activation_view_projects_only_ambient_evidence_and_matches_snapshot_revision() {
    let f = Trial::new();
    let sourced = f.input(
        &[
            "--at",
            AT,
            "--source",
            "room",
            "original",
            "user",
            AT,
            "add",
            "a",
            "情景记忆",
            "海岸巡检",
            "入口",
            "有引号\"的公开线索",
        ],
        "只有来源库可见的对话",
    );
    assert!(
        sourced.status.success(),
        "{}",
        String::from_utf8_lossy(&sourced.stderr)
    );
    f.run(AT, &["append", "b", "#1", "独有禁提正文"]);
    f.run(
        AT,
        &["add", "c", "偏好记忆", "观测", "终点", "独立有效线索"],
    );
    f.run(AT, &["add", "d", "已过期记录"]);
    f.run(AT, &["add", "e", "已回收记录"]);
    f.run(AT, &["link", "ac", "#1", "#3", "direct", "合规联系"]);
    f.run(AT, &["link", "bc", "#2", "#3", "direct", "受保护联系"]);
    f.run(AT, &["mute", "mute_b", "#2"]);
    f.run(AT, &["expire", "expire_d", "#4", EXPIRES]);
    f.run(AT, &["trash", "trash_e", "#5"]);
    let ledger = fs::read(&f.file).unwrap();
    let snapshot = f.run(EXPIRES, &["snapshot"]);
    let (_, revision) = sections(&snapshot);
    let json = f.run(EXPIRES, &["activation-view"]);
    assert!(json.starts_with(&format!(r#"{{"revision":"{revision}","records":["#)));
    assert!(json.contains(r##""number":"#1","id":"a","text":"有引号\"的公开线索","ambient":true,"explicit":true,"muted":false"##));
    assert!(json.contains(r#""categories":["情景记忆"],"summaries":["有引号\"的公开线索"]"#));
    assert!(json.contains(r#""neighbors":[{"id":"c","weight":0.92}]"#));
    assert!(json.contains(r#""neighbors":[{"id":"a","weight":0.92}]"#));
    assert!(json.contains(r##""number":"#2","id":"b","text":"独有禁提正文","ambient":false,"explicit":true,"muted":true"##));
    assert_eq!(json.matches("独有禁提正文").count(), 1);
    assert_eq!(json.matches(r#""id":"b""#).count(), 1);
    assert!(!json.contains("只有来源库可见的对话"));
    assert!(!json.contains("已过期记录"));
    assert!(!json.contains("已回收记录"));
    assert_eq!(fs::read(&f.file).unwrap(), ledger);
}

#[test]
fn activation_view_does_not_reinstate_denied_edges_when_a_witness_is_muted() {
    let f = Trial::new();
    f.run(
        AT,
        &["add", "a", "情景记忆", "海岸巡检", "入口", "公开线索"],
    );
    f.run(
        AT,
        &["add", "b", "情景记忆", "海岸巡检", "入口", "独有禁提正文"],
    );
    f.run(
        AT,
        &["add", "c", "情景记忆", "另外一组", "终点", "独立有效线索"],
    );
    f.run(AT, &["link", "direct", "#1", "#3", "direct", "曾确认"]);
    assert!(
        f.run(AT, &["activation-view"])
            .contains(r#""neighbors":[{"id":"c","weight":0.92}]"#)
    );
    f.run(AT, &["link", "deny", "#2", "#3", "deny", "否认了旧关联"]);
    f.run(AT, &["mute", "mute_b", "#2"]);
    let json = f.run(AT, &["activation-view"]);
    assert_eq!(json.matches(r#""neighbors":[]"#).count(), 3);
}

#[test]
fn turn_view_only_returns_current_authorized_user_quotes_in_speech_order() {
    use memory_net::{ChatSource, timestamp, write_sourced};

    const EARLY: &str = "2026-01-03T05:00:00-05:00";
    const LATER: &str = "2026-01-03T19:00:00+08:00";
    let f = Trial::new();
    let write = |id, role, spoken, raw: &str, op: &[&str], via| {
        let mut source =
            ChatSource::select("session", id, role, timestamp(spoken).unwrap(), raw, None).unwrap();
        if let Some(via) = via {
            source = source.with_support(via).unwrap();
        }
        assert!(write_sourced(&f.file, timestamp(AT).unwrap(), id, op, source).unwrap());
    };
    let add = |id, role, spoken, raw| write(id, role, spoken, raw, &["add", "提炼正文"], None);
    add("old", "user", LATER, "更正前原话");
    add("muted", "user", LATER, "禁提原话");
    add("expired", "user", LATER, "过期原话");
    add("in_bin", "user", LATER, "回收原话");
    add("withdrawn", "user", LATER, "撤回原话");
    add("assistant", "assistant", LATER, "助手原话");
    add("premise", "user", LATER, "失效的依据原话");
    write(
        "dependent",
        "user",
        LATER,
        "缺失依据的原话",
        &["add", "基于过往的内容"],
        Some("premise"),
    );
    add("derived", "user", LATER, "失去推导依据的原话");
    write(
        "edited",
        "user",
        LATER,
        "更正后原话",
        &["revise", "old", "更正后提炼"],
        None,
    );
    add("earliest", "user", EARLY, "  原话\t\"\n\u{2028}🙂  ");
    f.run(AT, &["add", "unsourced", "无来源手记"]);
    f.run(AT, &["mute", "mute_now", "muted"]);
    f.run(AT, &["pin", "pin_muted", "muted"]);
    f.run(AT, &["expire", "expires", "expired", EXPIRES]);
    f.run(AT, &["trash", "put_in_bin", "in_bin"]);
    f.run(AT, &["derive", "bind", "derived", "premise"]);
    f.run(
        AT,
        &[
            "revise",
            "revised_premise",
            "premise",
            "依据更正但未绑定来源",
        ],
    );
    let plan = f.run(AT, &["plan", "withdrawn"]);
    let token = plan.lines().next().unwrap().strip_prefix("token ").unwrap();
    f.run(AT, &["redact", "cut", token, "--confirm", "withdrawn"]);

    let ledger = fs::read(&f.file).unwrap();
    let snapshot = f.run(EXPIRES, &["snapshot"]);
    let (_, revision) = sections(&snapshot);
    let earlier = f.run(AT, &["turn-view"]);
    assert!(earlier.contains("过期原话"));
    let actual = f.run(EXPIRES, &["turn-view"]);
    assert_eq!(actual.lines().count(), 1);
    assert_eq!(
        actual.trim_end(),
        format!(
            concat!(
                r#"{{"revision":"{0}","records":["#,
                r#"{{"id":"earliest","session":"session","message":"earliest","role":"user","at":"{1}","text":"  原话\u0009\"\u000a\u2028🙂  "}},"#,
                r#"{{"id":"edited","session":"session","message":"edited","role":"user","at":"{2}","text":"更正后原话"}}]}}"#,
            ),
            revision, EARLY, LATER,
        ),
    );
    let restored = f.run("2026-05-01T09:00:00+08:00", &["turn-view", "--history"]);
    assert_eq!(restored, actual);
    let late = f.run("2026-05-01T09:00:00+08:00", &["turn-view"]);
    assert_eq!(
        late.trim_end(),
        format!(r#"{{"revision":"{revision}","records":[]}}"#)
    );
    assert_eq!(ledger, fs::read(&f.file).unwrap());
}

#[test]
fn turn_view_retains_only_approved_bytes_and_refuses_invalid_reads() {
    let f = Trial::new();
    let missing = f.output(&["turn-view"]);
    assert!(!missing.status.success());
    assert!(missing.stdout.is_empty());
    let prefix = "未授权前缀";
    let excerpt = "第一段。中间已撤回。第二段。";
    let written = f.input(
        &[
            "--at",
            AT,
            "--source",
            "room",
            "message",
            "user",
            AT,
            "--span",
            &prefix.len().to_string(),
            &(prefix.len() + excerpt.len()).to_string(),
            "add",
            "original",
            excerpt,
        ],
        &format!("{prefix}{excerpt}未授权后缀"),
    );
    assert!(written.status.success(), "{written:?}");
    let spec = f
        .run(AT, &["locate", "original", "中间已撤回。"])
        .trim()
        .to_owned();
    let plan = f.run(AT, &["plan", &spec]);
    let token = plan.lines().next().unwrap().strip_prefix("token ").unwrap();
    f.run(AT, &["redact", "cut", token, "--confirm", &spec]);
    let snapshot = f.run(AT, &["snapshot"]);
    let (_, revision) = sections(&snapshot);
    assert_eq!(
        f.run(AT, &["turn-view"]).trim_end(),
        format!(
            concat!(
                r#"{{"revision":"{0}","records":["#,
                r#"{{"id":"cut_1","session":"room","message":"message","role":"user","at":"{1}","text":"第一段。"}},"#,
                r#"{{"id":"cut_2","session":"room","message":"message","role":"user","at":"{1}","text":"第二段。"}}]}}"#,
            ),
            revision, AT,
        ),
    );
    assert_rejected(
        f.output(&["--at", "2026-01-03T20:59:59+08:00", "turn-view"]),
        "查看时刻早于最新记录",
    );
    let wrong_args = f.output(&["--at", AT, "turn-view", "extra"]);
    assert!(!wrong_args.status.success());
    assert!(wrong_args.stdout.is_empty());
    fs::write(&f.file, b"corrupt test fixture\n").unwrap();
    let corrupt = f.output(&["turn-view"]);
    assert!(!corrupt.status.success());
    assert!(corrupt.stdout.is_empty());
}

#[test]
fn branch_meta_projects_only_current_authorized_ordinals_and_user_dates() {
    let f = Trial::new();
    let with_source = |id, role, date, summary| {
        let result = f.input(
            &[
                "--at",
                AT,
                "--source",
                "private_session",
                id,
                role,
                date,
                "add",
                id,
                "观鸟",
                summary,
                "细节",
                "海边活动记录",
            ],
            "不可返回的发言正文",
        );
        assert!(result.status.success(), "{result:?}");
    };
    with_source(
        "arabic",
        "user",
        "2026-01-02T23:45:00-05:00",
        "观鸟·第000013次",
    );
    with_source("chinese", "assistant", AT, "观鸟·第一百零二轮");
    with_source("withdrawn", "user", AT, "撤回·第33回");
    with_source("old_revision", "user", AT, "将更正·第30届");
    f.run(
        AT,
        &["revise", "corrected", "old_revision", "无原话来源的新版本"],
    );
    f.run(AT, &["add", "auto", "海边活动记录"]);
    f.run(
        AT,
        &["add", "fullwidth", "观鸟", "第００８届", "细节", "记录"],
    );
    f.run(
        AT,
        &["add", "ambiguous", "观鸟", "第2场和第三期", "细节", "记录"],
    );
    f.run(AT, &["add", "zero", "观鸟", "第0000次", "细节", "记录"]);
    f.run(
        AT,
        &["add", "chapter", "观鸟", "第15章", "第66回", "第22次"],
    );
    f.run(AT, &["add", "r_100", "无明确场次"]);
    f.run(
        AT,
        &["append", "append", "withdrawn", "补记本身没有原始概括"],
    );
    f.run(AT, &["add", "muted", "观鸟", "第7场", "细节", "记录"]);
    f.run(AT, &["add", "expired", "观鸟", "第9期", "细节", "记录"]);
    f.run(AT, &["add", "trashed", "观鸟", "第32回", "细节", "记录"]);
    f.run(AT, &["add", "depends", "观鸟", "第31期", "细节", "记录"]);
    f.run(AT, &["derive", "proof", "depends", "muted"]);
    f.run(AT, &["mute", "m", "muted"]);
    f.run(AT, &["expire", "e", "expired", EXPIRES]);
    f.run(AT, &["trash", "t", "trashed"]);
    let plan = f.run(AT, &["plan", "withdrawn"]);
    let token = plan.lines().next().unwrap().strip_prefix("token ").unwrap();
    f.run(AT, &["redact", "cut", token, "--confirm", "withdrawn"]);

    let ledger = fs::read(&f.file).unwrap();
    let snapshot = f.run(EXPIRES, &["snapshot"]);
    let (_, revision) = sections(&snapshot);
    assert_eq!(
        f.run(EXPIRES, &["branch-meta"]),
        format!(
            concat!(
                r#"{{"revision":"{}","records":["#,
                r#"{{"id":"ambiguous","ordinal":null,"source_date":null}},"#,
                r#"{{"id":"append","ordinal":null,"source_date":null}},"#,
                r#"{{"id":"arabic","ordinal":13,"source_date":"2026-01-02"}},"#,
                r#"{{"id":"auto","ordinal":null,"source_date":null}},"#,
                r#"{{"id":"chapter","ordinal":null,"source_date":null}},"#,
                r#"{{"id":"chinese","ordinal":102,"source_date":null}},"#,
                r#"{{"id":"corrected","ordinal":null,"source_date":null}},"#,
                r#"{{"id":"fullwidth","ordinal":8,"source_date":null}},"#,
                r#"{{"id":"r_100","ordinal":null,"source_date":null}},"#,
                r#"{{"id":"zero","ordinal":null,"source_date":null}}]}}"#,
                "\n",
            ),
            revision,
        ),
    );
    assert!(
        f.run("2026-08-04T12:30:00+08:00", &["branch-meta"])
            .contains(r#""records":[]"#)
    );
    assert_rejected(
        f.output(&["--at", "2026-01-03T20:59:59+08:00", "branch-meta"]),
        "查看时刻早于最新记录",
    );
    assert_eq!(ledger, fs::read(&f.file).unwrap());
}

#[test]
fn event_view_joins_sibling_evidence_without_emitting_muted_roots_or_retired_text() {
    let f = Trial::new();
    f.run(AT, &["add", "old", "项目记忆", "进度", "日期", "旧工期"]);
    f.run(AT, &["append", "side", "#1", "工地记录"]);
    f.run(AT, &["append", "extra", "#1", "进度确认"]);
    f.run(AT, &["mute", "m", "#1"]);
    let bytes = fs::read(&f.file).unwrap();
    let s = f.run(AT, &["event-view"]);
    assert!(s.contains(r#"["extra","side"]"#));
    assert!(!s.contains("old") && !s.contains("工地记录") && !s.contains("旧工期"));
    assert_eq!(bytes, fs::read(&f.file).unwrap());
    f.run(AT, &["trash", "a", "#3"]);
    assert!(!f.run(AT, &["event-view"]).contains("extra"));
}

#[test]
fn cold_paths_follow_live_proof_and_reading_never_reheats_or_restores() {
    let f = Trial::new();
    let later = "2026-08-04T12:30:00+08:00";
    f.run(AT, &["add", "a", "小城的斜坡上有一座哨塔"]);
    f.run(AT, &["add", "b", "哨塔靠海的窗户最近在维修"]);
    f.run(AT, &["add", "c", "去哨塔先到北门排队"]);
    f.run(AT, &["derive", "r", "c", "a+b"]);
    f.run(AT, &["link", "care", "id:a", "id:b", "direct", "同次看塔"]);
    let before = fs::read(&f.file).unwrap();
    let v = f.run(later, &["wake-view"]);
    assert!(v.contains(r#""ambient":false"#));
    assert!(v.contains("维修") && v.contains("排队") && v.contains("0.92"));
    assert_eq!(v, f.run(later, &["wake-view"]));
    assert_eq!(before, fs::read(&f.file).unwrap());
    f.run(later, &["mute", "mb", "b"]);
    let masked = f.run(later, &["wake-view"]);
    assert!(masked.contains("斜坡") && !masked.contains("维修") && !masked.contains("排队"));
    assert!(!masked.contains("0.92"));
    f.run(later, &["trash", "ta", "a"]);
    assert!(f.run(later, &["wake-view"]).contains(r#""records":[]"#));
}
