//! Cross-process acceptance of the boundary between a note and a quotation.
use std::{
    fs,
    io::Write,
    path::PathBuf,
    process::{Command, Stdio},
};
const T: &str = "2027-01-04T19:21:00+08:00";
const U: &str = "2027-01-04T21:10:00+08:00";
const V: &str = "2027-01-04T21:15:00+08:00";
const SRC: &[&str] = &["--source", "room", "turn1", "user", T];
struct Trial(PathBuf);
impl Trial {
    fn new() -> Self {
        use std::sync::atomic::{AtomicUsize, Ordering};
        static N: AtomicUsize = AtomicUsize::new(0);
        let dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"))
            .join("../data/acceptance/memory-source-tests");
        fs::create_dir_all(&dir).unwrap();
        let p = dir.join(format!(
            "{}-{}-{}",
            std::process::id(),
            N.fetch_add(1, Ordering::Relaxed),
            chrono::Utc::now().timestamp_nanos_opt().unwrap()
        ));
        fs::create_dir(&p).unwrap();
        Self(p)
    }
    fn db(&self) -> PathBuf {
        self.0.join("trial.mem")
    }
    fn send(&self, cmd: &[&str], raw: &str, ok: bool) -> String {
        let snapshot = fs::read(self.db()).ok();
        let mut p = Command::new(env!("CARGO_BIN_EXE_memory-net"))
            .arg(self.db())
            .args(cmd)
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::piped())
            .spawn()
            .unwrap();
        let _ = p.stdin.take().unwrap().write_all(raw.as_bytes());
        let r = p.wait_with_output().unwrap();
        assert_eq!(
            r.status.success(),
            ok,
            "{cmd:?} {}",
            String::from_utf8_lossy(&r.stderr)
        );
        if !ok {
            assert_eq!(r.status.code(), Some(1));
            assert_eq!(snapshot, fs::read(self.db()).ok());
        }
        String::from_utf8(r.stdout).unwrap()
    }
    fn read(&self, cmd: &[&str]) -> String {
        self.send(&[&["--at", V][..], cmd].concat(), "", true)
    }
    fn write(&self, cmd: &[&str], raw: &str, ok: bool) -> String {
        self.send(&[&["--at", U][..], SRC, cmd].concat(), raw, ok)
    }
}
impl Drop for Trial {
    fn drop(&mut self) {
        let _ = fs::remove_dir_all(&self.0);
    }
}

