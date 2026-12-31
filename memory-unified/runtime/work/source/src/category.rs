//! Membership is attached to evidence, never inferred from another child of the same summary.
use crate::Result;
use std::collections::{BTreeMap, BTreeSet};
pub(crate) const SCOPE: &str = "@分类";
pub(crate) const FACT: &str = "事实记忆";
pub(crate) const EPISODE: &str = "情景记忆";
pub(crate) const WORK: &str = "工作记忆";
pub(crate) const RELATION: &str = "关系记忆";

pub(crate) fn id(label: &str) -> String {
    match label {
        FACT => "c-fact".into(),
        EPISODE => "c-episode".into(),
        WORK => "c-working".into(),
        RELATION => "c-relation".into(),
        other => format!("c-{other}"),
    }
}
/// Accept explicit category names and reject a partially malformed list as a unit.
pub(crate) fn parse(spec: &str) -> Result<Vec<String>> {
    let mut names = BTreeSet::new();
    for raw in spec.split(['+', '、', '，', ',']) {
        let name = raw.trim();
        if !name.ends_with("记忆")
            || !(3..=24).contains(&name.chars().count())
            || !name.chars().all(char::is_alphanumeric)
        {
            return Err("类别请用“事实记忆”或“情景记忆+关系记忆”等完整名称".into());
        }
        names.insert(name.to_owned());
    }
    Ok(names.into_iter().collect())
}

pub(crate) fn infer(text: &str) -> Vec<String> {
    let mut names = cues(text);
    if names.is_empty() {
        names.push(FACT.into());
    }
    names
}

// Unrecognized queries should not automatically prefer the fact category.
pub(crate) fn cues(text: &str) -> Vec<String> {
    let has = |list: &[&str]| list.iter().any(|s| text.contains(s));
    let mut names = Vec::new();
    if has(&[
        "额定",
        "型号",
        "规格",
        "参数",
        "电压是",
        "代号是",
        "指的是",
        "定义为",
        "出生于",
        "地址是",
        "生日是",
        "固定为",
        "长期",
        "我喜欢",
        "我习惯",
        "我的名字",
        "我的家乡",
        "不喜欢",
        "偏好",
        "每次都",
        "事实是",
    ]) {
        names.push(FACT.into());
    }
    if has(&[
        "昨天",
        "昨晚",
        "那天",
        "那晚",
        "那一晚",
        "当时",
        "上次",
        "上周",
        "去年",
        "小时候",
        "那次",
        "第一次",
        "首次",
        "记得那",
        "经历",
        "回忆起",
        "纪念",
        "终于",
        "刚才",
        "今天早上",
        "今晚去了",
        "今天去了",
        "那一年",
        "刚刚",
        "发生了",
    ]) {
        names.push(EPISODE.into());
    }
    let pending = has(&[
        "待办",
        "待处理",
        "待完成",
        "下一步",
        "接下来",
        "暂时",
        "先记下",
        "先别",
        "这次先",
        "目前要",
        "现在要",
        "正在",
        "提醒我",
        "别忘",
        "记得带",
        "计划",
        "打算",
        "还要",
        "需要",
        "还得",
        "明天",
        "后天",
        "下周",
        "截止",
        "尚未",
        "要做",
        "先做",
        "未完成",
        "优先",
        "稍后",
        "一会儿",
        "当前任务",
        "临时",
    ]);
    if pending
        && !has(&[
            "已经完成",
            "取消了",
            "不用再",
            "不再需要",
            "不必再",
            "已经结束",
            "不需要了",
        ])
    {
        names.push(WORK.into());
    }
    if has(&[
        "朋友",
        "同学",
        "同事",
        "家人",
        "爸",
        "妈",
        "哥哥",
        "妹妹",
        "姐姐",
        "弟弟",
        "伴侣",
        "恋人",
        "爱人",
        "妻子",
        "丈夫",
        "对象是",
        "女友",
        "男友",
        "男朋友",
        "女朋友",
        "室友",
        "邻居",
        "搭档",
        "师父",
        "导师",
        "是我的老师",
        "我们认识",
        "我们俩",
        "我们之间",
        "陪我",
        "我和他",
        "我和她",
        "帮我一起",
        "关系很好",
        "约定",
        "信任我",
        "我信任",
    ]) {
        names.push(RELATION.into());
    }
    for (label, cues) in [
        (
            "偏好记忆",
            &[
                "我喜欢",
                "最喜欢",
                "更喜欢",
                "偏好",
                "不喜欢",
                "我讨厌",
                "我更愿意",
                "我宁愿",
                "最爱吃",
            ][..],
        ),
        (
            "习惯记忆",
            &[
                "我习惯",
                "总是会",
                "我每天",
                "每次都",
                "惯例",
                "习惯了",
                "通常会",
            ],
        ),
        (
            "技能记忆",
            &[
                "的步骤",
                "操作方法",
                "操作流程",
                "诀窍",
                "技巧是",
                "做法是",
                "方法是",
                "我学会了",
            ],
        ),
        (
            "目标记忆",
            &[
                "我的目标",
                "我希望有一天",
                "长期目标",
                "今年的目标",
                "我的理想",
                "我的打算",
                "我的梦想",
            ],
        ),
        (
            "情绪记忆",
            &[
                "我很开心",
                "我好难过",
                "我很难过",
                "我好开心",
                "我很紧张",
                "感到焦虑",
                "让我失望",
                "我很害怕",
                "我有点难过",
                "感到安心",
            ],
        ),
        (
            "承诺记忆",
            &[
                "我答应",
                "答应了我",
                "许诺",
                "保证会",
                "我承诺",
                "说好了",
                "我们约好",
            ],
        ),
        (
            "决策记忆",
            &[
                "我决定",
                "我们决定",
                "最后选择",
                "最终采用",
                "决定采用",
                "定下来",
                "最终选定",
            ],
        ),
        (
            "边界记忆",
            &[
                "未经允许",
                "不允许",
                "绝对不要",
                "别再提",
                "只允许",
                "请勿",
                "我的底线",
            ],
        ),
    ] {
        if has(cues) {
            names.push(label.into());
        }
    }
    names
}

