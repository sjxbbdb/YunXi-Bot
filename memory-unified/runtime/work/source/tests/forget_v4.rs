use memory_net::{Book, ChatSource, Time, timestamp};
fn at(day: i64) -> Time {
    timestamp("2027-01-01T00:00:00+08:00").unwrap() + chrono::Duration::days(day)
}
fn add(b: &mut Book, id: &str, text: &str) {
    b.record_from(
        at(0),
        id,
        &["add", text],
        ChatSource::select("s", id, "user", at(0), text, None).unwrap(),
    )
    .unwrap();
}
#[test]
fn expiration_blocks_even_a_pinned_graph_node_but_keeps_explicit_history() {
    let mut b = Book::default();
    add(&mut b, "a", "蓝色相册");
    b.record(at(0), "p", &["pin", "a"]).unwrap();
    b.record(at(0), "e", &["expire", "#1", &at(2).to_rfc3339()])
        .unwrap();
    assert!(!b.graph(at(1)).unwrap().nodes.is_empty());
    assert!(b.graph(at(2)).unwrap().nodes.is_empty());
    assert_eq!(b.history("a").unwrap().len(), 1);
}

fn apply(b: &mut Book, event: &str, specs: &[&str]) {
    let p = b.preview(specs).unwrap();
    let mut args = vec!["redact", p.token.as_str(), "--confirm"];
    args.extend_from_slice(specs);
    let now = b.latest().unwrap();
    assert!(b.record(now, event, &args).unwrap());
    assert!(!b.record(now, event, &args).unwrap());
}
#[test]
fn an_old_memory_stays_queryable_without_reads_rehearsing_it() {
    let mut b = Book::default();
    add(&mut b, "a", "海边灯塔检修");
    let mut cache = memory_net::SearchCache::default();
    let before = b.decision(at(1), "a").unwrap();
    assert!(before.ambient);
    assert_eq!(
        b.suggest(at(1), "海边灯塔检修", &mut cache).unwrap().0[0].version,
        "a"
    );
    assert!(
        b.suggest(at(30), "海边灯塔检修", &mut cache)
            .unwrap()
            .0
            .is_empty()
    );
    assert!(b.for_query(at(30)).unwrap().get("a").is_ok());
    assert_eq!(b.count(), 1);
    for (n, d) in [1, 1, 2, 3].into_iter().enumerate() {
        b.record(at(d), &format!("c{n}"), &["confirm", "a"])
            .unwrap();
    }
    let after = b.decision(at(20), "a").unwrap();
    assert_eq!(after.days, 4);
    assert!((after.half_life - 3. * before.half_life).abs() < 1e-7);
    assert!(after.ambient);
    b.record(at(20), "p", &["pin", "a"]).unwrap();
    b.record(at(20), "m", &["mute", "a", &at(25).to_rfc3339()])
        .unwrap();
    assert!(!b.decision(at(24), "a").unwrap().ambient);
    assert!(b.decision(at(24), "a").unwrap().explicit);
    b.record(at(24), "r", &["revise", "a", "海边灯塔改为检修线路"])
        .unwrap();
    let revised = b.decision(at(24), "#1").unwrap();
    assert!(revised.pinned && revised.muted && !revised.ambient);
    assert_eq!(revised.days, 1);
    assert!(b.decision(at(25), "r").unwrap().ambient);
    assert!(b.decision(at(100), "r").unwrap().ambient);
}

