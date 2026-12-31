//! Write-time classification uses the same book, file and interactive entry points.
use memory_net::{Book, load, timestamp, write_one};
use std::{fs, path::PathBuf};
fn at() -> memory_net::Time {
    timestamp("2026-12-29T09:00:00+08:00").unwrap()
}
fn names(b: &Book, k: &str) -> Vec<String> {
    let mut v = b.get(k).unwrap().categories.to_vec();
    v.sort();
    v
}
fn check(b: &Book, k: &str, want: &[&str]) {
    let mut v = want.to_vec();
    v.sort();
    assert_eq!(names(b, k), v);
}
fn backup(p: &std::path::Path) -> PathBuf {
    let mut s = p.as_os_str().to_owned();
    s.push(".v1.bak");
    PathBuf::from(s)
}
struct Temp(PathBuf);
impl Temp {
    fn new(name: &str) -> Self {
        let dir =
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../data/acceptance/memory-write-tests");
        fs::create_dir_all(&dir).unwrap();
        let p = dir.join(format!(
            "{name}-{}-{}.mem",
            std::process::id(),
            chrono::Utc::now().timestamp_nanos_opt().unwrap()
        ));
        assert!(!p.exists());
        Self(p)
    }
}
impl Drop for Temp {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
        let _ = fs::remove_file(backup(&self.0));
    }
}
#[test]
fn one_utterance_can_have_many_reasons_but_only_one_origin() {
    let mut b = Book::default();
    b.record(
        at(),
        "a",
        &[
            "add",
            "昨晚和小林吃火锅特别开心，下次还想去，不过我还是不喜欢吃香菜。",
        ],
    )
    .unwrap();
    check(
        &b,
        "a",
        &["情景记忆", "关系记忆", "情绪记忆", "目标记忆", "偏好记忆"],
    );
    let g = b.graph(at()).unwrap();
    assert_eq!(g.nodes["d-a"].mentions, 1);
    assert_eq!(g.nodes["e-a"].sources.len(), 1);
    assert_eq!(
        g.deep_search("偏好记忆+关系记忆 香菜", None)[0].sources[0].id,
        "a"
    );
}
#[test]
fn cancelled_plan_does_not_cancel_another_clause_or_create_a_promise() {
    let mut b = Book::default();
    for (id, text) in [
        ("a", "明天的例会取消了，我没答应去帮忙。"),
        ("b", "明天的例会取消了，但还得把记录送去前台。"),
        ("c", "有点紧张，不过我已经决定坐夜班车。"),
        ("d", "没决定，也没答应。"),
    ] {
        b.record(at(), id, &["add", text]).unwrap();
    }
    for k in ["a", "d"] {
        assert!(
            !names(&b, k)
                .iter()
                .any(|s| matches!(s.as_str(), "工作记忆" | "承诺记忆" | "决策记忆"))
        );
    }
    check(&b, "b", &["工作记忆"]);
    check(&b, "c", &["情绪记忆", "决策记忆"]);
}
#[test]
fn automatic_labels_are_written_atomically_and_manual_labels_survive_revision() {
    let f = Temp::new("labels");
    let p = &f.0;
    let add = ["add", "每逢收摊我都会擦一遍台面，最爱喝凉茶。"];
    assert!(write_one(p, at(), "m", &add).unwrap());
    let raw = fs::read_to_string(p).unwrap();
    assert!(
        raw.contains("auto1|")
            && raw.lines().count() == 2
            && raw.contains("习惯记忆")
            && raw.contains("偏好记忆")
    );
    assert!(!write_one(p, at(), "m", &add).unwrap());
    assert!(write_one(p, at(), "m", &["add", "另一条"]).is_err());
    assert_eq!(fs::read_to_string(p).unwrap(), raw);
    let b = load(p).unwrap();
    assert_eq!(b.count(), 1);
    check(&b, "#1", &["习惯记忆", "偏好记忆"]);
    write_one(p, at(), "a", &["append", "#1", "我保证会把样稿送到。"]).unwrap();
    write_one(p, at(), "b", &["revise", "#1", "我终于松了口气。"]).unwrap();
    let b = load(p).unwrap();
    check(&b, "#2", &["承诺记忆"]);
    check(&b, "#1", &["情绪记忆", "情景记忆"]);
    assert_eq!(b.history("#1").unwrap().len(), 2);
    write_one(p, at(), "c", &["classify", "#1", "旅行记忆"]).unwrap();
    write_one(p, at(), "d", &["revise", "#1", "我平时都会自己做饭。"]).unwrap();
    check(&load(p).unwrap(), "#1", &["旅行记忆"]);
    write_one(p, at(), "e", &["classify", "#1", "自动"]).unwrap();
    check(&load(p).unwrap(), "#1", &["习惯记忆"]);
    write_one(p, at(), "f", &["trash", "#1"]).unwrap();
    assert!(
        load(p)
            .unwrap()
            .graph(at())
            .unwrap()
            .deep_search("习惯记忆", None)
            .is_empty()
    );
    write_one(p, at(), "g", &["restore", "#1"]).unwrap();
    check(&load(p).unwrap(), "#1", &["习惯记忆"]);
    write_one(p, at(), "h", &["forget", "#1"]).unwrap();
    assert!(load(p).unwrap().get("#1").is_err());
}
#[test]
fn loading_old_entries_does_not_silently_retag_them() {
    let f = Temp::new("legacy");
    let p = &f.0;
    let old = "memory-net\t1\n2026-12-29T09:00:00+08:00\tm\tadd\t每逢周末都会去看海。\n";
    fs::write(p, old).unwrap();
    check(&load(p).unwrap(), "m", &["事实记忆"]);
    write_one(p, at(), "n", &["add", "每逢周末都会去看海。"]).unwrap();
    let b = load(p).unwrap();
    assert_eq!(fs::read_to_string(backup(p)).unwrap(), old);
    assert!(
        fs::read_to_string(p)
            .unwrap()
            .starts_with("memory-net\t2\ttags\t1\n")
    );
    check(&b, "m", &["事实记忆"]);
    check(&b, "n", &["习惯记忆"]);
    assert_eq!(b.graph(at()).unwrap().nodes["d-m"].mentions, 2);
}