/// Repeated ways of describing different things can name a useful new class.
/// Do not promote a topic merely because it was mentioned often.
pub(crate) fn role(text: &str) -> Option<(&str, &str, &str)> {
    let clause = text
        .split(['，', '。', '！', '？', '；', '!', '?', ';'])
        .next()?
        .trim();
    let (subject, rest) = clause.split_once('的')?;
    let (role, value) = rest.split_once(['是', '为'])?;
    let (subject, role, value) = (subject.trim(), role.trim(), value.trim());
    if !(2..=20).contains(&subject.chars().count())
        || !(2..=10).contains(&role.chars().count())
        || value.chars().count() < 2
        || role.ends_with("记忆")
        || role.contains('的')
        || !role.chars().all(char::is_alphabetic)
        || matches!(
            subject,
            "我们" | "你们" | "他们" | "她们" | "这个" | "那个" | "自己"
        )
    {
        return None;
    }
    Some((subject, role, value))
}
#[derive(Default)]
struct Support<'a> {
    subjects: BTreeSet<&'a str>,
    values: BTreeSet<&'a str>,
    summaries: BTreeSet<&'a str>,
    sources: Vec<&'a str>,
}
/// Re-derive from active evidence so corrections and withdrawal can split categories again.
pub(crate) fn discovered(book: &crate::Book) -> BTreeMap<String, String> {
    let mut groups = BTreeMap::<&str, Support>::new();
    for id in book.current.values() {
        let f = &book.facts[id];
        if f.origin == crate::Origin::Manual {
            continue;
        }
        if let Some((subject, role, value)) = role(&f.text) {
            let s = groups.entry(role).or_default();
            s.subjects.insert(subject);
            s.values.insert(value);
            s.summaries.insert(&f.ids[1]);
            s.sources.push(id);
        }
    }
    let mut labels = BTreeMap::new();
    for (role, s) in groups {
        if s.subjects.len() >= 2 && s.values.len() >= 2 && s.summaries.len() >= 2 {
            for id in s.sources {
                labels.insert(id.into(), format!("{role}记忆"));
            }
        }
    }
    labels
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn task_context_is_different_from_a_career() {
        assert_eq!(infer("我的工作是做硬件"), [FACT]);
        assert_eq!(infer("明天带工具箱"), [WORK]);
        assert_eq!(infer("待办已经完成"), [FACT]);
    }
    #[test]
    fn a_category_can_be_extended_without_counting_a_duplicate() {
        assert_eq!(parse("技能记忆+技能记忆").unwrap(), ["技能记忆"]);
        assert!(parse("事实记忆+").is_err());
        assert!(parse("项目").is_err());
    }
}
