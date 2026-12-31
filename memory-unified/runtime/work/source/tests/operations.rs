use memory_net::{Book, timestamp};
use std::{fs, path::PathBuf, process::Command};
fn at() -> memory_net::Time {
    timestamp("2026-12-25T09:00:00+08:00").unwrap()
}

#[test]
fn supplement_is_an_independent_piece_of_evidence_for_the_same_summary() {
    let mut b = Book::default();
    b.record(
        at(),
        "a",
        &["add", "事实记忆", "第一次验收", "现场", "测试场地在东楼。"],
    )
    .unwrap();
    b.record(at(), "b", &["append", "#1", "这次样机的状态灯是绿色。"])
        .unwrap();
    let g = b.graph(at()).unwrap();
    assert_eq!(g.nodes["e-a"].sources.len(), 2);
    assert!(g.nodes["e-a"].summary.contains("绿色"));
    assert!(g.edges.iter().any(|e| e.from == "d-b" && e.to == "e-a"));
    b.record(at(), "c", &["trash", "#1"]).unwrap();
    let g = b.graph(at()).unwrap();
    assert!(g.search("东楼", None).is_empty());
    assert_eq!(g.deep_search("第一次验收", None)[0].sources[0].id, "b");
    assert!(b.history("a").is_err());
    assert!(
        b.record(at(), "bad", &["append", "#1", "写入不存在的父记录"])
            .is_err()
    );
    b.record(at(), "d", &["restore", "#1"]).unwrap();
    assert_eq!(b.graph(at()).unwrap().nodes["e-a"].sources.len(), 2);
}
#[test]
fn deleted_sources_cannot_remain_in_an_automatic_label_or_be_recovered_by_reading() {
    let mut b = Book::default();
    b.record(at(), "a", &["add", "秘密代号为青鸟七号"]).unwrap();
    b.record(at(), "b", &["append", "#1", "独立记录的交付地点为北楼"])
        .unwrap();
    b.record(at(), "c", &["trash", "#1"]).unwrap();
    assert!(!format!("{:?}", b.graph(at()).unwrap()).contains("青鸟"));
    assert!(b.history("#1").is_err());
    b.record(at(), "d", &["restore", "#1"]).unwrap();
    assert_eq!(b.history("#1").unwrap()[0].id, "a");
}
#[test]
fn reinstatement_restores_evidence_not_a_new_mention() {
    let mut b = Book::default();
    b.record(
        at(),
        "a",
        &["add", "工作记忆", "出行计划", "购票", "明天要订票"],
    )
    .unwrap();
    b.record(at(), "b", &["add", "关系记忆", "同伴", "小林", "小林也去"])
        .unwrap();
    b.record(
        at(),
        "c",
        &["link", "c-working", "c-relation", "direct", "结伴出游"],
    )
    .unwrap();
    b.record(at(), "d", &["mention", "c-working"]).unwrap();
    b.record(at(), "e", &["vote", "#1", "+"]).unwrap();
    let original = b.graph(at()).unwrap();
    b.record(at(), "f", &["trash", "#1"]).unwrap();
    assert!(!b.graph(at()).unwrap().edges.iter().any(|e| !e.source));
    b.record(at(), "g", &["restore", "#1"]).unwrap();
    assert_eq!(original, b.graph(at()).unwrap());
    assert!(b.record(at(), "bad", &["restore", "#1"]).is_err());
    b.record(at(), "h", &["forget", "a"]).unwrap();
    assert!(b.record(at(), "bad", &["restore", "#1"]).is_err());
}

struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        let dir =
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../data/acceptance/memory-net-ops");
        fs::create_dir_all(&dir).unwrap();
        use std::sync::atomic::{AtomicUsize, Ordering};
        // Parallel processes inside one test binary can observe the same clock tick.
        static NEXT: AtomicUsize = AtomicUsize::new(0);
        Self(dir.join(format!(
            "trial-{}-{}-{}.mem",
            NEXT.fetch_add(1, Ordering::Relaxed),
            std::process::id(),
            chrono::Utc::now().timestamp_nanos_opt().unwrap()
        )))
    }
    fn invoke(&self, args: &[&str], ok: bool) -> String {
        let out = Command::new(env!("CARGO_BIN_EXE_memory-net"))
            .arg(&self.0)
            .args(args)
            .output()
            .unwrap();
        assert_eq!(
            out.status.success(),
            ok,
            "{args:?} {:?}",
            String::from_utf8_lossy(&out.stderr)
        );
        String::from_utf8(out.stdout).unwrap()
    }
}
impl Drop for Fixture {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}
#[test]
fn cold_start_keeps_numbers_history_and_bin_distinct() {
    let f = Fixture::new();
    f.invoke(&["create"], true);
    f.invoke(&["add", "a", "旧版地点在西城"], true);
    f.invoke(&["append", "b", "#1", "时间改到下周"], true);
    f.invoke(&["revise", "c", "#1", "第二版地点在东城"], true);
    f.invoke(&["revise", "d", "#1", "最终地点在南城"], true);
    assert!(f.invoke(&["get", "#1"], true).contains("南城"));
    let history = f.invoke(&["history", "#1"], true);
    assert!(history.contains("西城") && history.contains("东城") && history.contains("南城"));
    f.invoke(&["trash", "e", "#1"], true);
    let snapshot = fs::read(&f.0).unwrap();
    for args in [
        &["create"][..],
        &["get", "#1"],
        &["history", "#1"],
        &["trash", "dup", "#1"],
        &["restore", "missing", "#99"],
        &["destroy"],
    ] {
        f.invoke(args, false);
        assert_eq!(snapshot, fs::read(&f.0).unwrap());
    }
    for cmd in ["list", "show", "export"] {
        let live = f.invoke(&[cmd], true);
        assert!(
            live.contains("下周")
                && !live.contains("南城")
                && !live.contains("东城")
                && !live.contains("西城"),
            "{cmd}"
        );
    }
    assert!(f.invoke(&["bin"], true).contains("南城"));
    f.invoke(&["restore", "f", "#1"], true);
    let live = f.invoke(&["list"], true);
    assert!(live.contains("南城") && live.contains("下周") && !live.contains("西城"));
    assert!(!f.invoke(&["bin"], true).contains("南城"));
    assert_eq!(history, f.invoke(&["history", "#1"], true));
}

#[test]
fn correction_keeps_subject_and_date_filter_never_quotes_another_day() {
    let mut b = Book::default();
    let next = timestamp("2026-12-26T09:00:00+08:00").unwrap();
    b.record(at(), "a", &["add", "周六去海边灯塔检修"]).unwrap();
    b.record(at(), "b", &["append", "#1", "需要带两块备用电池"])
        .unwrap();
    b.record(next, "c", &["revise", "#1", "周日去海边灯塔检修"])
        .unwrap();
    let g = b.graph(next).unwrap();
    assert!(g.nodes["e-a"].label.contains("灯塔"));
    assert!(!format!("{g:?}").contains("周六"));
    let hits = g.deep_search("电池", Some(at().date_naive()));
    assert_eq!(hits[0].sources[0].id, "b");
    assert!(!hits[0].reason.contains("周日"));
    assert!(g.deep_search("灯塔", Some(at().date_naive())).is_empty());
}

#[test]
fn links_use_the_requested_witness_even_when_a_second_record_shares_the_node() {
    let mut b = Book::default();
    for (id, text) in [
        ("a", "蓝色的旧单车"),
        ("b", "港口的长椅"),
        ("c", "蓝色的旧单车"),
    ] {
        b.record(at(), id, &["add", text]).unwrap();
    }
    assert!(
        b.record(at(), "bad", &["link", "#1", "#3", "direct", "同一个节点"])
            .is_err()
    );
    b.record(at(), "d", &["link", "#1", "#2", "direct", "骑车到港口"])
        .unwrap();
    b.record(at(), "e", &["mention", "#1"]).unwrap();
    let before = b.graph(at()).unwrap();
    assert!(before.edges.iter().any(|e| e.reason.contains("骑车到港口")));
    assert_eq!(before.nodes["d-a"].mentions, 3);
    b.record(at(), "f", &["trash", "#1"]).unwrap();
    let after = b.graph(at()).unwrap();
    assert!(!after.edges.iter().any(|e| e.reason.contains("骑车到港口")));
    assert_eq!(after.nodes["d-a"].mentions, 1);
    b.record(at(), "g", &["link", "#3", "#2", "deny", "记错了"])
        .unwrap();
    b.record(at(), "h", &["restore", "#1"]).unwrap();
    assert!(!b.graph(at()).unwrap().edges.iter().any(|e| !e.source));
}

