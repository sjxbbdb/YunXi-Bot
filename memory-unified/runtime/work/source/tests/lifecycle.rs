use memory_net::{Book, Time, timestamp};
fn time() -> Time {
    timestamp("2026-12-08T21:00:00+08:00").unwrap()
}

#[test]
fn replacing_an_automatic_fact_cannot_leak_the_old_claim_through_a_label() {
    let t = time();
    let mut b = Book::default();
    b.record(t, "a", &["add", "旧货架的代号是青苔七号"])
        .unwrap();
    b.record(t, "b", &["revise", "a", "新货架的代号是蓝鲸三号"])
        .unwrap();
    let g = b.graph(t).unwrap();
    assert!(g.search("青苔", None).is_empty());
    assert!(!g.search("蓝鲸", None).is_empty());
    assert_eq!(b.history("a").unwrap().len(), 2);
    b.record(t, "c", &["forget", "b"]).unwrap();
    assert!(b.history("a").is_err());
    assert!(b.graph(t).unwrap().nodes.is_empty());
}
#[test]
fn removing_a_group_origin_does_not_leave_its_label_on_a_sibling() {
    let t = time();
    let mut b = Book::default();
    b.record(t, "a", &["add", "海边灯塔检修计划已经确认，留下纪念"])
        .unwrap();
    b.record(t, "b", &["add", "海边灯塔检修计划已经确认，安排出发"])
        .unwrap();
    assert!(b.graph(t).unwrap().nodes.len() < 6);
    b.record(t, "c", &["forget", "a"]).unwrap();
    assert!(b.graph(t).unwrap().search("纪念", None).is_empty());
}
#[test]
fn revision_and_forgetting_remove_dependencies_without_losing_other_evidence() {
    let t = time();
    let mut b = Book::default();
    b.record(t, "a", &["add", "样机", "重启", "批次甲", "全都成功"])
        .unwrap();
    b.record(t, "b", &["add", "样机", "重启", "批次乙", "全都成功"])
        .unwrap();
    b.record(t, "c", &["link", "d-a", "d-b", "direct", "同一工程"])
        .unwrap();
    b.record(t, "d", &["revise", "a", "有一次没亮"]).unwrap();
    let g = b.graph(t).unwrap();
    assert_eq!(g.nodes["c-fact"].sources.len(), 2);
    assert!(!g.edges.iter().any(|e| !e.source));
    assert_eq!(g.nodes["d-a"].sources[0].text, "有一次没亮");
    b.record(t, "e", &["forget", "d"]).unwrap();
    let g = b.graph(t).unwrap();
    assert_eq!(g.nodes["c-fact"].sources.len(), 1);
    assert_eq!(g.nodes["d-b"].sources[0].text, "全都成功");
    assert!(
        g.edges
            .iter()
            .all(|e| g.nodes.contains_key(&e.from) && g.nodes.contains_key(&e.to))
    );
}
#[test]
fn old_topic_link_is_scoped_to_its_summaries_and_drills_down_to_evidence() {
    let t = time();
    let mut b = Book::default();
    b.record(
        t,
        "a",
        &["add", "工作", "点亮", "工牌", "那一晚样机终于亮了"],
    )
    .unwrap();
    b.record(
        t,
        "b",
        &["add", "生活", "纪念", "瓶盖", "我想留下一个橘子汽水瓶盖"],
    )
    .unwrap();
    b.record(
        t,
        "c",
        &["link", "t-b", "t-a", "direct", "每个成功的项目都留纪念品"],
    )
    .unwrap();
    let g = b.graph(t).unwrap();
    assert_eq!(g.edges.iter().filter(|e| !e.source).count(), 1);
    assert!(
        g.search("生活", None)
            .iter()
            .any(|h| h.id == "d-a" && h.reason.contains("关联") && h.path == ["e-b", "e-a", "d-a"])
    );
    b.record(t, "d", &["link", "t-a", "t-b", "deny", "纠正"])
        .unwrap();
    let future = t + chrono::Duration::days(900);
    assert!(
        !b.graph(future)
            .unwrap()
            .search("生活", None)
            .iter()
            .any(|h| h.id == "d-a" || h.path.contains(&"e-a"))
    );
}
#[test]
fn old_topic_query_still_returns_its_details_before_related_detail() {
    let t = time();
    let mut b = Book::default();
    b.record(
        t,
        "a",
        &["add", "工牌研发", "第一次点亮", "上电结果", "主板终于亮了"],
    )
    .unwrap();
    b.record(
        t,
        "b",
        &["add", "个人收藏", "纪念品", "汽水瓶盖", "那天我留了瓶盖"],
    )
    .unwrap();
    b.record(t, "c", &["link", "t-a", "t-b", "direct", "收藏项目纪念品"])
        .unwrap();
    let g = b.graph(t).unwrap();
    let hits = g.search("工牌研发", None);
    assert_eq!(hits[0].id, "d-a");
    assert_eq!(hits[0].sources[0].text, "主板终于亮了");
    assert!(
        hits.iter()
            .position(|h| h.id == "d-b" && h.path == ["e-a", "e-b", "d-b"])
            .unwrap()
            > hits.iter().position(|h| h.id == "e-a").unwrap()
    );
}
#[test]
fn untagged_notes_extract_shorter_titles_and_keep_complete_source() {
    let t = time();
    let mut b = Book::default();
    let original = "海边灯塔检修计划已经确认，周日出发，记得带上工具箱。";
    b.record(t, "a", &["add", original]).unwrap();
    let g = b.graph(t).unwrap();
    let t = &g.nodes["c-working"];
    assert_eq!(t.label, "工作记忆");
    let e = &g.nodes["e-a"];
    let d = &g.nodes["d-a"];
    assert!(t.label.chars().count() < e.label.chars().count());
    assert!(e.label.chars().count() < d.label.chars().count());
    assert_eq!(g.deep_search("工具箱", None)[0].sources[0].text, original);
}
#[test]
fn precise_message_interval_respects_offsets_and_excludes_the_upper_endpoint() {
    let t = time();
    let later = t + chrono::Duration::seconds(5);
    let mut b = Book::default();
    b.record(t, "a", &["add", "项目", "测试", "重启", "旧批次"])
        .unwrap();
    b.record(later, "b", &["add", "项目", "测试", "重启", "新批次"])
        .unwrap();
    let start = timestamp("2026-12-08T13:00:00Z").unwrap();
    assert!(b.between(later, later, start).is_err());
    let g = b.between(later, start, later).unwrap();
    assert_eq!(g.nodes["d-a"].sources.len(), 1);
    assert_eq!(g.deep_search("测试", None)[0].sources[0].id, "a");
    assert!(g.search("新批次", None).is_empty());
}
#[test]
fn an_identifier_on_a_title_boundary_cannot_become_another_identifier() {
    let t = time();
    let mut b = Book::default();
    b.record(t, "a", &["add", "街区巡查任务 S-179 完成，记录现场位置。"])
        .unwrap();
    let g = b.graph(t).unwrap();
    assert!(g.search("S-1", None).is_empty());
    assert_eq!(g.nodes["c-fact"].label, "事实记忆");
    assert!(g.nodes["e-a"].label.contains("S-179"));
    assert_eq!(g.search("S-179", None)[0].id, "d-a");
}

