//! Synthetic examples distinct from the user acceptance questions.
use memory_net::{Book, Phase, timestamp};
fn t() -> memory_net::Time {
    timestamp("2026-10-09T15:35:00+08:00").unwrap()
}
fn sample() -> Book {
    let mut b = Book::default();
    for (id, line) in [
        ("one", "南城维修铺的保修卡收在黄色文件夹里。"),
        ("two", "客厅的沙发套要换成黄色。"),
        ("three", "去北区取货，快件编号为 PK-037。"),
    ] {
        b.record(t(), id, &["add", line]).unwrap();
    }
    b
}
#[test]
fn conversational_search_and_a_typo_keep_the_distinctive_anchor() {
    let g = sample().graph(t()).unwrap();
    for q in [
        "能帮我想想，之前那张保修卡到底放到哪个地方去了吗？",
        "我在南城办的保休卡放哪儿了",
        "保修卡",
    ] {
        let r = g.search(q, None);
        assert_eq!(
            r.first().map(|h| h.sources[0].id.as_str()),
            Some("one"),
            "{q}: {r:?}"
        );
    }
    for q in [
        "PK-03",
        "我那件 PK-038 的快件要去哪儿取？",
        "PK-37",
        "南城 PK-038",
    ] {
        assert!(g.search(q, None).is_empty(), "{q}");
    }
    assert_eq!(
        g.search("快件 PK-037 该去哪里拿？", None)[0].sources[0].id,
        "three"
    );
}
#[test]
fn links_are_searchable_from_the_reason_but_only_with_evidence() {
    let mut b = sample();
    b.record(
        t(),
        "match",
        &["link", "#1", "#3", "direct", "准备参加周末展览"],
    )
    .unwrap();
    let g = b.graph(t()).unwrap();
    let r = g.search("周末展览", None);
    assert!(
        r.iter()
            .any(|h| h.reason.contains("周末展览") && h.reason.contains("match"))
    );
    for id in ["one", "three"] {
        assert!(
            r.iter()
                .filter(|h| h.phase != Phase::Context)
                .any(|h| h.sources.iter().any(|s| s.id == id))
        );
    }
    b.record(t(), "deny", &["link", "#1", "#3", "deny", "两个安排无关"])
        .unwrap();
    assert!(b.graph(t()).unwrap().search("周末展览", None).is_empty());
}
#[test]
fn implicit_date_filters_first_and_never_uses_an_invisible_title() {
    let mut b = sample();
    let later = t() + chrono::Duration::days(1);
    b.record(later, "new", &["append", "#1", "保修卡已经交给同事"])
        .unwrap();
    let g = b.graph(later).unwrap();
    for q in [
        "昨天我把保修卡放哪了？",
        "2026年10月9日下午三点到四点之间的保修卡",
    ] {
        let r = g.search(q, None);
        assert_eq!(r[0].sources[0].id, "one");
        assert!(
            !r.iter()
                .any(|h| h.sources.iter().any(|s| s.id == "new") || h.reason.contains("同事"))
        );
    }
}
#[test]
fn cross_day_edges_do_not_reveal_later_proof_on_a_restricted_search() {
    let mut b = sample();
    let later = t() + chrono::Duration::days(1);
    b.record(later, "link", &["link", "#1", "#3", "direct", "新添的收据"])
        .unwrap();
    let g = b.graph(later).unwrap();
    assert!(
        !g.search("保修卡", Some(t().date_naive()))
            .iter()
            .any(|h| h.reason.contains("新添的收据"))
    );
}

#[test]
fn an_event_can_supply_a_missing_time_but_not_an_unrelated_sibling() {
    let mut b = Book::default();
    for (id, title, topic, body) in [
        ("a", "夜航", "选座", "乘船记得带软垫"),
        ("b", "夜航", "出发", "周三下午四点在码头出发"),
        ("c", "夜航", "行李", "可以带一个小背包"),
        ("d", "晚饭", "订位", "周三下午五点吃烤鱼"),
    ] {
        b.record(t(), id, &["add", "工作记忆", title, topic, body])
            .unwrap();
    }
    let g = b.graph(t()).unwrap();
    let ids: Vec<_> = g
        .deep_search("我带软垫的那回是约了几点？", None)
        .into_iter()
        .filter(|h| h.phase == Phase::Original)
        .flat_map(|h| h.sources)
        .map(|s| s.id.as_str())
        .collect();
    assert_eq!(ids, ["a", "b"]);
}

#[test]
fn a_reason_is_visible_even_when_both_ends_are_in_the_question() {
    let mut b = sample();
    b.record(
        t(),
        "join",
        &["link", "#1", "#2", "direct", "参加社区展售会"],
    )
    .unwrap();
    let g = b.graph(t()).unwrap();
    assert!(
        g.search("保修卡跟沙发套有什么关系？", None)
            .iter()
            .any(|h| h.reason.contains("参加社区展售会"))
    );
    assert!(
        !g.deep_search("保修卡跟沙发套有什么关系？", None)
            .iter()
            .any(|h| h.reason.contains("参加社区展售会"))
    );
}