fn run_shell(file: &std::path::Path, lines: &str) -> (String, String) {
    use std::io::Write;
    use std::process::Stdio;
    let mut child = Command::new(env!("CARGO_BIN_EXE_memory-net"))
        .arg(file)
        .arg("talk")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    child
        .stdin
        .take()
        .unwrap()
        .write_all(lines.as_bytes())
        .unwrap();
    let out = child.wait_with_output().unwrap();
    assert!(out.status.success());
    (
        String::from_utf8(out.stdout).unwrap(),
        String::from_utf8(out.stderr).unwrap(),
    )
}

#[test]
fn chinese_commands_isolate_libraries_and_reject_invalid_switches() {
    let f = Fixture::new();
    let dir = f.0.with_extension("books");
    fs::create_dir(&dir).unwrap();
    let default = dir.join("默认.mem");
    let (out, err) = run_shell(
        &default,
        "/列表\n/新建 晨光\n先去东站\n/补充 1 带车票\n/改 1 先去西站\n/归类 1 出行记忆\n/关联 1 2 乘车\n/查 西站\n/提及 1\n/断开 1 2 换乘\n/删 1\n/回收站\n/恢复 1\n/新建 晚霞\n/记 带上望远镜\n/库\n/切换 晨光\n/看 1\n/退出\n",
    );
    assert!(err.is_empty(), "{err}");
    assert!(!default.exists());
    assert!(out.contains("已补充 #2") && out.contains("出行记忆") && out.contains("已恢复 #1"));
    let first = dir.join("晨光.mem");
    let other = dir.join("晚霞.mem");
    let book = memory_net::load(&first).unwrap();
    assert_eq!(book.get("#1").unwrap().text, "先去西站");
    assert_eq!(book.get("#2").unwrap().text, "带车票");
    assert_eq!(book.history("#1").unwrap().len(), 2);
    assert_eq!(
        memory_net::load(&other).unwrap().get("#1").unwrap().text,
        "带上望远镜"
    );
    let old = fs::read(&first).unwrap();
    let (out, err) = run_shell(
        &default,
        "/切换 晨光\n/新建 晨光\n/切换 缺失\n/新建 ../逃逸\n/销毁\n/列表\n/退出\n",
    );
    assert!(
        err.contains("已存在")
            && err.contains("找不到这个库")
            && err.contains("库名限")
            && err.contains("终端")
    );
    assert!(out.contains("先去西站") && !out.contains("望远镜"));
    assert_eq!(fs::read(&first).unwrap(), old);
    assert_eq!(fs::read_dir(&dir).unwrap().count(), 2);
    fs::remove_dir_all(dir).unwrap();
}

#[test]
fn an_append_cannot_bring_a_different_categorys_title_into_a_restricted_query() {
    let mut b = Book::default();
    b.record(at(), "a", &["add", "海边灯塔需要检修"]).unwrap();
    b.record(at(), "b", &["append", "#1", "需要带两块备用电池"])
        .unwrap();
    b.record(at(), "c", &["classify", "#2", "采购记忆"])
        .unwrap();
    let g = b.graph(at()).unwrap();
    assert!(g.deep_search("采购记忆 灯塔", None).is_empty());
    let hits = g.deep_search("采购记忆 电池", None);
    assert_eq!(hits[0].sources[0].id, "b");
    assert!(!hits[0].reason.contains("灯塔"));
}

