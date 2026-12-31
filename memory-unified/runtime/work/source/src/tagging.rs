//! Local, deterministic write-time labels. A rule score describes evidence
//! strength, never a probability, user approval or permission to act.
use super::{Book, Result, category};
use std::collections::BTreeMap;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Origin {
    Manual,
    Automatic,
    Discovered,
    Legacy,
    Uncertain,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Tag<'a> {
    pub category: &'a str,
    pub origin: Origin,
    pub strength: u8,
    pub evidence: Option<&'a str>,
}

// A v2 tag belongs to one version of one source. Store UTF-8 byte offsets
// instead of duplicating pieces of a possibly sensitive message in the log.
pub(crate) type Marks = BTreeMap<String, (u8, usize, usize)>;
#[derive(Clone, Copy)]
pub(crate) enum Mode<'a> {
    Write,
    Legacy,
    Stored(&'a str),
}
pub(crate) struct Assignment {
    pub classes: Vec<String>,
    pub origin: Origin,
    pub marks: Marks,
    pub metadata: String,
}
impl Mode<'_> {
    pub fn prepare(self, text: Option<&str>, labels_op: bool) -> Result<Assignment> {
        let mut marks = Marks::new();
        let (classes, origin, metadata) = match text {
            None => (
                vec![],
                Origin::Manual,
                if labels_op { "manual" } else { "-" }.to_owned(),
            ),
            Some(text) if matches!(self, Self::Legacy) => {
                (category::infer(text), Origin::Legacy, "legacy".into())
            }
            Some(text) => {
                match self {
                    Self::Stored(raw) => marks = decode_marks(text, raw)?,
                    _ => {
                        for (name, (weight, clause)) in infer_v1(text) {
                            // All nonempty matches borrow the actual clause. A preceding
                            // question may contain the same words but is not evidence.
                            let start = if clause.is_empty() {
                                0
                            } else {
                                clause.as_ptr().addr() - text.as_ptr().addr()
                            };
                            marks.insert(name.into(), (weight, start, start + clause.len()));
                        }
                    }
                }
                let mut meta = String::from("auto1");
                for (name, (weight, start, end)) in &marks {
                    meta.push_str(&format!("|{name}:{weight}:{start}:{end}"));
                }
                (marks.keys().cloned().collect(), Origin::Automatic, meta)
            }
        };
        if let Self::Stored(raw) = self
            && raw != metadata
        {
            return Err("类别标签与原始操作不匹配".into());
        }
        Ok(Assignment {
            classes,
            origin,
            marks,
            metadata: if matches!(self, Self::Legacy) {
                "legacy".into()
            } else {
                metadata
            },
        })
    }
}
fn decode_marks(text: &str, meta: &str) -> Result<Marks> {
    const BAD: &str = "类别标签或原文范围无效";
    let mut marks = Marks::new();
    for part in meta.strip_prefix("auto1|").ok_or(BAD)?.split('|') {
        let mut fields = part.split(':');
        let name = fields.next().ok_or(BAD)?;
        let score = fields.next().ok_or(BAD)?.parse::<u8>().map_err(|_| BAD)?;
        let start = fields
            .next()
            .ok_or(BAD)?
            .parse::<usize>()
            .map_err(|_| BAD)?;
        let end = fields
            .next()
            .ok_or(BAD)?
            .parse::<usize>()
            .map_err(|_| BAD)?;
        if score > 100
            || fields.next().is_some()
            || category::parse(name)? != [name]
            || marks.contains_key(name)
            || text.get(start..end).is_none()
            || if name == UNCERTAIN {
                score != 0 || start != 0 || end != 0
            } else {
                score == 0 || start == end
            }
        {
            return Err(BAD.into());
        }
        marks.insert(name.to_owned(), (score, start, end));
    }
    if marks.contains_key(UNCERTAIN) && marks.len() != 1 {
        return Err(BAD.into());
    }
    Ok(marks)
}

const FACT: &str = category::FACT;
const WORK: &str = category::WORK;
const REL: &str = category::RELATION;
const EP: &str = category::EPISODE;
const PREF: &str = "偏好记忆";
const HABIT: &str = "习惯记忆";
const SKILL: &str = "技能记忆";
const GOAL: &str = "目标记忆";
const FEEL: &str = "情绪记忆";
const PROMISE: &str = "承诺记忆";
const DECISION: &str = "决策记忆";
const LIMIT: &str = "边界记忆";
const UNCERTAIN: &str = "待归类记忆";