fn evidence() -> Book {
    let mut b = Book::default();
    for (id, text) in [
        ("a", "钥匙比手套往后一格"),
        ("b", "手套在二号格"),
        ("c", "备用钥匙在三号格"),
        ("d", "可以推断出钥匙放在三号格"),
        ("e", "取钥匙时去三号格"),
    ] {
        add(&mut b, id, text);
    }
    b.record(at(0), "r1", &["derive", "d", "a+b|c"]).unwrap();
    b.record(at(0), "r2", &["derive", "e", "d"]).unwrap();
    b
}
#[test]
fn alternate_proofs_are_recomputed_before_routing_and_across_the_bin() {
    let mut b = evidence();
    assert!(b.record(at(0), "bad", &["derive", "a", "e"]).is_err());
    b.record(at(0), "m", &["mute", "a"]).unwrap();
    assert!(b.decision(at(0), "e").unwrap().ambient);
    b.record(at(0), "e1", &["expire", "c", &at(1).to_rfc3339()])
        .unwrap();
    assert!(!b.decision(at(1), "e").unwrap().ambient);
    assert!(b.decision(at(1), "e").unwrap().explicit);
    b.record(at(1), "t", &["trash", "b"]).unwrap();
    assert!(!b.decision(at(1), "e").unwrap().explicit);
    assert!(b.for_query(at(1)).unwrap().source("e").is_err());
    b.record(at(1), "r", &["restore", "b"]).unwrap();
    assert!(b.decision(at(1), "e").unwrap().explicit);
    b.record(at(1), "u", &["renew", "c"]).unwrap();
    assert!(b.decision(at(1), "e").unwrap().ambient);
    apply(&mut b, "x", &["c", "+e"]);
    assert!(b.get("e").is_ok());
    b.record(at(1), "t2", &["trash", "d"]).unwrap();
    apply(&mut b, "y", &["a"]);
    assert!(b.record(at(1), "r3", &["restore", "d"]).is_err());
    assert!(b.history("e").is_err());
}
#[test]
fn unique_minimum_removes_direct_and_indirect_proofs_and_protects_the_other_fact() {
    let mut b = evidence();
    assert!(b.preview(&["!d"]).is_err());
    assert!(b.preview(&["!d", "+d"]).is_err());
    assert!(b.preview(&["!d", "+b", "+a"]).is_err());
    assert_eq!(
        b.preview(&["!d", "+b"]).unwrap().withdraw,
        ["a", "c", "d", "e"]
    );
    apply(&mut b, "x", &["!d", "+b"]);
    assert_eq!(b.entries(false).len(), 1);
    assert_eq!(b.get("#2").unwrap().text, "手套在二号格");
    for id in ["a", "c", "d", "e"] {
        assert!(b.get(id).is_err() && b.source(id).is_err() && b.history(id).is_err());
        assert!(b.record(at(1), "recover", &["restore", id]).is_err());
    }
}
#[test]
fn a_stale_preview_a_changed_range_or_a_late_id_collision_never_partially_writes() {
    let mut b = Book::default();
    add(&mut b, "a", "甲乙丙丁甲");
    assert!(b.locate("a", "甲").is_err());
    for bad in [
        "a@0..2",
        "a@3..3",
        "a@3..9,6..12",
        "a@9..123",
        "a@0..18446744073709551615",
    ] {
        assert!(b.preview(&[bad]).is_err());
    }
    let spec = "a@3..6,9..12";
    let p = b.preview(&[spec]).unwrap();
    assert!(
        b.record(at(0), "x", &["redact", &p.token, "--confirm", "a@0..6"])
            .is_err()
    );
    assert!(b.record(at(0), "x", &["redact", &p.token, spec]).is_err());
    add(&mut b, "x_3", "无关第三项");
    assert!(
        b.record(at(0), "x", &["redact", &p.token, "--confirm", spec])
            .is_err()
    );
    let p = b.preview(&[spec]).unwrap();
    assert!(
        b.record(at(0), "x", &["redact", &p.token, "--confirm", spec])
            .is_err()
    );
    assert_eq!(b.count(), 2);
    assert!(b.get("x_1").is_err());
    assert_eq!(b.source("a").unwrap().unwrap().text, "甲乙丙丁甲");
    apply(&mut b, "y", &[spec]);
    assert_eq!(b.get("y_1").unwrap().number, 3);
    assert_eq!(b.get("y_2").unwrap().number, 4);
    assert_eq!(b.get("y_3").unwrap().number, 5);
    assert_eq!(b.count(), 3);
}
#[test]
fn withdrawing_one_retained_excerpt_again_does_not_erase_a_disjoint_sibling() {
    let mut b = Book::default();
    add(&mut b, "a", "蓝色相册位置封面照片");
    b.record(at(1), "m", &["mute", "a"]).unwrap();
    let spec = b.locate("#1", "位置").unwrap();
    apply(&mut b, "x", &[&spec]);
    assert_eq!(b.get("x_2").unwrap().text, "封面照片");
    assert_eq!(b.source("x_2").unwrap().unwrap().start, 18);
    assert!(b.decision(at(1), "x_2").unwrap().muted);
    let spec = b.locate("x_1", "蓝色").unwrap();
    apply(&mut b, "y", &[&spec, "+x_2"]);
    assert_eq!(b.get("y_1").unwrap().text, "相册");
    assert_eq!(b.source("y_1").unwrap().unwrap().start, 6);
    assert_eq!(b.get("x_2").unwrap().text, "封面照片");
}
#[test]
fn a_redaction_retires_history_and_dependent_context_and_rebuilds_shared_manual_titles() {
    let mut b = Book::default();
    add(&mut b, "a", "原来的地点");
    let s = ChatSource::select("s", "b", "user", at(0), "门口拐弯", None)
        .unwrap()
        .with_support("a")
        .unwrap();
    b.record_from(
        at(0),
        "b",
        &[
            "add",
            "情景记忆",
            "原来的地点",
            "原来的地点",
            "原来的地点门口拐弯",
        ],
        s,
    )
    .unwrap();
    b.record(at(0), "z", &["append", "b", "今天可以去拍照"])
        .unwrap();
    b.record(at(0), "l", &["link", "#2", "#3", "direct", "原来的地点"])
        .unwrap();
    b.record(at(0), "a2", &["revise", "a", "新的地点"]).unwrap();
    assert!(b.preview(&["a2", "+b"]).is_err());
    apply(&mut b, "x", &["a2"]);
    assert!(b.history_with_sources("a").is_err());
    assert!(b.history_with_sources("b").is_err());
    assert!(!format!("{:?}", b.graph(at(0)).unwrap()).contains("原来的地点"));
    assert_eq!(b.get("z").unwrap().text, "今天可以去拍照");
}
fn contextual() -> Book {
    let mut b = Book::default();
    add(&mut b, "a", "密语甲");
    for (id, via) in [("b", "a"), ("c", "b")] {
        let s = ChatSource::select("s", id, "user", at(0), "那句", None)
            .unwrap()
            .with_support(via)
            .unwrap();
        b.record_from(at(0), id, &["add", "转述密语甲"], s).unwrap();
    }
    b
}
#[test]
fn expired_evidence_is_blocked_along_the_entire_context_chain_and_renewal_reopens_it() {
    let mut b = contextual();
    b.record(at(0), "e", &["expire", "a", &at(1).to_rfc3339()])
        .unwrap();
    assert!(b.for_query(at(1)).unwrap().get("c").is_err());
    assert!(b.graph(at(1)).unwrap().nodes.is_empty());
    b.record(at(1), "r", &["renew", "a"]).unwrap();
    assert_eq!(b.for_query(at(1)).unwrap().entries(false).len(), 3);
}
#[test]
fn after_migration_legacy_forget_cannot_bypass_the_withdrawal_plan() {
    let mut b = contextual();
    b.record(at(0), "m", &["mute", "a"]).unwrap();
    assert!(b.record(at(0), "f", &["forget", "a"]).is_err());
    assert_eq!(b.preview(&["a"]).unwrap().withdraw, ["a", "b", "c"]);
    apply(&mut b, "x", &["a"]);
    assert!(b.entries(false).is_empty());
}
#[test]
fn a_whole_record_can_be_withdrawn_from_the_bin_without_restoring_it_first() {
    let mut b = contextual();
    b.record(at(0), "t", &["trash", "a"]).unwrap();
    assert_eq!(b.preview(&["#1"]).unwrap().withdraw, ["a", "b", "c"]);
    assert!(b.preview(&["a@0..3"]).is_err());
    apply(&mut b, "x", &["a"]);
    assert!(b.entries(true).is_empty());
    assert!(b.record(at(0), "r", &["restore", "#1"]).is_err());
}