#[test]
fn quoted_words_are_exact_and_never_ranked_as_notes() {
    let f = Trial::new();
    let raw = "  原话 QZ-778\t他问 \"行吗\"？\r\n晚半小时。 🦆  ";
    f.write(&["add", "a", "约定在观潮台两点半会合"], raw, true);
    let snapshot = fs::read(f.db()).unwrap();
    let q = f.read(&["source", "#1"]);
    assert!(
        q.contains(r#""text":"  原话 QZ-778\u0009他问 \"行吗\"？\u000d\u000a晚半小时。 🦆  ""#),
        "{q}"
    );
    assert_eq!(q, f.read(&["source", "a"]));
    let results = f.read(&["search", "观潮台"]);
    assert!(
        results.contains("[记忆]")
            && results.contains("#1")
            && results.contains("turn1")
            && !results.contains("QZ-778")
    );
    assert!(!f.read(&["deep", "QZ-778"]).contains("#1"));
    for cmd in [&["get", "#1"][..], &["history", "a"]] {
        let text = f.read(cmd);
        assert!(text.contains("用户原话") && text.contains("QZ-778") && text.contains("两点半"));
    }
    assert!(!f.read(&["export"]).contains("QZ-778"));
    assert_eq!(snapshot, fs::read(f.db()).unwrap());
}
#[test]
fn a_version_only_quotes_its_own_source_and_withdrawal_covers_its_chain() {
    let f = Trial::new();
    f.write(&["add", "a", "老码头两点"], "先在原地等。", true);
    f.send(
        &[
            "--at",
            V,
            "--source",
            "room",
            "turn2",
            "assistant",
            U,
            "revise",
            "b",
            "#1",
            "观潮台两点半",
        ],
        "我把时刻重新算过。",
        true,
    );
    f.send(&["source", "a"], "", false);
    let current = f.read(&["get", "#1"]);
    assert!(
        !current.contains("原地") && current.contains("助手原话") && !current.contains("用户原话")
    );
    let h = f.read(&["history", "a"]);
    assert!(h.contains("用户原话") && h.contains("助手原话"));
    f.read(&["trash", "c", "#1"]);
    for op in ["source", "history", "get"] {
        for id in ["a", "b", "#1"] {
            f.send(&[op, id], "", false);
        }
    }
    assert!(!f.read(&["bin"]).contains("重新算过"));
    f.read(&["restore", "d", "#1"]);
    assert_eq!(f.read(&["history", "a"]), h);
    f.read(&["forget", "e", "#1"]);
    for op in ["source", "history", "get"] {
        f.send(&[op, "b"], "", false);
    }
}
#[test]
fn repeated_events_match_the_source_too_and_malformed_writes_leave_no_trace() {
    let f = Trial::new();
    let cmd = ["add", "a", "约在河边"];
    f.write(&cmd, "原始措辞", true);
    let bytes = fs::read(f.db()).unwrap();
    assert!(f.write(&cmd, "原始措辞", true).contains("未重复"));
    assert_eq!(fs::read(f.db()).unwrap(), bytes);
    f.write(&cmd, "换一句话", false);
    f.send(&["--at", U, "add", "a", "约在河边"], "", false);
    f.write(&["add", "b", "另一条"], "伪造的同一消息", false);
    f.write(&["trash", "bad", "#1"], "原始措辞", false);
    f.write(&["--span", "0", "1", "add", "b", "错误"], "原始措辞", false);
    f.send(
        &[
            "--at", T, "--source", "room", "t", "user", U, "add", "future", "未来",
        ],
        "还没说过",
        false,
    );
    f.send(
        &[
            "--at", U, "--source", "room", "t", "system", T, "add", "x", "非法",
        ],
        "没权限",
        false,
    );
    f.read(&["revise", "plain", "#1", "普通更正"]);
    f.send(&["source", "#1"], "", false);
    assert!(!f.read(&["get", "#1"]).contains("原始措辞"));
}
#[test]
fn one_turn_can_support_disjoint_records_without_quoting_its_sibling() {
    let f = Trial::new();
    let full = "西瓜咖啡";
    f.write(&["--span", "0", "6", "add", "a", "甲吃水果"], full, true);
    f.write(&["--span", "6", "12", "add", "b", "乙点饮料"], full, true);
    f.send(&["--at", U, "forget", "del", "a"], "", true);
    assert!(f.read(&["source", "#2"]).contains("咖啡"));
    assert!(!f.read(&["history", "#2"]).contains("西瓜"));
    f.write(&["add", "dup", "不该复活"], full, false);
    f.write(&["--span", "0", "6", "add", "dup", "不该复活"], full, false);
}
#[test]
fn v1_and_v2_upgrade_only_on_a_valid_sourced_write_and_conflicts_fail_closed() {
    for version in [1, 2] {
        let f = Trial::new();
        if version == 1 {
            fs::write(f.db(), format!("memory-net\t1\n{T}\told\tadd\t旧记录\n")).unwrap();
        } else {
            f.send(&["--at", T, "add", "old", "旧记录"], "", true);
        }
        let before = fs::read(f.db()).unwrap();
        let bak = f.0.join(format!("trial.mem.v{version}.bak"));
        f.send(&["source", "old"], "", false);
        assert!(f.read(&["get", "old"]).contains("未绑定"));
        f.write(&["add", "new", "新记录"], "", false);
        assert!(!bak.exists());
        fs::write(&bak, "其他备份").unwrap();
        f.write(&["add", "new", "新记录"], "同意保留的原话", false);
        assert_eq!(fs::read_to_string(&bak).unwrap(), "其他备份");
        fs::remove_file(&bak).unwrap();
        f.write(&["add", "new", "新记录"], "同意保留的原话", true);
        assert!(
            fs::read_to_string(f.db())
                .unwrap()
                .starts_with("memory-net\t3\t")
        );
        assert_eq!(before, fs::read(&bak).unwrap());
        f.send(&["source", "old"], "", false);
        assert!(f.read(&["source", "#2"]).contains("同意保留的原话"));
        assert!(f.read(&["get", "#1"]).contains("旧记录"));
    }
}

#[test]
fn direct_quotation_pins_the_version_and_speaker_and_preserves_punctuation() {
    let f = Trial::new();
    let raw = "她刚回我，“请带上样品”。就这一次哈。";
    f.write(&["add", "one", "这次会议例外需要样品"], raw, true);
    let q = f.read(&["quote", "one", "user"]);
    assert!(q.ends_with(&format!("\n\n{raw}")), "{q}");
    assert!(q.contains("用户原话") && q.contains("整条") && q.contains(T));
    for key in [["quote", "#1", "user"], ["quote", "one", "assistant"]] {
        f.send(&key, "", false);
    }
    f.read(&["revise", "two", "one", "会议不用样品"]);
    for key in ["one", "two"] {
        f.send(&["quote", key, "user"], "", false);
    }
}

#[test]
fn a_retained_fragment_keeps_the_first_timestamp_and_never_reopens_the_rest() {
    let f = Trial::new();
    let raw = "送个相册，藏在树下。";
    f.write(&["add", "all", "相册藏在树下"], raw, true);
    f.write(
        &["--span", "0", "12", "add", "keep", "礼物是相册"],
        raw,
        true,
    );
    f.read(&["forget", "withdraw", "all"]);
    let q = f.read(&["quote", "keep", "user"]);
    assert!(q.contains(T) && !q.contains(U) && q.contains("片段"));
    assert!(q.ends_with("\n\n送个相册") && !q.contains("树下"));
    f.send(&["quote", "all", "user"], "", false);
    f.read(&["trash", "pause", "keep"]);
    f.send(&["quote", "keep", "user"], "", false);
    f.read(&["restore", "resume", "keep"]);
    assert_eq!(q, f.read(&["quote", "keep", "user"]));
}

#[test]
fn source_conflicts_and_corrupt_v3_rows_fail_without_falling_back_to_notes() {
    let f = Trial::new();
    f.write(&["add", "m", "花盆"], "盆", true);
    f.send(
        &[
            "--at",
            U,
            "--source",
            "room",
            "turn1",
            "user",
            "2027-01-04T11:21:00Z",
            "add",
            "m",
            "花盆",
        ],
        "盆",
        false,
    );
    let good = fs::read_to_string(f.db()).unwrap();
    let field = good.lines().nth(1).unwrap().split('\t').next().unwrap();
    for bad in [
        good.replace(field, "-"),
        good.replace(field, &format!("{field}0")),
        good.replace(field, &field.replace("|user|", "|system|")),
        good.replace("|0|3|3|", "|0|2|3|"),
        good.replace("sources\t0\t0", "sources\t1\t0"),
        good.replace("sources\t0\t0", "sources\t0\t1"),
    ] {
        assert_ne!(good, bad);
        fs::write(f.db(), bad).unwrap();
        f.send(&["source", "m"], "", false);
        f.send(&["status"], "", false);
    }
}

#[test]
fn v1_prefix_inside_v2_and_both_backups_survive_v3_and_plain_writes() {
    let f = Trial::new();
    let v1 = format!("memory-net\t1\n{T}\tv1\tadd\t从前的记忆\n");
    fs::write(f.db(), &v1).unwrap();
    f.send(&["--at", T, "add", "v2", "分类后的记忆"], "", true);
    let v2 = fs::read_to_string(f.db()).unwrap();
    f.write(&["add", "v3", "有来源的记忆"], "我这样说过。", true);
    f.read(&["append", "plain", "#3", "普通补充正文"]);
    let v3 = fs::read_to_string(f.db()).unwrap();
    assert!(v3.starts_with("memory-net\t3\tsources\t1\t2\n"));
    assert!(
        v3.split_once('\n')
            .unwrap()
            .1
            .starts_with(v2.split_once('\n').unwrap().1)
    );
    assert_eq!(
        fs::read_to_string(f.0.join("trial.mem.v1.bak")).unwrap(),
        v1
    );
    assert_eq!(
        fs::read_to_string(f.0.join("trial.mem.v2.bak")).unwrap(),
        v2
    );
    for id in ["#1", "#2", "#4"] {
        f.send(&["source", id], "", false);
    }
    assert!(f.read(&["source", "#3"]).contains("我这样说过。"));
}

#[test]
fn history_preview_points_to_an_accessible_command_for_the_superseded_source() {
    let f = Trial::new();
    f.write(
        &["add", "old", "签售安排在紫竹文化中心。"],
        "去紫竹吧。",
        true,
    );
    f.read(&["revise", "latest", "old", "签售改到古城客厅。"]);
    let hit = f.read(&["search", "紫竹文化中心最初是怎么说的？"]);
    assert!(
        hit.contains("history old") && !hit.contains("source old"),
        "{hit}"
    );
    assert!(!hit.contains("去紫竹吧。") && f.read(&["history", "old"]).contains("去紫竹吧。"));
}

#[test]
fn evidence_preserves_multiple_speakers_without_rebinding_or_reviving_a_withdrawn_record() {
    let f = Trial::new();
    let raw = "先约两点吧。";
    f.write(&["add", "plan", "两点出发"], raw, true);
    f.send(
        &[
            "--at",
            U,
            "--source",
            "room",
            "t2",
            "assistant",
            U,
            "add",
            "idea",
            "建议改到观潮台",
        ],
        "我们改去观潮台？",
        true,
    );
    let revise = |ids: &str, ok| {
        f.send(
            &[
                "--at",
                V,
                "--source",
                "room",
                "t3",
                "user",
                V,
                "--via",
                ids,
                "revise",
                "changed",
                "plan",
                "两点半在观潮台出发",
            ],
            "行，晚半小时。",
            ok,
        )
    };
    for bad in ["idea,unknown", "plan,plan", "#1", "idea,", "changed"] {
        revise(bad, false);
    }
    revise("plan,idea", true);
    assert!(revise("plan,idea", true).contains("未重复"));
    revise("plan", false);
    let quote = f.read(&["quote", "changed", "user"]);
    assert!(quote.ends_with("行，晚半小时。") && !quote.contains("两点"));
    let proof = f.read(&["evidence", "#1"]);
    assert!(
        proof.contains(raw)
            && proof.contains("我们改去观潮台？")
            && proof.contains("行，晚半小时。")
    );
    assert!(proof.contains("assistant") && proof.contains("historical"));
    f.read(&["trash", "del", "idea"]);
    let proof = f.read(&["evidence", "changed"]);
    assert!(proof.contains(raw) && !proof.contains("我们改去观潮台？") && !proof.contains("idea"));
    f.read(&["restore", "back", "idea"]);
    f.read(&["revise", "other", "idea", "另一个地点"]);
    let proof = f.read(&["evidence", "changed"]);
    assert!(proof.contains("我们改去观潮台？") && !proof.contains("另一个地点"));
    f.read(&["forget", "end", "other"]);
    assert!(
        !f.read(&["evidence", "changed"])
            .contains("我们改去观潮台？")
    );
    f.read(&["trash", "done", "changed"]);
    f.send(&["evidence", "changed"], "", false);
}
