mod desk;
mod quotes;
mod shell;
mod view;
use chrono::{Local, NaiveDate};
use memory_net::{
    Book, Graph, Phase, Result, SearchCache, Time, create, load, timestamp, write_if_revision,
    write_one, write_sourced,
};
use quotes::Display;
use std::{env, path::Path, process::ExitCode};
const HELP: &str = r#"独立分层记忆图 · 本地单用户实验
memory-net demo                                  输出离线示例 HTML
memory-net 文件 [--at 带时区时间] [--if-revision 快照版本] 操作 参数...
    --if-revision 仅用于已有库的写入，放在 --source 之前
    在写入命令前加 --source 会话ID 发言ID user|assistant 发言时间 [--span 起点 终点] [--via 版本ID,版本ID]
    原始消息从标准输入按 UTF-8 读取，片段按字节取左闭右开区间。检索只用提炼正文。
    source 目标                                   查看当前版本对应的原话 JSON
    evidence 目标                                 分开查看直接来源与其他依据，历史依据仅说明当时的推断
    quote 版本ID user|assistant                    核对版本和角色，直接输出带发言时间的逐字引文
    引用时核对发言人及原始时间，片段要说明范围。找最早一句按发言时间比较，未绑定的只能概述。
    create | status | destroy                    新建、统计、经终端确认后销毁本库
    list | bin                                    列出有效记录或回收站
    snapshot                                      以单行 JSON 查看有效、回收站和已失效的记录
    activation-view                               以单行 JSON 查看当前摘要、联想权限和边权
    draft-index                                   供本机后台建立草稿索引，不构图
    wake-view                                     仅实验库，本地只读的时间冷却候选
    branch-meta                                   只读查看当前可主动提及记录的场次和用户原话日期
    turn-view --history                           明确检索原话，包含淡忘内容，继续排除禁提和失效来源
    event-view                                    显式检索的同事件有效版本编号，不含原文或禁提项
    turn-view                                     按发言时间查看当前可主动提及的用户原话 JSON
    get 目标                                      查看当前版本、标签依据及所属概括
    append 消息ID 目标 "补充的记忆"                 为同一概括新增独立记录
    trash 消息ID 目标 | restore 消息ID 目标         移入回收站、按原编号恢复
    目标可填当前消息ID或带井号的库内编号，如 '#1'。历史可用旧ID。
    add 消息ID [类别 概括 细节] "记忆"              自动归组或给出路径
    classify 消息ID 原消息ID 类别或自动            重新归类，多个类别用 + 连接
    mention 消息ID 节点ID                          重新提起已有节点
    提及和关联可用 '#1' 或 id:当前消息ID 指向具体记忆，裸节点ID指向图节点。
    revise 消息ID 原消息ID "更正后的记忆"           更正同一事实
    vote 消息ID 原消息ID +或-                      反馈一次独立的使用结果
    link 消息ID 节点A 节点B direct|hint|deny "依据" 确认、间接印证或否认
    forget 消息ID 原消息ID                         仅旧版单链撤下，v4 请用 plan 与 redact
    ambient "线索"                                主动联想，排除禁提、过期及淡忘内容，不带原话
    policy 目标                                  查看重要度、半衰期和当前可用范围
    mute 操作ID 目标 [截止时间] | unmute 操作ID 目标
    pin 操作ID 目标 | unpin 操作ID 目标 | confirm 操作ID 目标
    expire 操作ID 目标 到期时间 | renew 操作ID 目标
    derive 操作ID 结论 'a+b|c'                    两条同时成立或另一条独立成立
    locate 目标 "片段"                            唯一匹配原话或无来源手记，生成撤回范围
    plan 范围...                                 只读预览。版本、a@0..6,12..18、!结论、+保留
    redact 操作ID 预览令牌 --confirm 范围...      同一事件逻辑撤回，旧库先备份
    search "问题" [YYYY-MM-DD]                    可用整句、中文时间段或单独的 #编号，最多扩散一跳
    route "问题"                                  查看类别、共享概括与记忆路径
    deep "线索" [YYYY-MM-DD]                      只深查，不扩散
    between 起始时间 截止时间 [线索]                精确时间范围，含起点不含终点
    day YYYY-MM-DD                                按记忆写入时的当地日期检索
    history 原消息ID                              查看原始及更正版本
    categories                                    列出实际出现的记忆类别
    show [节点ID]                                 看全图或某节点的所有记忆
    export [线索]                                 输出当前图的离线 HTML
    talk                                          进入交互记录与搜索"#;