// Keep adjacent words together. Combining a negation or a cancellation with
// cues in a different clause would discard the other half of a compound note.
const CUES: &[(&str, u8, &str)] = &[
    (
        FACT,
        90,
        "额定 型号 规格 参数 电压是 代号 编号 尺寸 出生 生日 地址 家乡 全名 名字 叫做 叫作 电话是 固定为 颜色是 全称 定义为 指的是 有效期 位置在 住在 位于 开放时间 营业时间 存放在 容量是 自带 生产日期 出厂 序列号 保质期 门牌 身高 体重 位数 一共 总共 固定在 开门时间 是分开 家在 归我 属于 所有权 名下 数量 号码 由我保管",
    ),
    (
        WORK,
        90,
        "待办 待处理 下一步 接下来 正在 记得带 记着 记得要 提醒 别忘 别漏 别落下 还要 还得 还剩 还没 要记得 要去 要带 要把 得把 得去 得在 待会 稍后 回头 抽空 临时 尽快 轮到我 该我 我得 该去 交给我办 先得 先把 安排 打算 计划 优先 截止 之前要 需要 届时",
    ),
    (
        WORK,
        70,
        "明早 明晚 明天 明日 后天 下周 下个月 下星期 一会儿 下班前 今晚要 今天得 下班后 之前得 记得取 记得叫 记得拿 别漏掉 别落下",
    ),
    (
        REL,
        90,
        "朋友 同僚 同事 同学 工友 亲戚 邻居 队友 同桌 同伴 室友 舍友 同屋 搭档 发小 闺蜜 老乡 校友 师傅 师父 导师 师兄 师姐 徒弟 恋人 对象是 爱人 伴侣 家人 同居 夫妻 合伙人 认识的 忘年交 老搭档 男友 女友 亲人",
    ),
    (
        REL,
        80,
        "爸 妈 姐 哥 妹 弟 嫂子 爷爷 奶奶 外婆 外公 姥姥 姥爷 舅舅 姑姑 叔叔 阿姨 丈夫 妻子 老公 老婆 儿子 女儿 陪我 我陪 替我 我跟他 我跟她 我和他 我和她 跟我一起 我俩 我们俩 和小 跟小 和阿 跟阿 亲爸 亲妈 表亲 一起长大 一块长大",
    ),
    (
        EP,
        90,
        "昨天 昨晚 昨日 上次 上回 那晚 那次 那一年 那一刻 那一晚 那一回 那一趟 那天 那回 那阵 那场 当时 那时 当年 那趟 那年 第一次 第一回 头回 头一次 头一回 首次 小时候 以前 刚才 刚刚 前天 前几天 前两天 前年 去年 上周 上星期 上个月 记得那 终于 刚到 发生了",
    ),
    (
        PREF,
        90,
        "喜欢 偏好 最爱 就爱 我最想 更中意 更想选 爱吃 爱看 爱喝 我爱 偏爱 宁愿 宁可 情愿 更爱 更愿意 更乐意 讨厌 不爱 受不了 不想吃 吃不惯 不太能接受 中意 更想要 不感兴趣 合我胃口 不合胃口 不碰 我只吃 我只喝 我只用 不喝 不吃 更倾向",
    ),
    (
        HABIT,
        90,
        "习惯 惯例 向来 平常 往常 我一般 常常会 是常事 总要 总把 总喜欢 总拿 顺手 下意识 老会 每天 每逢 每晚 每回 每周 每次 每月 总会 总是 一向 平时 一般会 一般都 通常 经常 老是 从来 都会 天天 常常 照例 雷打不动 每隔 隔三差五 逢年过节 次次 固定会 都先",
    ),
    (
        SKILL,
        90,
        "步骤 诀窍 技巧 窍门 方法是 做法是 操作流程 我学会 学会了 这样才能 就能 这样就 关键是 用法是 要诀 才能避免 顺序是",
    ),
    (
        GOAL,
        90,
        "目标 理想 梦想 愿望 争取 我希望 想实现 有朝一日 总有一天 一直想 盼着 想在 想把 想学 想考 想练 想成为 练到 我的打算 希望明年 想做成 想练成 想攒 想有一天 还想去 想试试 以后想 希望能 打算将来 早晚要 力争",
    ),
    (
        FEEL,
        90,
        "开心 高兴 难过 难受 心慌 心酸 心里不 心虚 心疼 心烦 心累 失望 害怕 担心 感动 伤心 激动 兴奋 烦躁 紧张 郁闷 焦虑 不安 安心 踏实 放心 松了口气 松口气 想哭 哭了 委屈 舒坦 生气 恼火 难熬 后悔 庆幸 期待 愧疚 内疚 忐忑 一肚子气 提心吊胆 憋屈 害羞 尴尬 怕得 吓得 有点怕 真怕 好烦 气死 气得 发酸 惊喜 自豪 心情 崩溃 有点累 觉得累 吓坏 发抖 发酸 放松 委屈 心里一沉 鼻子酸 心里一紧 发愁 挺烦 好气 伤感 烦得 心跳 发慌 失落 安稳",
    ),
    (
        PROMISE,
        95,
        "答应 承诺 应下 保证会 我保证 保证给 约定好 约好了 约好 说好 许诺 拉钩 拉勾 说到做到 我一定 保证过 说过会 说了会 一定会 说定了 交给我 包在我身上 讲好 说定 说了要",
    ),
    (
        DECISION,
        95,
        "决定 敲定 拍板 定下 最终 最后选 最后定 还是选 就选 就定 就用 选了 改成 改用 改为 换成 不再考虑 选定 放弃了 改主意 拿定主意 就这么办 作罢 最后定下 我定了 定在 定了 选好 决意 说定了 最后还是 做了选择",
    ),
    (
        LIMIT,
        95,
        "未经允许 不允许 不准 不许 禁止 只允许 我的底线 请勿 不能给 没有我的同意 没经我同意 不外传 不公开 先问我 只限 别再 别问 别动 别碰 别让 别把 别给 别提 别发 别拿 别替 别跟 别传 别说 别转 别拍 不要把 不要动 不要替 不要再 不要给 不要发 不要让 不要碰 不接受 不希望 不想让 不想再谈 除非我同意 征得我同意 先别 只许 只肯 不准许 只给本人 只给当事人 没问过我 别往 请别 不能接受 不让进 事先跟我 先跟我 不得 只准 不许 未经我 没有我点头",
    ),
];
fn has(text: &str, words: &str) -> bool {
    words.split_ascii_whitespace().any(|w| text.contains(w))
}
fn infer_v1(text: &str) -> BTreeMap<&'static str, (u8, &str)> {
    let mut tags = BTreeMap::new();
    let mut add = |label, score, reason| {
        let entry = tags.entry(label).or_insert((score, reason));
        if entry.0 < score {
            *entry = (score, reason);
        }
    };
    let mut previous_step = false;
    let mut uncertain = false;
    let mut promise_context = false;
    for clause in text.split_inclusive(['，', ',', '。', '；', ';', '！', '!', '？', '?', '、'])
    {
        let clause = clause.trim();
        let question = clause.ends_with(['?', '？']);
        let end_sentence = clause.ends_with(['。', '；', ';', '!', '！', '?', '？']);
        let clause = clause
            .trim_end_matches(['，', ',', '。', '；', ';', '！', '!', '？', '?', '、'])
            .trim();
        if clause.is_empty() {
            continue;
        }
        if question
            || clause.ends_with('吗')
            || has(
                clause,
                "不确定 说不准 说不清 记不清 搞不清 猜的 也许 好像是 可能是 可能会 没想好 待确认 不知道是不是 没核实 听说 据说",
            )
        {
            uncertain = true;
            previous_step = false;
            promise_context = false;
            continue;
        }
        let habit = has(
            clause,
            "习惯 每逢 每回 每次 总会 总是 通常 每天 一向 每周 平时 一般 平常 往常 向来 天天 每晚",
        );
        let canceled = has(
            clause,
            "取消 作废 不用 不必 不需要 不打算 结束了 已完成 已经完成 不要再 别再 不去了 没打算 已处理 不再需要 还没让 不用我 不归我 不负责 不由我",
        );
        let duty = has(
            clause,
            "轮到 负责 分工 要先 由我来 该我 得先 归我管 让我带 我来管",
        ) && !has(
            clause,
            "负责人 不负责任 职业是 工作是 以前 曾经 担任 负责过",
        );
        if duty && !canceled && !habit {
            add(WORK, 80, clause);
        }
        let means = has(clause,"我会用 我会把 我会拿 我会先 我会换 我用了 我用 先用 拿来 用来 用的是 借助 就用")
            || clause.split_once('用').is_some_and(|(topic, tool)| {
                topic.chars().count() >= 2
                    && tool.chars().count() >= 4
                    && has(tool,"压 擦 蘸 顶 刮 吹 夹 刷 拧 搅 抹 托 扫 推 包 垫 翻 剪 测 量 切 描 敲 裁 贴 拼 盖 磨 套")
            });
        if means
            && !habit
            && !canceled
            && !duty
            && !has(
                clause,
                "喜欢 最爱 就爱 我选 承诺 答应 习惯 计划 明天 最终 决定 工作是 不会用 不要用 不能用 费用 我用了很久",
            )
        {
            add(SKILL, 70, clause);
        }
        for &(label, score, words) in CUES {
            if !has(clause, words) {
                continue;
            }
            let blocked = match label {
                WORK => {
                    (means && !duty && clause.contains("临时") && !clause.contains("安排"))
                        || canceled
                        || habit && score < 90
                        || has(clause, "计划生育 工作是 我的打算 长期计划")
                        || has(clause, "并非计划 没有计划")
                }
                HABIT => !habit && has(clause, "一定会 每一笔都会 保证会 约定好"),
                PROMISE => has(
                    clause,
                    "没答应 没有答应 不答应 没承诺 没有承诺 没约好 没有约好 没说好 没有说好 没保证 不保证 不能保证 不敢保证 不会答应 没应下 不曾答应 不再保证 没有保证",
                ),
                DECISION => has(
                    clause,
                    "没决定 没有决定 尚未决定 未决定 没定 未定 还没选 没有选 没有敲定 没有定 还没确定 不确定 约定了 约好了",
                ),
                PREF => has(clause, "不讨厌 不反感 不是不喜欢 说不上喜欢"),
                LIMIT => has(clause, "不禁止 不是不允许 别忘 别落下"),
                GOAL => has(clause, "不希望 不想 没想"),
                FEEL => has(clause, "不开心吗 不用担心 别担心 不要担心 别紧张"),
                _ => false,
            };
            if !blocked {
                add(label, score, clause);
            }
        }
        // Sequence markers in a habitual description alone do not imply a skill.
        if !habit
            && !canceled
            && (clause.contains('先') && has(clause, "再 然后 接着 最后")
                || previous_step
                    && ["再", "然后", "接着", "最后"]
                        .iter()
                        .any(|s| clause.starts_with(s)))
        {
            add(SKILL, 85, clause);
        }
        previous_step = !end_sentence && !habit && !canceled && clause.contains('先');
        if !has(clause, "没有保证 没保证 不保证 不敢保证 不能保证")
            && (clause.contains("保证") && clause.contains('会')
                || promise_context && has(clause, "我会 一定 会把 负责 会给 会在 交还"))
        {
            add(PROMISE, 82, clause);
        }
        promise_context = !end_sentence
            && has(clause, "说了 说过 说好 保证 讲过")
            && !has(clause, "没说 没有说 不能保证 没保证");
        if clause.contains("我想")
            && !has(clause, "我想问 我想想 我想起 我想知道 我想说 我想了 我想通")
            && clause.chars().count() >= 7
            && !has(clause, "今天 今晚 明天 等会 马上 现在")
        {
            add(GOAL, 74, clause);
        }
        if let Some((_, value)) = clause.split_once('有')
            && value.starts_with(|ch: char| {
                ch.is_ascii_digit() || "一二三四五六七八九十百千万两".contains(ch)
            })
            && has(
                value,
                "本 个 台 位 部 件 张 枚 套 米 公斤 岁 层 辆 份 盒 块 把 门 条 瓶 斤",
            )
            && !has(clause, "有一次 有一天 有一回 有一点 想有")
        {
            add(FACT, 70, clause);
        }
        if clause.contains('是')
            && clause.ends_with('的')
            && !has(clause, "但是 还是 只是 不是 真是 总是 是我的朋友 其实是")
            && !habit
            && !duty
        {
            add(FACT, 65, clause);
        }
        if !canceled
            && !habit
            && has(clause, "周一 周二 周三 周四 周五 周六 周日 周末 今晚")
            && !has(clause, "上周 上个周 那周 每周 去了 刚才 已经")
        {
            add(WORK, 65, clause);
        }
        if has(clause, "是我的 是我家 是我爸 是我妈")
            && has(clause, "老师 亲人 同门 好友 邻居 表亲 合伙人")
        {
            add(REL, 90, clause);
        }
        if !has(clause, "答应 帮我记 帮我提醒")
            && has(clause, "帮我一起 帮了我 我帮他 我帮她 陪着我 跟我说")
        {
            add(REL, 75, clause);
        }
    }
    if tags.is_empty() {
        if uncertain
            || text.trim().ends_with(['?', '？'])
            || has(
                text,
                "没想好 说不准 说不清 不确定 不知道 记不清 好像是 可能是 也许 暂时不清楚 待确认",
            )
            || text.trim().chars().count() <= 2
            || !has(
                text,
                "是 有 在 为 属于 放 存 写着 安装 已 成功 完成 没亮 位于 只剩 剩下 每箱 每袋 来自 由 要价 关闭 开放 占地 每份 叫 分钟 公里 公斤 厘米 毫米 米长 元钱 平方 固定 共有 一共 一套 隔壁 通往 一层 二层 颜色 位数 入口 处于 一直 编码",
            )
        {
            tags.insert(UNCERTAIN, (0, ""));
        } else {
            tags.insert(FACT, (45, text.trim()));
        }
    }
    tags
}