#[test]
fn uncertain_notes_are_still_searchable_and_never_become_a_verified_fact() {
    use memory_net::Origin;
    let mut b = Book::default();
    b.record(at(), "a", &["add", "蓝色标签那件事我也说不清。"])
        .unwrap();
    b.record(at(), "b", &["add", "那个，回形针啊……"]).unwrap();
    for id in ["a", "b"] {
        check(&b, id, &["待归类记忆"]);
        let tags = b.tags(id).unwrap();
        assert_eq!(tags[0].origin, Origin::Uncertain);
        assert_eq!(tags[0].strength, 0);
    }
    assert_eq!(
        b.graph(at()).unwrap().deep_search("回形针", None)[0].sources[0].id,
        "b"
    );
}
#[test]
fn tag_explanations_use_only_the_active_message_and_keep_manual_choices() {
    use memory_net::Origin;
    let mut b = Book::default();
    b.record(at(), "a", &["add", "昨晚我和小齐走回去，心里特别开心。"])
        .unwrap();
    let tags = b.tags("#1").unwrap();
    assert!(tags.iter().any(|v| v.category == "情绪记忆"
        && v.evidence == Some("心里特别开心")
        && v.origin == Origin::Automatic));
    b.record(at(), "b", &["revise", "a", "我喜欢听雨。"])
        .unwrap();
    assert!(b.tags("a").is_err());
    assert!(!format!("{:?}", b.tags("#1").unwrap()).contains("开心"));
    b.record(at(), "c", &["classify", "#1", "天气记忆"])
        .unwrap();
    let t = b.tags("#1").unwrap();
    assert_eq!(t.len(), 1);
    assert_eq!(t[0].origin, Origin::Manual);
    assert_eq!(t[0].strength, 100);
    assert!(t[0].evidence.is_none());
    b.record(at(), "d", &["trash", "#1"]).unwrap();
    assert!(b.tags("#1").is_err());
}
#[test]
fn a_tag_row_cannot_override_another_message_or_break_the_next_read() {
    let f = Temp::new("corrupt");
    let p = &f.0;
    write_one(p, at(), "a", &["add", "这是工作日志。"]).unwrap();
    write_one(p, at(), "b", &["add", "我喜欢猫。"]).unwrap();
    let clean = fs::read_to_string(p).unwrap();
    for bad in [
        clean.replace("auto1|偏好记忆:90:0:12", "manual"),
        clean.replace("auto1|偏好记忆:90:0:12", "auto1|偏好记忆:900:0:12"),
        clean.replace("偏好记忆:90:0:12", "偏好记忆:90:1:12"),
        clean.replace("偏好记忆:90:0:12", "偏好记忆:90:0:99"),
        clean.replace("auto1|偏好记忆:90:0:12", "legacy"),
        clean.replace("auto1|偏好记忆:90:0:12\t", ""),
        clean.replace("偏好记忆:90:0:12", "偏好记忆:90:0:12|偏好记忆:90:0:12"),
    ] {
        assert_ne!(bad, clean);
        fs::write(p, &bad).unwrap();
        assert!(load(p).is_err());
        assert!(write_one(p, at(), "c", &["add", "别的事情"]).is_err());
        assert_eq!(fs::read_to_string(p).unwrap(), bad);
    }
    fs::write(p, &clean).unwrap();
    write_one(
        p,
        at(),
        "c",
        &["add", "习惯记忆", "日常", "晨练", "我每天练拳。"],
    )
    .unwrap();
    write_one(
        p,
        at(),
        "__yx_autotags_v1_5",
        &["classify", "c", "运动记忆"],
    )
    .unwrap();
    check(&load(p).unwrap(), "c", &["运动记忆"]);
}
#[test]
fn command_line_can_explain_versioned_tags_after_a_cold_start() {
    let f = Temp::new("explain");
    write_one(&f.0, at(), "a", &["add", "我喜欢听雨，昨晚特别开心。"]).unwrap();
    let before = fs::read(&f.0).unwrap();
    let proc = std::process::Command::new(env!("CARGO_BIN_EXE_memory-net"))
        .arg(&f.0)
        .args(["--at", "2026-12-29T09:00:00+08:00", "get", "#1"])
        .output()
        .unwrap();
    assert!(proc.status.success());
    let output = String::from_utf8(proc.stdout).unwrap();
    assert!(
        output.contains("偏好记忆 · 自动")
            && output.contains("情绪记忆 · 自动")
            && output.contains("「我喜欢听雨」"),
        "{output}"
    );
    assert_eq!(before, fs::read(&f.0).unwrap());
}