#[test]
fn explicit_reclassification_retires_superseded_category_evidence() {
    let mut b = Book::default();
    b.record(
        at(),
        "a",
        &["add", "工作记忆", "出行计划", "购票", "明天要订票"],
    )
    .unwrap();
    b.record(at(), "b", &["add", "关系记忆", "同伴", "小林", "小林也去"])
        .unwrap();
    b.record(
        at(),
        "c",
        &[
            "link",
            "c-working",
            "c-relation",
            "direct",
            "错误的关系依据",
        ],
    )
    .unwrap();
    b.record(at(), "d", &["mention", "c-working"]).unwrap();
    b.record(at(), "e", &["classify", "#1", "事实记忆"])
        .unwrap();
    b.record(at(), "f", &["classify", "#1", "工作记忆"])
        .unwrap();
    let g = b.graph(at()).unwrap();
    assert!(!g.edges.iter().any(|e| e.reason.contains("错误的关系依据")));
    assert_eq!(g.nodes["c-working"].mentions, 1);
}

#[test]
fn numeric_message_ids_have_an_unambiguous_spelling_in_the_shell() {
    let f = Fixture::new();
    f.invoke(&["add", "2", "原始编号是二"], true);
    f.invoke(&["add", "1", "原始编号是一"], true);
    let (_, err) = run_shell(
        &f.0,
        "/更正 id:2 精确修改原始编号二\n/更正 2 修改列表第二条\n/退出\n",
    );
    assert!(err.is_empty(), "{err}");
    let b = memory_net::load(&f.0).unwrap();
    assert_eq!(b.get("#1").unwrap().text, "精确修改原始编号二");
    assert_eq!(b.get("#2").unwrap().text, "修改列表第二条");
}

#[test]
fn piped_destruction_confirmation_cannot_become_a_memory() {
    let f = Fixture::new();
    f.invoke(&["create"], true);
    let snapshot = fs::read(&f.0).unwrap();
    let name = f.0.file_name().unwrap().to_str().unwrap();
    let (out, err) = run_shell(&f.0, &format!("/销毁\n确认销毁 {name}\n/状态\n/退出\n"));
    assert!(err.contains("终端") && out.contains("共 0 次写入"));
    assert_eq!(fs::read(&f.0).unwrap(), snapshot);
    run_shell(&f.0, "/记 确认销毁 是一个示例\n/退出\n");
    assert!(f.invoke(&["list"], true).contains("确认销毁 是一个示例"));
}

#[test]
fn restore_hint_targets_the_deleted_message_even_when_its_id_is_another_number() {
    let f = Fixture::new();
    f.invoke(&["add", "2", "港口"], true);
    f.invoke(&["add", "b", "码头"], true);
    let (out, err) = run_shell(&f.0, "/删除 2\n/删除 id:2\n/退出\n");
    assert!(err.is_empty());
    let hint = out
        .rsplit_once("用 /恢复 ")
        .unwrap()
        .1
        .split_whitespace()
        .next()
        .unwrap();
    let (_, err) = run_shell(&f.0, &format!("/恢复 {hint}\n/退出\n"));
    assert!(err.is_empty());
    let book = memory_net::load(&f.0).unwrap();
    assert_eq!(book.get("#1").unwrap().version, "2");
    assert!(book.get("#2").is_err());
}

#[test]
fn malformed_references_cannot_fall_back_to_another_record() {
    let f = Fixture::new();
    f.invoke(&["add", "a", "不应改动"], true);
    let snapshot = fs::read(&f.0).unwrap();
    for cmd in [
        "/删除 id:#1",
        "/改 id:#1 改错了",
        "/删除 #+1",
        "/提及 id:#1",
    ] {
        let (_, err) = run_shell(&f.0, &format!("{cmd}\n/退出\n"));
        assert!(err.contains("操作失败"), "{cmd}");
        assert_eq!(fs::read(&f.0).unwrap(), snapshot);
    }
    f.invoke(&["trash", "bad", "#+1"], false);
    assert_eq!(fs::read(&f.0).unwrap(), snapshot);
}