impl Book {
    /// Only expose evidence from a current, visible version. The category list
    /// remains the write-time snapshot even if an explanation is unavailable.
    pub fn tags(&self, key: &str) -> Result<Vec<Tag<'_>>> {
        let id = self.resolve_current(key)?;
        let fact = self.need_active(id)?;
        Ok(fact
            .classes
            .iter()
            .map(|name| {
                let (origin, strength, evidence) = if fact.discovered.as_ref() == Some(name) {
                    (Origin::Discovered, 80, Some(fact.text.as_str()))
                } else if let Some(&(weight, start, end)) = fact.marks.get(name) {
                    (
                        if weight < 50 {
                            Origin::Uncertain
                        } else {
                            Origin::Automatic
                        },
                        weight,
                        if start == end {
                            None
                        } else {
                            fact.text.get(start..end)
                        },
                    )
                } else {
                    (
                        fact.origin,
                        if fact.origin == Origin::Manual {
                            100
                        } else {
                            0
                        },
                        None,
                    )
                };
                Tag {
                    category: name,
                    origin,
                    strength,
                    evidence,
                }
            })
            .collect())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn evidence_points_to_the_statement_even_if_the_question_repeats_it() {
        let question = "型号是橙色？";
        let statement = "型号是橙色";
        let text = format!("{question} {statement}。");
        let tags = Mode::Write.prepare(Some(&text), true).unwrap();
        let start = question.len() + 1;
        assert_eq!(tags.marks[FACT], (90, start, start + statement.len()));
        let replayed = Mode::Stored(&tags.metadata)
            .prepare(Some(&text), true)
            .unwrap();
        assert_eq!(replayed.marks, tags.marks);
    }

    #[test]
    fn invalid_evidence_cannot_split_a_character_or_mix_in_an_unknown_label() {
        for invalid in [
            "auto1|事实记忆:90:0:2",
            "auto1|事实记忆:90:3:3",
            "auto1|事实记忆:90:0:6",
            "auto1|事实记忆:90:0:3|待归类记忆:0:0:0",
            "auto1|待归类记忆:0:0:3",
            "auto1|事实记忆:90:0:3|事实记忆:80:0:3",
        ] {
            assert!(decode_marks("甲", invalid).is_err(), "{invalid}");
        }
    }
}
