//! Check actual cold starts. Never open a user's notebook.
use std::{fs, path::PathBuf, process::Command};
struct Trial(PathBuf);
impl Trial {
    fn new(name: &str) -> Self {
        let base =
            PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../data/acceptance/memory-net-v1");
        fs::create_dir_all(&base).unwrap();
        let path = base.join(format!(
            "{name}-{}-{}.mem",
            std::process::id(),
            chrono::Utc::now().timestamp_nanos_opt().unwrap()
        ));
        assert!(!path.exists());
        Self(path)
    }
    fn run(&self, time: &str, args: &[&str]) -> String {
        let out = Command::new(env!("CARGO_BIN_EXE_memory-net"))
            .arg(&self.0)
            .args(["--at", time])
            .args(args)
            .output()
            .unwrap();
        assert!(
            out.status.success(),
            "{:?}",
            String::from_utf8_lossy(&out.stderr)
        );
        String::from_utf8(out.stdout).unwrap()
    }
    fn reject(&self, args: &[&str]) {
        let before = fs::read(&self.0).unwrap();
        let result = Command::new(env!("CARGO_BIN_EXE_memory-net"))
            .arg(&self.0)
            .args(args)
            .output()
            .unwrap();
        assert!(!result.status.success());
        assert_eq!(before, fs::read(&self.0).unwrap());
    }
}
impl Drop for Trial {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.0);
    }
}
const T: &str = "2026-01-03T21:00:00+08:00";
const NEXT: &str = "2026-01-04T09:00:00+08:00";
const LATER: &str = "2026-07-04T09:00:00+08:00";

#[test]
fn cold_starts_reproduce_revision_history_then_withdraw_it() {
    let f = Trial::new("revision");
    let msg = ["add", "a", "样机", "重启测试", "批次甲", "十次都亮了"];
    f.run(T, &msg);
    assert!(f.run(T, &msg).contains("未重复"));
    f.run(NEXT, &["revise", "b", "a", "第七次没亮，电源接触不良"]);
    assert!(f.run(NEXT, &["deep", "重启测试"]).contains("电源接触不良"));
    assert!(!f.run(NEXT, &["search", "重启测试"]).contains("十次都亮了"));
    assert!(f.run(NEXT, &["history", "a"]).contains("十次都亮了"));
    f.reject(&["--at", T, "add", "other", "非法倒退"]);
    f.run(LATER, &["forget", "c", "b"]);
    assert!(f.run(LATER, &["show"]).is_empty());
    f.reject(&["--at", LATER, "history", "a"]);
    assert!(!f.run(LATER, &["export"]).contains("电源接触不良"));
}
#[test]
fn search_is_read_only_and_a_day_restricts_expansion() {
    let f = Trial::new("search");
    f.run(
        T,
        &["add", "a", "工作", "样机点亮", "测试", "第一块板子亮了"],
    );
    f.run(
        NEXT,
        &["add", "b", "生活", "收集", "瓶盖", "纪念品是汽水瓶盖"],
    );
    f.run(NEXT, &["link", "c", "t-a", "t-b", "direct", "纪念成功"]);
    let before = fs::read(&f.0).unwrap();
    let deep = f.run(NEXT, &["deep", "工作"]);
    let full = f.run(NEXT, &["search", "工作"]);
    assert!(full.starts_with(&deep) && full.contains("[关联]") && !deep.contains("[关联]"));
    assert!(
        !f.run(NEXT, &["search", "工作", "2026-01-03"])
            .contains("汽水")
    );
    assert!(f.run(NEXT, &["day", "2026-01-04"]).contains("瓶盖"));
    assert_eq!(before, fs::read(&f.0).unwrap());
    f.run(NEXT, &["link", "d", "t-b", "t-a", "deny", "说错了"]);
    assert_eq!(
        f.run(LATER, &["search", "工作"]),
        f.run(LATER, &["deep", "工作"])
    );
}
#[test]
fn automatic_grouping_and_edges_need_no_tags_or_link_commands() {
    let f = Trial::new("untagged");
    let s = "海边灯塔检修计划已经确认";
    f.run(T, &["add", "a", s]);
    f.run(T, &["add", "b", s]);
    f.run(NEXT, &["add", "c", "海边灯塔检修计划已经确认，周日出发"]);
    let g = f.run(NEXT, &["show"]);
    assert!(
        g.contains("提及 3") && g.contains("提及 2") && g.contains("↔"),
        "{g}"
    );
    assert_eq!(g.lines().filter(|s| s.contains(" L3 ")).count(), 1);
    assert!(f.run(NEXT, &["search", "灯塔检修"]).contains("周日出发"));
    f.run(NEXT, &["add", "d", "</script><mark>不执行</mark>"]);
    assert!(!f.run(NEXT, &["export"]).contains("</script><mark>"));
}
#[test]
fn temporary_edges_age_out_even_when_the_program_was_closed() {
    let f = Trial::new("edge");
    f.run(T, &["add", "a", "工程", "开机", "现象甲", "设备上电"]);
    f.run(T, &["add", "b", "工程", "复位", "现象乙", "声音异常"]);
    for (id, text) in [
        ("c", "同一电源"),
        ("d", "同一批器件"),
        ("e", "更换线缆后一起恢复"),
    ] {
        f.run(T, &["link", id, "e-a", "e-b", "hint", text]);
    }
    assert!(f.run(NEXT, &["show"]).contains("e-a ↔ e-b"));
    assert!(!f.run(LATER, &["show"]).contains('↔'));
    assert!(f.run(LATER, &["deep", "复位"]).contains("声音异常"));
}
#[test]
fn writer_lock_and_corrupted_tail_never_overwrite_a_store() {
    let f = Trial::new("broken");
    f.run(T, &["add", "a", "第一条"]);
    let lock = f.0.with_extension("mem.writing");
    fs::write(&lock, b"held").unwrap();
    f.reject(&["--at", NEXT, "add", "b", "第二条"]);
    assert_eq!(fs::read(&lock).unwrap(), b"held");
    fs::remove_file(lock).unwrap();
    let mut data = fs::read(&f.0).unwrap();
    data.pop();
    fs::write(&f.0, data).unwrap();
    f.reject(&["--at", NEXT, "add", "b", "第二条"]);
    f.reject(&["--at", NEXT, "show"]);
}