#[cfg(target_os = "macos")]
#[test]
fn an_unshared_synonym_can_surface_a_candidate_on_the_mac() {
    let mut b = Book::default();
    b.record(t(), "ride", &["add", "单车停在车棚里。"]).unwrap();
    let g = b.graph(t()).unwrap();
    let r = g.retrieve("自行车", None, None, true).unwrap();
    if !r.degraded {
        assert_eq!(r.hits[0].sources[0].id, "ride");
        assert!(r.hits[0].reason.contains("需核对"));
    }
}

#[test]
fn two_out_of_window_hints_do_not_turn_into_a_visible_link() {
    let mut b = sample();
    let tomorrow = t() + chrono::Duration::days(1);
    for (id, explanation) in [
        ("hint1", "临近演出才增加的旁证"),
        ("hint2", "演出开幕前新添的印证"),
    ] {
        b.record(tomorrow, id, &["link", "#1", "#3", "hint", explanation])
            .unwrap();
    }
    let g = b.graph(tomorrow).unwrap();
    assert!(
        g.search("保修卡", None)
            .iter()
            .any(|h| h.phase == Phase::Related)
    );
    assert!(
        !g.search("保修卡", Some(t().date_naive()))
            .iter()
            .any(|h| h.phase == Phase::Related)
    );
}

#[test]
fn short_colloquial_questions_keep_the_object() {
    let g = sample().graph(t()).unwrap();
    assert_eq!(
        g.search("快件呢？", None)
            .first()
            .map(|h| &h.sources[0].id[..]),
        Some("three")
    );
}

#[test]
fn repeated_search_never_reuses_a_withdrawn_source_or_crosses_books() {
    let mut cache = memory_net::SearchCache::default();
    let mut b = sample();
    let lookup = |book: &Book, cache: &mut memory_net::SearchCache| {
        let g = book.graph(t()).unwrap();
        let q = "南城那份保修卡怎么找";
        let r = g.retrieve_cached(q, None, None, true, cache).unwrap();
        assert_eq!(r.hits, g.search(q, None));
        r.hits
            .iter()
            .any(|h| h.sources.iter().any(|s| s.text.contains("黄色文件夹")))
    };
    assert!(lookup(&b, &mut cache));
    assert!(lookup(&b, &mut cache));
    b.record(t(), "r", &["revise", "one", "保修卡改放蓝色书包"])
        .unwrap();
    assert!(!lookup(&b, &mut cache));
    b.record(t(), "hide", &["trash", "#1"]).unwrap();
    assert!(!lookup(&b, &mut cache));
    let mut other = Book::default();
    other
        .record(t(), "one", &["add", "南城保修卡在箱子里"])
        .unwrap();
    assert!(!lookup(&other, &mut cache));
}

#[test]
fn a_long_relation_query_recovers_a_pair_even_when_neither_item_is_named() {
    let mut b = Book::default();
    b.record(t(), "p", &["add", "外套里找到一个小指南针。"])
        .unwrap();
    b.record(t(), "q", &["add", "装裱剩的硬纸板还在。"])
        .unwrap();
    b.record(
        t(),
        "r",
        &["link", "#1", "#2", "direct", "给学生做磁场实验的教具。"],
    )
    .unwrap();
    for i in 0..8 {
        b.record(
            t(),
            &format!("x{i}"),
            &["add", &format!("给学生做手工的笔分到了第{i}桌。")],
        )
        .unwrap();
    }
    let query = "那次物理课上演示磁场的教具，我打算拿哪两样材料拼在一起呀？";
    let g = b.graph(t()).unwrap();
    let hits = g.search(query, None);
    for id in ["p", "q"] {
        assert!(
            hits.iter()
                .any(|h| h.phase != Phase::Context && h.sources.iter().any(|s| s.id == id)),
            "{hits:?}"
        );
    }
    assert!(hits.iter().any(|h| h.reason.contains("磁场实验的教具")));
    assert!(hits.iter().filter(|h| h.phase == Phase::Related).count() <= 5);
    assert!(
        g.deep_search(query, None)
            .iter()
            .all(|h| !h.reason.contains("磁场实验的教具"))
    );
    b.record(t(), "no", &["link", "#1", "#2", "deny", "取消这次组合"])
        .unwrap();
    assert!(
        b.graph(t())
            .unwrap()
            .search(query, None)
            .iter()
            .all(|h| !h.reason.contains("磁场实验的教具"))
    );
}

#[test]
fn a_sequence_of_independent_actions_does_not_request_revision_history() {
    let g = sample().graph(t()).unwrap();
    for q in [
        "出门先拿什么，最后谁关的门？",
        "我把钥匙收在哪儿，后来谁帮我开的门？",
        "我从展览回家以后给谁打了电话？",
    ] {
        assert!(!g.retrieve(q, None, None, true).unwrap().history, "{q}");
    }
}