#[test]
fn draft_index_preserves_proof_closure_and_predicts_timed_scope_changes() {
    let at = time();
    let end = timestamp("2026-12-08T21:00:20+08:00").unwrap();
    let mut book = Book::default();
    book.record(at, "permitted", &["add", "小陶拿走蓝色雨伞"])
        .unwrap();
    book.record(at, "temporary", &["add", "小林保管银色保温杯"])
        .unwrap();
    book.record(at, "muted", &["add", "小陈更换木质屏风"])
        .unwrap();
    book.record(at, "conclusion", &["add", "展览器材已经准备齐全"])
        .unwrap();
    book.record(
        at,
        "proof",
        &["derive", "conclusion", "permitted+temporary"],
    )
    .unwrap();
    book.record(at, "until", &["expire", "temporary", &end.to_rfc3339()])
        .unwrap();
    book.record(at, "wait", &["mute", "muted", &end.to_rfc3339()])
        .unwrap();
    let (until, rows) = book.draft_index(at).unwrap();
    assert_eq!(until, Some(end));
    assert_eq!(
        rows.iter().map(|r| r.version).collect::<Vec<_>>(),
        ["permitted", "temporary", "conclusion"]
    );
    let (until, rows) = book.draft_index(end).unwrap();
    assert!(until.is_some_and(|until| until > end));
    assert_eq!(
        rows.iter().map(|r| r.version).collect::<Vec<_>>(),
        ["permitted", "muted"]
    );
    for now in [at, end] {
        let expected = book
            .wake_view(now)
            .unwrap()
            .into_iter()
            .filter(|row| row.ambient)
            .map(|row| row.id)
            .collect::<std::collections::BTreeSet<_>>();
        let found = book
            .draft_index(now)
            .unwrap()
            .1
            .into_iter()
            .map(|r| r.version.to_string())
            .collect::<std::collections::BTreeSet<_>>();
        assert_eq!(found, expected);
    }
}

#[test]
fn draft_index_conservatively_intercepts_cooling_without_a_ledger_change() {
    let at = time();
    let mut book = Book::default();
    book.record(at, "candidate", &["add", "灰色杯子在左边"])
        .unwrap();
    let deadline = book.draft_index(at).unwrap().0.unwrap();
    assert_eq!(book.draft_index(deadline).unwrap().1.len(), 1);
    let after = deadline + chrono::Duration::microseconds(3);
    assert!(book.draft_index(after).unwrap().1.is_empty());
    assert_eq!(book.draft_index(after).unwrap().0, None);
}
