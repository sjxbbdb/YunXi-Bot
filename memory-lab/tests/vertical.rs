use memory_net::{Book, Phase, Time, timestamp};

fn now() -> Time {
    timestamp("2026-12-22T10:00:00+08:00").unwrap()
}
fn archive(size: usize) -> Book {
    let mut b = Book::default();
    for (id, class, body) in [
        ("place", "情景记忆", "在旧船坞参观时，大家躲进了底舱。"),
        ("fear", "情绪记忆", "怕缆绳断掉。"),
    ] {
        b.record(now(), id, &["add", class, "船坞参观", id, body])
            .unwrap();
    }
    for i in 0..size {
        let id = format!("x{i}");
        let text = format!("管理员归档的照片标识是 X{i}。");
        b.record(now(), &id, &["add", "事实记忆", "船坞参观", &id, &text])
            .unwrap();
    }
    b
}
const ASK: &str = "船坞参观那次躲去了哪儿，我当时最担心什么？";
#[test]
fn a_growing_event_still_returns_the_complementary_source_before_expansion() {
    for n in [0, 1, 2, 32] {
        let g = archive(n).graph(now()).unwrap();
        let h = g.retrieve(ASK, None, None, false).unwrap().hits;
        for id in ["place", "fear"] {
            assert!(
                h.iter().any(|x| x.phase == Phase::Original
                    && x.path[1] == "e-place"
                    && x.sources.iter().any(|s| s.id == id)),
                "size {n}, missing {id}"
            );
        }
        assert!(
            h.iter()
                .filter(|x| x.phase == Phase::Original)
                .all(|x| x.sources.iter().all(|s| !s.id.starts_with('x')))
        );
    }
}
#[test]
fn a_visible_summary_cannot_restore_retracted_or_out_of_scope_siblings() {
    let mut b = archive(3);
    let later = now() + chrono::Duration::days(1);
    b.record(later, "change", &["revise", "fear", "怕梯子滑落。"])
        .unwrap();
    let g = b.graph(later).unwrap();
    for h in [
        g.deep_search(ASK, Some(now().date_naive())),
        g.deep_search(&format!("情景记忆 {ASK}"), None),
    ] {
        assert!(
            h.iter()
                .all(|x| x.sources.iter().all(|s| s.id != "change" && s.id != "fear"))
        );
    }
    let full = g.deep_search(ASK, None);
    assert!(
        full.iter()
            .all(|x| x.sources.iter().all(|s| s.id != "fear"))
    );
    assert!(
        full.iter()
            .any(|x| x.phase == Phase::Original && x.sources.iter().any(|s| s.id == "change"))
    );
    b.record(later, "hide", &["trash", "change"]).unwrap();
    assert!(
        b.graph(later)
            .unwrap()
            .search(ASK, None)
            .iter()
            .all(|x| x.sources.iter().all(|s| s.id != "change" && s.id != "fear"))
    );
}
#[test]
fn a_shared_parent_does_not_override_product_ids_or_cross_source_filters() {
    let g = archive(3).graph(now()).unwrap();
    for q in [
        "船坞参观 X99 当时最担心什么？",
        "情景记忆+情绪记忆 船坞参观当时最担心什么？",
    ] {
        assert!(g.deep_search(q, None).is_empty());
    }
}

#[test]
fn naming_an_event_can_recover_a_unique_role_without_matching_words() {
    let g = archive(8).graph(now()).unwrap();
    let r = g
        .retrieve("船坞参观那次我当时最担心什么？", None, None, true)
        .unwrap();
    assert_eq!(r.hits[0].sources[0].id, "fear");
    let route = r.route.unwrap();
    assert_eq!(route.followed, Some("e-place"));
    assert_eq!(route.examined, 10);
    assert!(route.local_only);
    assert_eq!(route.local, ["fear"]);
}
#[test]
fn a_cause_question_may_need_proof_outside_the_selected_event() {
    let mut b = archive(3);
    b.record(
        now(),
        "cause",
        &["add", "事实记忆", "复盘记录", "原因", "地脚螺栓长期松动。"],
    )
    .unwrap();
    b.record(
        now(),
        "link",
        &["link", "#2", "#6", "direct", "船坞参观记录里缆绳断掉的原因"],
    )
    .unwrap();
    let g = b.graph(now()).unwrap();
    let r = g
        .retrieve(
            "船坞参观那次躲去了哪儿，当时缆绳为什么断掉？",
            None,
            None,
            true,
        )
        .unwrap();
    assert!(!r.route.unwrap().local_only);
    assert!(
        r.hits
            .iter()
            .any(|h| h.sources.iter().any(|s| s.id == "cause") && h.reason.contains("link"))
    );
}
