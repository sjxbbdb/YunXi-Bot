use memory_net::{Book, Phase, Time, timestamp};
fn t() -> Time {
    timestamp("2026-12-21T21:08:00+08:00").unwrap()
}
#[test]
fn ordinary_input_is_grouped_by_memory_function_not_by_subject() {
    let mut b = Book::default();
    for (id, text) in [
        ("a", "控制板的额定电压是五伏。"),
        ("b", "昨天第一次看见海上日出。"),
        ("c", "明天要带备用电池。"),
        ("d", "小林是我的好朋友。"),
    ] {
        b.record(t(), id, &["add", text]).unwrap();
    }
    let g = b.graph(t()).unwrap();
    assert_eq!(g.nodes.values().filter(|n| n.layer == 3).count(), 4);
    for (name, id) in [
        ("事实记忆", "a"),
        ("情景记忆", "b"),
        ("工作记忆", "c"),
        ("关系记忆", "d"),
    ] {
        let h = g.deep_search(name, None);
        assert_eq!(h[0].sources[0].id, id);
        assert_eq!(h.iter().filter(|h| h.phase == Phase::Original).count(), 1);
    }
}
#[test]
fn a_multi_category_observation_has_two_paths_but_one_origin() {
    let mut b = Book::default();
    b.record(t(), "a", &["add", "昨晚小林陪我调通了样机。"])
        .unwrap();
    let g = b.graph(t()).unwrap();
    let hits = g.deep_search("样机", None);
    assert_eq!(
        hits.iter().filter(|h| h.phase == Phase::Original).count(),
        1
    );
    assert_eq!(g.nodes["d-a"].mentions, 1);
    assert_eq!(g.nodes["e-a"].mentions, 1);
    for name in ["情景记忆", "关系记忆"] {
        let matches = g.deep_search(name, None);
        assert_eq!(matches[0].id, "d-a");
        assert_eq!(g.nodes[matches[0].path[0]].label, name);
    }
}
#[test]
fn compact_summary_tracks_independent_details_and_revisions() {
    let mut b = Book::default();
    b.record(
        t(),
        "a",
        &["add", "事实记忆", "样机调试", "灯色", "指示灯为绿色。"],
    )
    .unwrap();
    b.record(
        t(),
        "b",
        &["add", "工作记忆", "样机调试", "计划", "下一步更换电池。"],
    )
    .unwrap();
    let g = b.graph(t()).unwrap();
    assert_eq!(g.nodes.values().filter(|n| n.layer == 2).count(), 1);
    assert_eq!(g.nodes["e-a"].sources.len(), 2);
    assert_eq!(g.deep_search("工作记忆", None)[0].id, "d-b");
    assert!(g.deep_search("工作记忆 绿色", None).is_empty());
    assert_eq!(g.deep_search("事实记忆 绿色", None)[0].id, "d-a");
    b.record(t(), "c", &["revise", "a", "指示灯为黄色。"])
        .unwrap();
    assert!(b.graph(t()).unwrap().search("绿色", None).is_empty());
    b.record(t(), "d", &["forget", "b"]).unwrap();
    let g = b.graph(t()).unwrap();
    assert!(!g.nodes.values().any(|n| n.label == "工作记忆"));
    assert_eq!(g.nodes["e-a"].sources.len(), 1);
}