fn day(s: &str) -> Result<NaiveDate> {
    NaiveDate::parse_from_str(s, "%Y-%m-%d").map_err(|_| "日期格式应为 YYYY-MM-DD".into())
}
fn route(g: &Graph, q: &str, cache: &mut SearchCache) -> Result<()> {
    if q.trim().is_empty() {
        return Err("请提供检索问题".into());
    }
    let recall = g.retrieve_cached(q, None, None, false, cache)?;
    if recall.degraded {
        eprintln!("degraded · 系统语义模型未提供完整向量，本次仅能使用可用线索");
    }
    if let Some(plan) = recall.route {
        for c in plan.classes {
            println!(
                "第三层 · {} {} → {} 个概括",
                if c.priority { "优先" } else { "补充" },
                g.nodes[c.id].label,
                c.summaries.len()
            );
        }
        println!(
            "第二层 · 共同命中的概括 {}",
            if plan.intersection.is_empty() {
                "无".into()
            } else {
                plan.intersection.join("、")
            }
        );
        if let Some(mid) = plan.followed {
            println!(
                "沿概括回查 · {mid}，分支内检查 {} 条记录，保留 {}，{}",
                plan.examined,
                if plan.local.is_empty() {
                    "无".to_owned()
                } else {
                    plan.local.join("、")
                },
                if plan.local_only {
                    "仅回查此事件，仍需核对原话"
                } else {
                    "已结合全库匹配核对"
                }
            );
        }
        if !plan.local_only {
            println!(
                "第一层 · 范围内 {} 条记录，匹配 {} 条，其中 {} 条从概括之外补回",
                plan.visible, plan.shortlisted, plan.rescued
            );
        }
    } else {
        println!("按编号、时间或类别直接查找，未进行多类匹配");
    }
    for h in recall.hits.iter().filter(|h| h.phase == Phase::Original) {
        println!("{} · {}", h.path.join(" → "), h.reason);
    }
    Ok(())
}
fn lookup(
    b: &Book,
    g: &Graph,
    q: &str,
    d: Option<NaiveDate>,
    window: Option<(Time, Time)>,
    expand: bool,
    cache: &mut SearchCache,
) -> Result<()> {
    let recall = g.retrieve_cached(q, d, window, expand, cache)?;
    let (version, version_degraded) = if recall.history {
        b.history_candidate(q)
    } else {
        (None, false)
    };
    if recall.degraded || version_degraded {
        eprintln!("degraded · 系统语义模型未提供完整向量，本次仅能使用可用线索")
    }
    let hits = recall.hits;
    let empty = hits.is_empty();
    let numbers: std::collections::BTreeMap<_, _> = b
        .entries(false)
        .into_iter()
        .map(|r| (r.version, r.number))
        .collect();
    let mut history_shown = false;
    let show_chain = |id: &str| -> Result<bool> {
        let history = b.history_with_sources(id)?;
        if history.len() <= 1 {
            return Ok(false);
        }
        println!(
            "[历史] #{} 候选更正链，需核对 · 按记录时间排列，只有最后一版当前有效",
            numbers[id]
        );
        for (v, src) in history {
            println!("  {}  {}  {}", v.at.to_rfc3339(), v.id, v.text);
            quotes::display(src, Display::History(&v.id));
        }
        Ok(true)
    };
    for h in hits {
        if h.phase == Phase::Context {
            continue;
        }
        let stage = match h.phase {
            Phase::Original => "记忆",
            Phase::Context => "归属",
            Phase::Related => "关联",
        };
        println!("[{stage}] {}  {:.3}  {}", h.id, h.score, h.reason);
        let mut seen = std::collections::BTreeSet::new();
        let budget = if q.is_empty() || h.reason.starts_with("按时间回查") {
            usize::MAX
        } else {
            // A compact preview must not cut off a witness already reserved
            // for another part of the question in this very same leaf.
            let reserved = recall.route.as_ref().map_or(0, |r| {
                h.sources
                    .iter()
                    .filter(|s| r.local.contains(&s.id.as_str()))
                    .count()
            });
            g.nodes[h.id].preview().len().max(reserved)
        };
        for s in h
            .sources
            .iter()
            .filter(|s| q.is_empty() || seen.insert(s.text.trim()))
            .take(budget)
        {
            println!(
                "  #{}  {}  {}  {}",
                numbers[s.id.as_str()],
                s.at.to_rfc3339(),
                s.id,
                s.text
            );
            quotes::display(b.source(&s.id)?, Display::Current(&s.id));
        }
    }
    if let Some(id) = version {
        history_shown = show_chain(id)?;
    }
    if empty && !history_shown {
        println!("没有找到匹配的记忆");
    }
    Ok(())
}
fn categories(g: &Graph) {
    for n in g.nodes.values().filter(|n| n.layer == 3) {
        let count = g.edges.iter().filter(|e| e.source && e.to == n.id).count();
        println!(
            "{}　{} 条概括，{} 条记录　{}",
            n.label,
            count,
            n.sources.len(),
            n.id
        );
    }
}
fn show(g: &Graph, only: Option<&str>) -> Result<()> {
    if only.is_some_and(|id| !g.nodes.contains_key(id)) {
        return Err("找不到该节点".into());
    }
    for n in g
        .nodes
        .values()
        .filter(|n| only.is_none_or(|id| n.id == id))
    {
        println!(
            "{} L{} {}  提及 {}  不同正文 {}  半径 {:.2}  重要 {:.3}  活跃 {:.3}  详细 {:.3}",
            n.id,
            n.layer,
            n.label,
            n.mentions,
            n.distinct,
            n.radius,
            n.importance,
            n.activity,
            n.detail
        );
        if n.layer == 2 {
            println!("  概括　{}", n.summary);
        }
        if only.is_some() {
            for s in &n.sources {
                println!("  {}  {}  {}", s.at.to_rfc3339(), s.id, s.text);
            }
        }
    }
    for e in g
        .edges
        .iter()
        .filter(|e| only.is_none_or(|id| e.from == id || e.to == id))
    {
        println!(
            "{} {} {}  {:.3}  {}",
            e.from,
            if e.source { "→" } else { "↔" },
            e.to,
            e.weight,
            e.reason
        );
    }
    Ok(())
}
fn run(args: &[&str]) -> Result<()> {
    if matches!(args, [] | ["--help"] | ["-h"]) {
        println!("{HELP}");
        return Ok(());
    }
    if let ["demo"] = args {
        print!("{}", view::demo()?);
        return Ok(());
    }
    let Some((file, rest)) = args.split_first() else {
        return Err(HELP.into());
    };
    let path = Path::new(file);
    let (at, rest) = match rest {
        ["--at", raw, cmd @ ..] => (Some(timestamp(raw)?), cmd),
        _ => (None, rest),
    };
    let (revision, rest) = match rest {
        ["--if-revision", revision, cmd @ ..]
            if !revision.is_empty() && !revision.starts_with("--") =>
        {
            (Some(*revision), cmd)
        }
        ["--if-revision", ..] => return Err("--if-revision 需要快照版本".into()),
        _ => (None, rest),
    };
    let (source, rest) = quotes::input(rest)?;
    match rest {
        [op, id, fields @ ..]
            if memory_net::requires_v4(op)
                || matches!(
                    *op,
                    "add"
                        | "append"
                        | "trash"
                        | "restore"
                        | "mention"
                        | "classify"
                        | "link"
                        | "revise"
                        | "forget"
                        | "vote"
                ) =>
        {
            let mut input = vec![*op];
            input.extend_from_slice(fields);
            let added = match (revision, source) {
                (Some(revision), source) => {
                    write_if_revision(path, at, id, &input, source, revision)?
                }
                (None, Some(source)) => write_sourced(path, at, id, &input, source)?,
                (None, None) => write_one(path, at, id, &input)?,
            };
            println!(
                "{}",
                if added {
                    "已记录"
                } else {
                    "相同消息已存在，未重复写入"
                }
            );
            return Ok(());
        }
        _ if revision.is_some() => return Err("--if-revision 仅用于写入操作".into()),
        ["talk"] => return shell::talk(path),
        ["create"] => {
            create(path)?;
            println!("已新建 {}", path.display());
            return Ok(());
        }
        ["destroy"] => {
            shell::destroy_dialog(path)?;
            return Ok(());
        }
        _ => (),
    }
    read(
        path,
        at.unwrap_or_else(|| Local::now().fixed_offset()),
        rest,
    )
}
fn read(path: &Path, at: Time, rest: &[&str]) -> Result<()> {
    read_cached(path, &load(path)?, at, rest, &mut SearchCache::default())
}
fn read_cached(
    path: &Path,
    b: &Book,
    at: Time,
    rest: &[&str],
    cache: &mut SearchCache,
) -> Result<()> {
    if b.latest().is_some_and(|last| last > at) {
        return Err("查看时刻早于最新记录".into());
    }
    match rest {
        ["snapshot"] => return desk::snapshot(b, at),
        ["activation-view"] => return desk::activation_view(b, at),
        ["draft-index"] => return desk::draft_index(b, at),
        ["wake-view"] => return desk::wake_view(b, at),
        ["branch-meta"] => return desk::branch_meta(b, at),
        ["event-view"] => return desk::event_view(b, at),
        ["turn-view"] => return desk::turn_view(b, at, false),
        ["turn-view", "--history"] => return desk::turn_view(b, at, true),
        ["plan", specs @ ..] => {
            let plan = b.preview(specs)?;
            println!("token {}", plan.token);
            println!(
                "撤回整条修订链（含受影响的依据与回收站） {}",
                plan.withdraw.join("、")
            );
            for (id, a, z) in plan.retain {
                println!("保留片段 {id}@{a}..{z}");
            }
            return Ok(());
        }
        ["locate", key, phrase] => {
            println!("{}", b.locate(key, phrase)?);
            return Ok(());
        }
        ["policy", key] => {
            let d = b.decision(at, key)?;
            println!(
                "重要度 {:.3}  确认天数 {}  半衰期 {:.3} 天  保持值 {:.6}",
                d.importance, d.days, d.half_life, d.retention
            );
            println!(
                "置顶 {}  禁提 {}  已过期 {}  明确回查 {}  主动候选 {}",
                d.pinned, d.muted, d.expired, d.explicit, d.ambient
            );
            return Ok(());
        }
        ["ambient", cue] => {
            let (items, degraded) = b.suggest(at, cue, cache)?;
            if degraded {
                eprintln!("degraded · 系统语义模型未提供完整向量，本次仅能使用可用线索")
            }
            if items.is_empty() {
                println!("没有可主动提起的记忆")
            }
            for item in items {
                println!("{}  {:.3}  {}", item.version, item.score, item.text);
            }
            return Ok(());
        }
        ["history", id] => {
            if let Ok(d) = b.decision(at, id)
                && !d.explicit
            {
                println!("仅供历史回查，当前已过期或依据不足");
            }
            for (s, src) in b.history_with_sources(id)? {
                println!("{}  {}  {}", s.at.to_rfc3339(), s.id, s.text);
                quotes::display(src, Display::Reveal);
            }
            return Ok(());
        }
        _ => (),
    }
    let view = b.for_query(at)?;
    let b = view.as_ref();
    match rest {
        ["status"] => {
            shell::status(path, b);
            return Ok(());
        }
        [cmd @ ("list" | "bin")] => {
            shell::list(b, *cmd == "bin");
            return Ok(());
        }
        ["quote", version, speaker] => {
            let src = b.source(version)?.ok_or("未绑定来源，不能逐字引用")?;
            if version.starts_with('#') || *speaker != src.role {
                return Err("引用时须指定确切版本 ID 和匹配的发言人".into());
            }
            return quotes::verbatim(src);
        }
        [op @ ("source" | "evidence"), key] => {
            let version = b.get(key)?.version;
            let src = b
                .source(version)?
                .ok_or("未绑定来源，不能把记忆正文当作原话")?;
            let primary = quotes::json(version, src);
            if *op == "source" {
                println!("{primary}");
            } else {
                let support = b
                    .supporting_sources(version)?
                    .into_iter()
                    .map(quotes::support)
                    .collect::<Vec<_>>()
                    .join(",");
                println!(r#"{{"primary":{primary},"support":[{support}]}}"#);
            }
            return Ok(());
        }
        ["between", from, to, tail @ ..] if tail.len() <= 1 => {
            let range = (timestamp(from)?, timestamp(to)?);
            let window = b.between(at, range.0, range.1)?;
            return lookup(
                b,
                &window,
                tail.first().copied().unwrap_or(""),
                None,
                Some(range),
                true,
                cache,
            );
        }
        _ => (),
    }
    let g = b.graph(at)?;
    match rest {
        ["get", key] => {
            let r = b.get(key)?;
            shell::display(&r);
            quotes::display(b.source(r.version)?, Display::Reveal);
            shell::explain(b, key)?;
            let node = &g.nodes[r.summary];
            println!("概括　{}", node.summary);
            let others: Vec<_> = b
                .entries(false)
                .into_iter()
                .filter(|other| other.summary == r.summary && other.number != r.number)
                .map(|other| format!("#{}", other.number))
                .collect();
            if !others.is_empty() {
                println!(
                    "同一件事的其他记录　{}　用 /看 编号 查看",
                    others.join("、")
                );
            }
            println!("详细节点　{}    概括节点　{}", r.detail, r.summary);
        }
        ["categories"] => categories(&g),
        ["route", q] => route(&g, q, cache)?,
        ["show"] => show(&g, None)?,
        ["show", id] => show(&g, Some(id))?,
        ["day", d] => lookup(b, &g, "", Some(day(d)?), None, false, cache)?,
        [mode @ ("search" | "deep"), q] => lookup(b, &g, q, None, None, *mode == "search", cache)?,
        [mode @ ("search" | "deep"), q, d] => {
            lookup(b, &g, q, Some(day(d)?), None, *mode == "search", cache)?
        }
        ["export"] => print!("{}", view::export(&g, "")?),
        ["export", query] => print!("{}", view::export(&g, query)?),
        _ => return Err(HELP.into()),
    }
    Ok(())
}
fn main() -> ExitCode {
    let args: Vec<_> = env::args().skip(1).collect();
    match run(&args.iter().map(String::as_str).collect::<Vec<_>>()) {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => {
            eprintln!("操作失败，{e}");
            ExitCode::FAILURE
        }
    }
}