#[test]
fn cutting_a_plain_note_never_fabricates_a_chat_quote_or_joins_two_excerpts() {
    let mut b = Book::default();
    b.record(at(0), "a", &["add", "相册放在柜子里，周末送出"])
        .unwrap();
    let spec = b.locate("#1", "放在柜子里，").unwrap();
    apply(&mut b, "x", &[&spec]);
    assert_eq!(b.get("x_1").unwrap().text, "相册");
    assert_eq!(b.get("x_2").unwrap().text, "周末送出");
    assert!(b.source("x_1").unwrap().is_none());
    assert!(b.source("x_2").unwrap().is_none());
    assert!(b.source("a").is_err());
}

#[test]
fn a_note_must_not_turn_unindexed_private_context_into_a_searchable_fragment() {
    let mut b = Book::default();
    let src = ChatSource::select("s", "m", "user", at(0), "私人上下文，公开内容", None).unwrap();
    b.record_from(at(0), "a", &["add", "公开内容"], src)
        .unwrap();
    assert!(b.preview(&[&b.locate("a", "公开内容").unwrap()]).is_err());
    let spec = b.locate("a", "私人上下文，").unwrap();
    apply(&mut b, "x", &[&spec]);
    assert_eq!(b.get("x_1").unwrap().text, "公开内容");
    assert_eq!(b.source("x_1").unwrap().unwrap().text, "公开内容");
    assert!(!format!("{:?}", b.graph(at(0)).unwrap()).contains("私人上下文"));
}
#[test]
fn a_removed_intermediate_does_not_count_as_breaking_a_proof_of_a_forbidden_fact() {
    let b = evidence();
    assert_eq!(
        b.preview(&["d", "!e", "+b"]).unwrap().withdraw,
        ["a", "c", "d", "e"]
    );
    assert!(b.preview(&["d", "!e", "+a", "+b"]).is_err());
    assert!(contextual().preview(&["!c"]).is_err());
}
#[test]
fn an_old_premise_visible_in_history_counts_even_after_correction() {
    let mut b = evidence();
    b.record(at(0), "c2", &["revise", "c", "备用钥匙换了位置"])
        .unwrap();
    assert_eq!(b.history("c").unwrap().len(), 2);
    assert!(b.preview(&["!d", "+b", "+c2"]).is_err());
    assert_eq!(
        b.preview(&["!d", "+b"]).unwrap().withdraw,
        ["a", "c2", "d", "e"]
    );
    apply(&mut b, "f", &["!d", "+b"]);
    assert!(b.history("c").is_err());
    assert!(b.get("b").is_ok());
}