#[test]
fn retry_without_a_caller_clock_acknowledges_the_original_write_once() {
    let f = Fixture::new();
    let ops = [
        &["add", "a", "先在东门等"][..],
        &["append", "b", "#1", "拿着红伞"],
        &["revise", "c", "#1", "改在南门等"],
        &["trash", "d", "#1"],
        &["restore", "e", "#1"],
    ];
    for op in ops {
        f.invoke(op, true);
    }
    let snapshot = fs::read(&f.0).unwrap();
    for op in ops {
        assert!(f.invoke(op, true).contains("未重复"));
    }
    f.invoke(&["add", "a", "偷换内容"], false);
    f.invoke(&["trash", "d", "#2"], false);
    f.invoke(
        &["--at", "2025-01-01T12:00:00Z", "add", "a", "先在东门等"],
        false,
    );
    assert_eq!(fs::read(&f.0).unwrap(), snapshot);
    assert_eq!(
        memory_net::load(&f.0).unwrap().get("#1").unwrap().version,
        "c"
    );
}

#[cfg(unix)]
#[test]
fn read_and_session_cache_reject_a_symlink_even_if_the_bytes_are_cached() {
    let f = Fixture::new();
    let alias = Fixture::new();
    f.invoke(&["add", "a", "只在原库"], true);
    let mut cache = memory_net::ReadCache::default();
    cache.read(&f.0).unwrap();
    std::os::unix::fs::symlink(&f.0, &alias.0).unwrap();
    assert!(memory_net::load(&alias.0).is_err());
    assert!(cache.read(&alias.0).is_err());
    alias.invoke(&["talk"], false);
    assert_eq!(cache.read(&f.0).unwrap().count(), 1);
    fs::remove_file(&f.0).unwrap();
    alias.invoke(&["talk"], false);
    assert!(fs::symlink_metadata(&alias.0).unwrap().is_symlink());
}

#[test]
fn read_references_are_strict_while_old_number_spellings_remain_replayable() {
    let f = Fixture::new();
    let old = "memory-net\t1\n2026-01-01T00:00:00Z\ta\tadd\t旧库记录\n2026-01-01T00:00:01Z\tb\tmention\t#+1\n";
    fs::write(&f.0, old).unwrap();
    let b = memory_net::load(&f.0).unwrap();
    assert_eq!(b.graph(at()).unwrap().nodes["d-a"].mentions, 2);
    assert!(b.get("#+1").is_err() && b.history("#+1").is_err() && b.tags("#+1").is_err());
    assert_eq!(fs::read_to_string(&f.0).unwrap(), old);
}

#[test]
fn explicit_message_ids_cannot_update_an_unrelated_node_with_the_same_name() {
    let f = Fixture::new();
    f.invoke(&["add", "a", "工作记忆", "准备", "整理", "核对清单"], true);
    f.invoke(
        &["add", "d-a", "出行记忆", "远足", "地点", "在东门等"],
        true,
    );
    f.invoke(&["add", "2", "出行记忆", "打包", "行李", "带齐水壶"], true);
    let (_, err) = run_shell(&f.0, "/提及 id:d-a\n/关联 id:d-a id:2 露营补给\n/退出\n");
    assert!(err.is_empty(), "{err}");
    let b = memory_net::load(&f.0).unwrap();
    let g = b.graph(b.latest().unwrap()).unwrap();
    assert_eq!(g.nodes["d-a"].mentions, 1);
    assert_eq!(g.nodes["d-d-a"].mentions, 2);
    assert!(g.edges.iter().any(|e| {
        e.reason.contains("露营补给")
            && [&e.from, &e.to]
                .iter()
                .all(|s| matches!(s.as_str(), "d-d-a" | "d-2"))
    }));
    let raw = fs::read_to_string(&f.0).unwrap();
    assert!(raw.contains("\tmention\t#2\n") && raw.contains("\tlink\t#2\t#3\t"));
    f.invoke(&["revise", "next", "#2", "改在西门等"], true);
    let old = fs::read(&f.0).unwrap();
    let (_, err) = run_shell(&f.0, "/提及 id:d-a\n/退出\n");
    assert!(err.contains("操作失败"));
    assert_eq!(old, fs::read(&f.0).unwrap());
}