#[test]
fn tree_graph_tree_ends_at_the_right_source_and_cannot_chain_another_hop() {
    let mut b = Book::default();
    for (id, category, summary, detail, text) in [
        ("a", "工作记忆", "安排排查", "供电问题", "下一步检查供电。"),
        ("b", "关系记忆", "和小林的约定", "约定", "小林答应帮忙。"),
        ("c", "事实记忆", "检查仪器", "表笔", "表笔是红色。"),
    ] {
        b.record(t(), id, &["add", category, summary, detail, text])
            .unwrap();
    }
    b.record(
        t(),
        "ab",
        &["link", "e-a", "e-b", "direct", "请小林协助排查"],
    )
    .unwrap();
    b.record(t(), "bc", &["link", "e-b", "e-c", "direct", "借来工具"])
        .unwrap();
    let g = b.graph(t()).unwrap();
    let primary = g.deep_search("供电问题", None);
    assert_eq!(primary[0].path, ["c-working", "e-a", "d-a"]);
    let all = g.search("供电问题", None);
    assert!(all.starts_with(&primary));
    assert_eq!(all.len(), primary.len() + 1);
    let h = all.last().unwrap();
    assert_eq!(h.path, ["e-a", "e-b", "d-b"]);
    assert_eq!(h.sources[0].id, "b");
    assert_eq!(h.phase, Phase::Related);
    assert!(
        g.search("工作记忆 供电问题", None)
            .iter()
            .all(|h| h.phase != Phase::Related)
    );
}
#[test]
fn a_class_edge_needs_specific_evidence_and_cannot_expose_every_member() {
    let mut b = Book::default();
    for (id, category, summary) in [
        ("a", "工作记忆", "订票"),
        ("b", "关系记忆", "同行人"),
        ("c", "工作记忆", "提交报告"),
        ("d", "关系记忆", "其他朋友"),
    ] {
        b.record(t(), id, &["add", category, summary, summary, summary])
            .unwrap();
        if id == "b" {
            b.record(
                t(),
                "link",
                &["link", "c-working", "c-relation", "direct", "结伴出游"],
            )
            .unwrap();
        }
    }
    let g = b.graph(t()).unwrap();
    let hits = g.search("订票", None);
    assert_eq!(
        hits.last().unwrap().path,
        ["c-working", "c-relation", "e-b", "d-b"]
    );
    assert!(!hits.iter().any(|h| h.sources.iter().any(|s| s.id == "d")));
    assert!(
        !g.search("提交报告", None)
            .iter()
            .any(|h| h.phase == Phase::Related)
    );
    b.record(t(), "swap", &["classify", "b", "事实记忆"])
        .unwrap();
    assert!(!b.graph(t()).unwrap().edges.iter().any(|e| !e.source));
}
#[test]
fn recategorization_and_feedback_preserve_identity_and_no_vote_is_doubled() {
    let mut b = Book::default();
    b.record(t(), "a", &["add", "小林是我的朋友。"]).unwrap();
    let before = b.graph(t()).unwrap();
    b.record(t(), "b", &["classify", "a", "事实记忆+关系记忆+事实记忆"])
        .unwrap();
    let g = b.graph(t()).unwrap();
    assert_eq!(g.nodes["d-a"].importance, before.nodes["d-a"].importance);
    assert_eq!(g.nodes["d-a"].mentions, 1);
    assert_eq!(g.nodes["e-a"].sources.len(), 1);
    assert_eq!(g.nodes["c-fact"].mentions, 1);
    assert_eq!(g.nodes["c-relation"].mentions, 1);
    assert_eq!(g.edges.iter().filter(|e| e.source).count(), 3);
    b.record(t(), "c", &["vote", "a", "+"]).unwrap();
    assert!(
        (b.graph(t()).unwrap().nodes["d-a"].importance - before.nodes["d-a"].importance - 0.05)
            .abs()
            < 1e-8
    );
    b.record(t(), "d", &["classify", "a", "自动"]).unwrap();
    assert!(!b.graph(t()).unwrap().nodes.contains_key("c-fact"));
}
#[test]
fn an_unlisted_category_grows_from_distinct_subjects_and_can_retire() {
    let mut b = Book::default();
    let s = "冰箱的预警信号是压缩机连续运行。";
    for id in ["a", "b"] {
        b.record(t(), id, &["add", s]).unwrap();
    }
    assert!(
        b.graph(t())
            .unwrap()
            .deep_search("预警信号记忆", None)
            .is_empty()
    );
    b.record(t(), "c", &["add", "轮胎的预警信号是胎压突然下降。"])
        .unwrap();
    let g = b.graph(t()).unwrap();
    let hits = g.deep_search("预警信号记忆", None);
    assert_eq!(
        hits.iter().filter(|h| h.phase == Phase::Original).count(),
        2
    );
    assert_eq!(g.nodes["c-预警信号记忆"].mentions, 3);
    assert_eq!(g.nodes["d-a"].mentions, 2);
    b.record(t(), "d", &["forget", "c"]).unwrap();
    let g = b.graph(t()).unwrap();
    assert!(!g.nodes.contains_key("c-预警信号记忆"));
    assert_eq!(g.deep_search("压缩机", None)[0].id, "d-a");
}
#[test]
fn memory_roles_extend_beyond_the_first_four_and_are_not_topic_names() {
    let mut b = Book::default();
    for (id, text) in [
        ("a", "我更喜欢安静的咖啡馆。"),
        ("b", "我习惯早起后先出门散步。"),
        ("c", "修车的步骤是先检查胎压，再看气门芯。"),
        ("d", "我的目标是独立完成一场马拉松。"),
    ] {
        b.record(t(), id, &["add", text]).unwrap();
    }
    let g = b.graph(t()).unwrap();
    for name in ["偏好记忆", "习惯记忆", "技能记忆", "目标记忆"] {
        assert!(!g.deep_search(name, None).is_empty(), "{name}");
    }
    assert!(
        g.nodes
            .values()
            .all(|n| n.layer != 3 || !n.label.contains("咖啡馆"))
    );
}
#[test]
fn a_user_defined_category_does_not_require_an_inference_rule() {
    let mut b = Book::default();
    b.record(t(), "a", &["add", "看完灯光后，我们沿着海边往回走。"])
        .unwrap();
    b.record(t(), "b", &["classify", "a", "旅程转折记忆+情景记忆"])
        .unwrap();
    let g = b.graph(t()).unwrap();
    assert_eq!(
        g.deep_search("旅程转折记忆+情景记忆 海边", None)[0].id,
        "d-a"
    );
    assert_eq!(g.nodes["c-旅程转折记忆"].mentions, 1);
}
#[test]
fn summary_exposes_the_corrected_result_and_retracts_obsolete_clauses() {
    let mut b = Book::default();
    b.record(
        t(),
        "a",
        &["add", "事实记忆", "重启测试", "结果", "十次都亮了。"],
    )
    .unwrap();
    b.record(
        t(),
        "b",
        &["add", "事实记忆", "重启测试", "环境", "用的是桌面电源。"],
    )
    .unwrap();
    b.record(
        t(),
        "c",
        &["revise", "a", "第七次没有亮，供电线松了，实际九次成功。"],
    )
    .unwrap();
    let g = b.graph(t()).unwrap();
    let summary = &g.nodes["e-a"].summary;
    assert!(
        summary.contains("九次成功")
            && summary.contains("桌面电源")
            && !summary.contains("十次都亮了"),
        "{summary}"
    );
}
#[test]
fn identical_summary_scope_never_merges_different_user_categories_during_filter() {
    let mut b = Book::default();
    b.record(
        t(),
        "a",
        &["add", "事实记忆", "出游", "行程", "票价为三十元。"],
    )
    .unwrap();
    b.record(
        t(),
        "b",
        &["add", "情景记忆", "出游", "行程", "那天看到了彩虹。"],
    )
    .unwrap();
    let g = b.graph(t()).unwrap();
    let hits = g.search("情景记忆 行程", None);
    assert!(hits.iter().all(|h| h.sources.iter().all(|s| s.id == "b")));
    assert!(g.search("情景记忆+事实记忆", None).is_empty());
}
#[test]
fn unknown_title_ending_in_memory_remains_a_text_query() {
    let mut b = Book::default();
    b.record(t(), "a", &["add", "海边的夏天是我童年的记忆。"])
        .unwrap();
    assert!(
        !b.graph(t())
            .unwrap()
            .deep_search("童年的记忆", None)
            .is_empty()
    );
}
#[test]
fn reclassifying_a_record_must_not_match_a_hidden_siblings_generated_title() {
    let mut b = Book::default();
    b.record(t(), "a", &["add", "海边灯塔检修计划已经确认，留下纪念。"])
        .unwrap();
    b.record(t(), "b", &["add", "海边灯塔检修计划已经确认，安排出发。"])
        .unwrap();
    b.record(t(), "c", &["classify", "b", "旅行记忆"]).unwrap();
    let g = b.graph(t()).unwrap();
    assert!(g.deep_search("旅行记忆 纪念", None).is_empty());
}