#[test]
fn new_categories_and_tree_paths_survive_replay_without_a_new_mention() {
    let f = Trial::new("open-classes");
    f.run(T, &["add", "a", "冰箱的预警信号是压缩机连续运行。"]);
    f.run(NEXT, &["add", "b", "轮胎的预警信号是胎压突然下降。"]);
    assert!(f.run(NEXT, &["categories"]).contains("预警信号记忆"));
    let before = f.run(NEXT, &["deep", "预警信号记忆"]);
    assert_eq!(before.matches("[记忆]").count(), 2);
    assert_eq!(before.matches("[未绑定来源]").count(), 2);
    assert!(!before.contains("[原话]"));
    f.run(NEXT, &["classify", "c", "a", "排障心得记忆+事实记忆"]);
    assert!(
        f.run(NEXT, &["deep", "排障心得记忆 压缩机"])
            .contains("压缩机连续运行")
    );
    assert!(!f.run(NEXT, &["categories"]).contains("预警信号记忆"));
    assert!(f.run(NEXT, &["show", "d-a"]).contains("提及 1"));
    f.run(NEXT, &["classify", "d", "a", "自动"]);
    assert_eq!(before, f.run(NEXT, &["deep", "预警信号记忆"]));
}

#[test]
fn range_alone_is_a_query_and_invalid_windows_do_not_match_everything() {
    let f = Trial::new("range-only");
    f.run(T, &["add", "a", "开会时讨论了电梯维护"]);
    f.run(NEXT, &["add", "b", "送修显示器"]);
    let window = f.run(LATER, &["between", T, NEXT]);
    assert!(window.contains("电梯维护") && !window.contains("显示器"));
    f.reject(&["--at", LATER, "search", "2026年2月30日的安排"]);
}
#[test]
fn history_is_explicit_and_current_search_does_not_mix_versions() {
    let f = Trial::new("history-question");
    f.run(T, &["add", "a", "音乐会原定在西区礼堂。"]);
    f.run(NEXT, &["revise", "b", "a", "音乐会改在城东剧院。"]);
    let q = f.run(LATER, &["search", "音乐会最初在哪儿，后来改到哪了？"]);
    assert!(q.contains("西区礼堂") && q.contains("城东剧院") && q.contains("历史"));
    assert!(
        !f.run(LATER, &["search", "音乐会现在在哪儿办？"])
            .contains("西区礼堂")
    );
    f.run(LATER, &["trash", "c", "#1"]);
    let q = f.run(LATER, &["search", "音乐会最初在哪儿，后来改到哪了？"]);
    assert!(!q.contains("西区礼堂") && !q.contains("城东剧院"));
}

