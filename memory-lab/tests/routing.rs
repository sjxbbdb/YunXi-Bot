use memory_net::{Book, Phase, timestamp};
fn now() -> memory_net::Time {
    timestamp("2026-12-20T08:30:00+08:00").unwrap()
}
fn a_book() -> Book {
    let mut b = Book::default();
    for (id, classes, topic, body) in [
        (
            "a",
            "关系记忆+工作记忆",
            "温室交接",
            "同事明天打算在温室替我看水泵",
        ),
        (
            "b",
            "关系记忆",
            "水族馆交接",
            "同事在水族馆帮我交接闸门钥匙",
        ),
        ("c", "工作记忆", "水族馆交接", "明天去水族馆要记得带上铜环"),
        (
            "d",
            "事实记忆",
            "车库抽屉",
            "收据底部写着温室备件只在灰柜领取",
        ),
        ("e", "航海日志记忆", "北线", "出港后浮标挂了白旗"),
    ] {
        b.record(now(), id, &["add", classes, topic, id, body])
            .unwrap();
    }
    b
}

#[test]
fn different_categories_can_reach_a_shared_summary_without_combining_permissions() {
    let g = a_book().graph(now()).unwrap();
    let q = "同事接下来在水族馆交接，钥匙给谁，我还要带什么？";
    let recall = g.retrieve(q, None, None, false).unwrap();
    let trace = recall.route.unwrap();
    assert!(
        trace
            .classes
            .iter()
            .any(|c| c.id == "c-relation" && c.priority)
    );
    assert!(
        trace
            .classes
            .iter()
            .any(|c| c.id == "c-working" && c.priority)
    );
    assert!(trace.intersection.contains(&"e-b"));
    for id in ["b", "c"] {
        assert!(
            recall
                .hits
                .iter()
                .any(|h| h.phase == Phase::Original && h.sources.iter().any(|s| s.id == id))
        );
    }
    let strict = g.search(&format!("关系记忆+工作记忆 {q}"), None);
    assert!(strict.iter().all(|h| h.sources.iter().all(|s| s.id == "a")));
}

#[test]
fn multitag_evidence_is_ranked_once_and_an_outlying_detail_can_still_win() {
    let g = a_book().graph(now()).unwrap();
    let r = g
        .retrieve("同事接下来在温室打算替我看什么？", None, None, true)
        .unwrap();
    assert!(r.route.unwrap().intersection.contains(&"e-a"));
    assert_eq!(
        r.hits
            .iter()
            .filter(|h| h.phase == Phase::Original && h.id == "d-a")
            .count(),
        1
    );
    let r = g.search("同事说领取温室备件的灰柜在哪？", None);
    assert_eq!(r.first().unwrap().sources[0].id, "d");
}

#[test]
fn open_classes_are_routed_and_direct_number_lookups_stay_direct() {
    let g = a_book().graph(now()).unwrap();
    let r = g
        .retrieve("翻翻航海日志，出港后挂了哪种旗？", None, None, true)
        .unwrap();
    assert_eq!(r.route.unwrap().classes[0].id, "c-航海日志记忆");
    assert_eq!(r.hits[0].sources[0].id, "e");
    let numbered = g.retrieve("#1", None, None, true).unwrap();
    assert!(numbered.route.is_none());
    assert_eq!(numbered.hits[0].sources[0].id, "a");
}
#[test]
fn category_matches_do_not_override_an_explicit_message_date() {
    let g = a_book().graph(now()).unwrap();
    let r = g
        .retrieve(
            "同事明天在水族馆交接，钥匙给谁，我还要带什么？",
            None,
            None,
            true,
        )
        .unwrap();
    assert!(r.constrained && r.hits.is_empty());
    assert_eq!(r.route.unwrap().visible, 0);
}
#[test]
fn a_distinctive_topic_can_recover_categories_without_a_clue_word() {
    let g = a_book().graph(now()).unwrap();
    let r = g
        .retrieve("水族馆交接具体怎么样？", None, None, false)
        .unwrap();
    let plan = r.route.unwrap();
    assert!(plan.intersection.contains(&"e-b"));
    assert!(plan.classes.iter().filter(|c| c.priority).count() >= 2);
}
#[test]
fn a_first_experience_is_not_a_product_identifier() {
    let mut b = Book::default();
    for (id, text) in [
        ("a", "头一回玩滑翔伞，我在山脊起飞。"),
        ("b", "第二次玩滑翔伞，我在山脚起飞。"),
        ("c", "第一次检查的是雨伞的骨架。"),
    ] {
        b.record(now(), id, &["add", text]).unwrap();
    }
    let g = b.graph(now()).unwrap();
    let r = g
        .retrieve("第一次玩滑翔伞，我从哪里起飞？", None, None, false)
        .unwrap();
    assert!(r.route.is_some());
    assert_eq!(r.hits[0].sources[0].id, "a");
    assert!(r.hits.iter().all(|h| h.sources.iter().all(|s| s.id != "b")));
}
#[test]
fn two_questions_can_recover_the_other_side_of_a_shared_topic() {
    let mut b = Book::default();
    b.record(
        now(),
        "a",
        &[
            "add",
            "情景记忆",
            "营地日志",
            "地点",
            "山间露营躲雨进了旧水塔。",
        ],
    )
    .unwrap();
    b.record(
        now(),
        "b",
        &["add", "情绪记忆", "营地日志", "感受", "怕雷劈。"],
    )
    .unwrap();
    let g = b.graph(now()).unwrap();
    let r = g
        .retrieve(
            "山间露营那次躲雨去了哪里，我最担心什么？",
            None,
            None,
            false,
        )
        .unwrap();
    assert!(
        r.hits
            .iter()
            .any(|h| h.phase == Phase::Original && h.sources[0].id == "b")
    );
    let r = g
        .retrieve(
            "情景记忆 山间露营那次躲雨去了哪里，我最担心什么？",
            None,
            None,
            false,
        )
        .unwrap();
    assert!(r.hits.iter().all(|h| h.sources.iter().all(|s| s.id != "b")));
}
