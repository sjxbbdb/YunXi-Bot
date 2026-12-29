use memory_net::{Book, load, timestamp, write_existing};
use std::{fs, path::Path};

#[test]
fn replay_preserves_revision_order_category_support_and_event_bytes() {
    let at = timestamp("2026-06-01T09:00:00+08:00").unwrap();
    let later = timestamp("2026-06-02T09:00:00+08:00").unwrap();
    let mut book = Book::default();
    let events: &[(&str, &[&str])] = &[
        ("z", &["add", "样机甲的报警信号是屏幕闪烁。"]),
        ("a", &["add", "样机乙的报警信号是指示灯常亮。"]),
        ("b", &["revise", "#1", "样机甲的报警信号是屏幕闪烁。"]),
        ("c", &["add", "样机甲的报警信号是屏幕闪烁..."]),
        ("d", &["trash", "#2"]),
        ("e", &["restore", "#2"]),
        ("f", &["append", "#1", "交接时设备已断电。"]),
        ("g", &["link", "#2", "#4", "hint", "交接"]),
        ("h", &["classify", "#2", "事实记忆"]),
        ("i", &["classify", "#2", "自动"]),
    ];
    let mut ledger = String::from("memory-net\t1\n");
    for &(id, op) in events {
        assert!(book.record(at, id, op).unwrap());
        ledger.push_str(&format!("{}\t{id}\t{}\n", at.to_rfc3339(), op.join("\t")));
    }
    assert!(book.record(at, "g", events[7].1).is_ok_and(|added| !added));
    assert!(book.record(at, "g", &["add", "内容变动"]).is_err());
    assert!(
        book.record(
            timestamp("2026-05-31T00:00:00Z").unwrap(),
            "j",
            &["add", "过期"]
        )
        .is_err()
    );
    assert_eq!(book.count(), 10);
    let graph = book.graph(later).unwrap();
    assert_eq!(book.get("#1").unwrap().version, "b");
    assert_eq!(book.get("#3").unwrap().detail, "d-z");
    assert_eq!(
        graph.nodes["d-z"]
            .sources
            .iter()
            .map(|s| s.id.as_str())
            .collect::<Vec<_>>(),
        ["b", "c"]
    );
    assert!(graph.nodes.contains_key("c-报警信号记忆"));
    assert!(
        book.graph(timestamp("2026-05-31T00:00:00Z").unwrap())
            .is_err()
    );
    assert!(book.between(later, at, at).is_err());

    let base = Path::new(env!("CARGO_MANIFEST_DIR")).join("../data/acceptance/memory-net-ops");
    fs::create_dir_all(&base).unwrap();
    let path = base.join(format!("assembly-test-{}.mem", std::process::id()));
    fs::write(&path, &ledger).unwrap();
    let replayed = load(&path).unwrap();
    assert_eq!(graph, replayed.graph(later).unwrap());
    assert_eq!(
        book.between(later, at, later).unwrap(),
        replayed.between(later, at, later).unwrap()
    );
    assert!(!write_existing(&path, at, "g", events[7].1).unwrap());
    assert_eq!(fs::read_to_string(&path).unwrap(), ledger);
    assert!(write_existing(&path, later, "j", &["forget", "#2"]).unwrap());
    assert_eq!(
        fs::read_to_string(&path).unwrap(),
        format!(
            "memory-net\t2\ttags\t10\n{}-\t{}\tj\tforget\t#2\n",
            ledger.strip_prefix("memory-net\t1\n").unwrap(),
            later.to_rfc3339()
        )
    );
    assert!(
        !load(&path)
            .unwrap()
            .graph(later)
            .unwrap()
            .nodes
            .contains_key("c-报警信号记忆")
    );
    let backup = path.with_extension("mem.v1.bak");
    assert_eq!(fs::read_to_string(&backup).unwrap(), ledger);
    fs::remove_file(backup).unwrap();
    fs::remove_file(path).unwrap();
}