#[test]
fn an_old_location_can_find_its_own_chain_only_on_a_history_request() {
    let f = Trial::new("old-name");
    f.run(T, &["add", "base", "签售安排在紫竹文化中心。"]);
    f.run(NEXT, &["revise", "new", "base", "签售改到古城客厅。"]);
    let q = "紫竹文化中心最初是怎么说的？";
    let hit = f.run(LATER, &["search", q]);
    assert!(hit.contains("[历史]") && hit.contains("古城客厅") && hit.contains("紫竹文化中心"));
    assert!(
        !f.run(LATER, &["search", "紫竹文化中心见？"])
            .contains("紫竹文化中心")
    );
    assert!(
        !f.run(LATER, &["search", q, "2026-01-03"])
            .contains("紫竹文化中心")
    );
    f.run(LATER, &["trash", "t", "#1"]);
    assert!(!f.run(LATER, &["search", q]).contains("紫竹文化中心"));
}

#[test]
fn stable_number_lookups_cannot_pick_a_number_in_the_text() {
    let f = Trial::new("numbers");
    f.run(T, &["add", "a", "小篮子"]);
    f.run(NEXT, &["add", "b", "大篮子装 1 个水杯"]);
    let today = f.run(LATER, &["search", "#1", "2026-01-04"]);
    assert!(!today.contains("篮子"));
    let yesterday = f.run(LATER, &["search", "#1", "2026-01-03"]);
    assert!(yesterday.contains("小篮子") && !yesterday.contains("大篮子"));
}

#[test]
fn contrast_recovers_both_versions_without_treating_any_change_as_a_history_request() {
    let f = Trial::new("contrast");
    f.run(T, &["add", "a", "读书会的签到台放在中庭。"]);
    f.run(NEXT, &["revise", "b", "a", "读书会的签到台移到了楼梯口。"]);
    let q = "读书会签到台从哪儿搬到哪儿了？";
    let out = f.run(LATER, &["search", q]);
    assert!(
        out.contains("[历史]") && out.contains("中庭") && out.contains("楼梯口"),
        "{out}"
    );
    for plain in ["读书会签到台现在搬到哪儿了？", "读书会签到台换过桌布吗？"]
    {
        assert!(!f.run(LATER, &["search", plain]).contains("中庭"));
    }
    assert!(!f.run(LATER, &["search", q, "2026-01-04"]).contains("中庭"));
    f.run(LATER, &["forget", "c", "#1"]);
    assert!(!f.run(LATER, &["search", q]).contains("中庭"));
}

#[test]
fn two_indistinguishable_history_matches_do_not_choose_by_message_id() {
    let f = Trial::new("ambiguous-revisions");
    f.run(T, &["add", "a", "南门交接点是黄亭"]);
    f.run(T, &["add", "b", "南门交接点是红亭"]);
    f.run(NEXT, &["revise", "c", "a", "新地点是左岸"]);
    f.run(NEXT, &["revise", "d", "b", "新地点是右岸"]);
    let result = f.run(LATER, &["search", "南门交接点原先在哪里？"]);
    assert!(!result.contains("[历史]"), "{result}");
}
#[test]
fn routing_explains_intersections_without_changing_the_notebook() {
    let f = Trial::new("routing");
    f.run(
        T,
        &[
            "add",
            "a",
            "关系记忆+工作记忆",
            "门卡交接",
            "交给谁",
            "同事还要领门卡",
        ],
    );
    let before = fs::read(&f.0).unwrap();
    let plan = f.run(T, &["route", "同事还要领什么门卡"]);
    assert!(plan.contains("优先 关系记忆") && plan.contains("优先 工作记忆"));
    assert!(plan.contains("共同命中的概括 e-a") && plan.contains("e-a → d-a"));
    assert_eq!(before, fs::read(&f.0).unwrap());
}
#[test]
fn one_old_leaf_keeps_each_distinct_answer_to_a_three_part_question() {
    let f = Trial::new("multi-witness");
    for (id, line) in [
        ("a", "工具存放在底舱。"),
        ("b", "信号旗是青色的。"),
        ("c", "饮料选了乌梅汁。"),
        ("d", "备用船票压在垫子下。"),
    ] {
        f.run(T, &["add", id, "事实记忆", "船坞参观", "出发前", line]);
    }
    let q = "船坞参观哪里存放了工具，什么颜色的信号旗，饮料选了哪种？";
    let displayed = f.run(LATER, &["deep", q]);
    for text in ["底舱", "青色", "乌梅汁"] {
        assert_eq!(displayed.matches(text).count(), 1, "{displayed}");
    }
    assert!(!displayed.contains("备用船票"), "{displayed}");
}