#[test]
fn old_manual_ids_remain_unambiguous_and_backup_conflicts_abort_the_write() {
    let f = Temp::new("v1human");
    let p = &f.0;
    let old = "memory-net\t1\n2026-12-29T01:00:00Z\ta\tadd\t我喜欢猫。\n2026-12-29T01:00:00+00:00\t__yx_autotags_v1_1\tclassify\ta\t旅行记忆\n";
    fs::write(p, old).unwrap();
    let b = load(p).unwrap();
    assert_eq!(b.count(), 2);
    assert_eq!(b.tags("a").unwrap()[0].origin, memory_net::Origin::Manual);
    let back = backup(p);
    assert!(!back.exists());
    fs::write(&back, "另一份备份").unwrap();
    assert!(write_one(p, at(), "r", &["revise", "#1", "我更喜欢狗"]).is_err());
    assert_eq!(fs::read_to_string(p).unwrap(), old);
    assert_eq!(fs::read_to_string(&back).unwrap(), "另一份备份");
    fs::remove_file(&back).unwrap();
    write_one(p, at(), "r", &["revise", "#1", "我更喜欢狗"]).unwrap();
    assert_eq!(fs::read_to_string(&back).unwrap(), old);
    let b = load(p).unwrap();
    check(&b, "#1", &["旅行记忆"]);
    assert_eq!(b.count(), 3);
    write_one(p, at(), "t", &["classify", "#1", "自动"]).unwrap();
    check(&load(p).unwrap(), "#1", &["偏好记忆"]);
    assert_eq!(fs::read_to_string(&back).unwrap(), old);
}

#[test]
fn questions_and_unconfirmed_claims_do_not_become_facts_or_commitments() {
    let mut b = Book::default();
    for (id, text) in [
        ("a", "型号可能是 A17。"),
        ("b", "型号是 A17 吗？"),
        ("c", "我答应过负责开门吗？"),
    ] {
        b.record(at(), id, &["add", text]).unwrap();
        check(&b, id, &["待归类记忆"]);
    }
    b.record(at(), "d", &["add", "我喜欢橙色。型号是 A17 吗？"])
        .unwrap();
    check(&b, "d", &["偏好记忆"]);
}

#[test]
fn statements_about_duties_and_methods_differ_from_jobs_and_preferences() {
    let mut b = Book::default();
    for (id, text, expected) in [
        ("a", "明天轮到我负责收齐乐谱。", "工作记忆"),
        ("b", "点名这事由我负责。", "工作记忆"),
        ("c", "纸张卷边时我会用尺子压住边角。", "技能记忆"),
        ("d", "配色我就爱用暖色。", "偏好记忆"),
        ("e", "我的工作是室内设计。", "事实记忆"),
        ("f", "这份名单只许给当班的人看。", "边界记忆"),
    ] {
        b.record(at(), id, &["add", text]).unwrap();
        check(&b, id, &[expected]);
    }
}
#[test]
fn snapshot_survives_reload_without_current_keyword_rules_and_bad_versions_fail_closed() {
    let f = Temp::new("snapshot");
    let p = &f.0;
    let header = "memory-net\t2\ttags\t0\n";
    let line = "auto1|生活记忆:73:0:6\t2026-12-29T09:00:00+08:00\ta\tadd\t花期未至\n";
    fs::write(p, format!("{header}{line}")).unwrap();
    let b = load(p).unwrap();
    let tags = b.tags("#1").unwrap();
    assert_eq!(tags[0].strength, 73);
    assert_eq!(tags[0].category, "生活记忆");
    assert_eq!(tags[0].evidence, Some("花期"));
    for h in [
        "memory-net\t2\ttags\t1\n",
        "memory-net\t2\ttags\t01\n",
        "memory-net\t2\ttags\t2\n",
        "memory-net\t3\ttags\t0\n",
        "memory-net\t2\n",
    ] {
        fs::write(p, format!("{h}{line}")).unwrap();
        assert!(load(p).is_err());
    }
}