fn shared_detail() -> Book {
    let mut b = Book::default();
    for (id, text) in [
        ("a", "蓝鲸货柜编号 AB-179，存放备用电机。"),
        ("b", "红兔货柜编号 CD-365，存放消防沙。"),
    ] {
        b.record(t(), id, &["add", "工作记忆", "设备查验", "两处设备", text])
            .unwrap();
    }
    b.record(t(), "c", &["classify", "#2", "隐私记忆"]).unwrap();
    b
}
#[test]
fn exact_hit_never_claims_a_nonmatching_siblings_category_or_empty_source() {
    let g = shared_detail().graph(t()).unwrap();
    let hits = g.deep_search("AB-179", None);
    assert_eq!(hits[0].sources[0].id, "a");
    assert!(hits[0].reason.contains("工作记忆") && !hits[0].reason.contains("隐私记忆"));
    assert!(
        hits.iter()
            .all(|h| h.id != "c-隐私记忆" && !h.sources.is_empty())
    );
}
#[test]
fn number_lookup_builds_the_path_from_the_requested_source_only() {
    let g = shared_detail().graph(t()).unwrap();
    for (q, root, source) in [("#1", "c-working", "a"), ("#2", "c-隐私记忆", "b")] {
        let hits = g.search(q, None);
        assert_eq!(hits.len(), 3);
        assert!(
            hits.iter()
                .all(|h| h.path[0] == root && h.sources.len() == 1 && h.sources[0].id == source)
        );
    }
}
#[test]
fn a_window_limits_evidence_without_relearning_categories_from_one_day() {
    let mut b = Book::default();
    let next = t() + chrono::Duration::days(1);
    b.record(t(), "a", &["add", "冰箱的预警信号是压缩机连续运行。"])
        .unwrap();
    b.record(next, "b", &["add", "轮胎的预警信号是胎压突然下降。"])
        .unwrap();
    for (i, expected) in [true, false, true].into_iter().enumerate() {
        if i > 0 {
            b.record(
                next,
                &format!("move{i}"),
                &[if expected { "restore" } else { "trash" }, "#2"],
            )
            .unwrap();
        }
        let full = b.graph(next).unwrap();
        let window = b.between(next, t(), next).unwrap();
        let q = "预警信号记忆";
        let day = full.deep_search(q, Some(t().date_naive()));
        let interval = window.deep_search(q, None);
        assert_eq!(!day.is_empty(), expected);
        assert_eq!(!interval.is_empty(), expected);
        assert!(
            interval
                .iter()
                .all(|h| h.sources.iter().all(|s| s.id == "a"))
        );
        assert!(!window.nodes.contains_key("d-b"));
    }
}
#[test]
fn removing_a_categorys_last_source_does_not_turn_it_into_a_title_search() {
    let mut b = Book::default();
    b.record(
        t(),
        "a",
        &["add", "出行记忆", "路线", "安排", "星期二前往西湖。"],
    )
    .unwrap();
    b.record(
        t(),
        "b",
        &[
            "add",
            "工作记忆",
            "资料",
            "杂志",
            "杂志《出行记忆》位于图书馆。",
        ],
    )
    .unwrap();
    b.record(t(), "c", &["trash", "#1"]).unwrap();
    let g = b.graph(t()).unwrap();
    assert!(!g.nodes.contains_key("c-出行记忆"));
    assert!(g.search("出行记忆", None).is_empty());
    assert!(!g.search("图书馆", None).is_empty());
    b.record(t(), "d", &["restore", "#1"]).unwrap();
    assert_eq!(
        b.graph(t()).unwrap().deep_search("出行记忆", None)[0].sources[0].id,
        "a"
    );
    b.record(t(), "e", &["classify", "#1", "计划记忆"]).unwrap();
    assert!(b.graph(t()).unwrap().search("出行记忆", None).is_empty());
}
