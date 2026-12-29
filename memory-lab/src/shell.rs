//! Interactive operations use the same file validation and replay as the CLI.
use super::{read, read_cached, view};
use chrono::Local;
use memory_net::{
    Book, Origin, ReadCache, Record, Result, SearchCache, Time, create, destroy, load,
    write_existing, write_one,
};
use std::{
    fs,
    io::{self, IsTerminal, Write},
    path::{Path, PathBuf},
};

const GUIDE: &str = "直接输入一句话就会记录。用 /列表 找编号，下面的数字换成你的编号。
  编号可写 1 或 #1。指定当前消息 ID 时用 id:消息ID，例如 id:123。
  /新建 库名   /库   /切换 库名   /状态   /销毁
  /列表   /看 1（含标签依据）   /补充 1 新细节   /更正 1 正确内容   /历史 1   /来源 1
  /删除 1   /回收站   /恢复 1   /记 原话
  /撤回 1 [要忘掉的原文片段]   预览影响后再确认，省略片段会撤回整条修订链
  /查 问题   /深查 问题   /路径 问题   /日期 YYYY-MM-DD
  /联想 线索   /策略 1   /禁提 1   /解除禁提 1   /置顶 1   /取消置顶 1
  /确认记忆 1   /到期 1 带时区时间   /续期 1
  /类别   /归类 1 情景记忆+偏好记忆   /归类 1 自动
  /提及 1   /关联 1 2 理由   /断开 1 2 理由
  /图 [节点ID]   /导出 [关键词]   /帮助   /退出";

pub fn display(r: &Record<'_>) {
    println!(
        "#{}  {}  {}  {}  {}",
        r.number,
        r.at.to_rfc3339(),
        r.categories.join("+"),
        r.version,
        r.text
    );
}
pub fn explain(b: &Book, key: &str) -> Result<()> {
    for tag in b.tags(key)? {
        let kind = match tag.origin {
            Origin::Manual => "手动指定",
            Origin::Legacy => "旧版规则",
            Origin::Automatic => "自动",
            Origin::Uncertain => "待核对",
            Origin::Discovered => "多条记录归纳",
        };
        let score = if tag.strength == 0 {
            String::new()
        } else {
            format!(" · 强度 {}/100", tag.strength)
        };
        let why = tag
            .evidence
            .map(|text| format!(" · 「{text}」"))
            .unwrap_or_default();
        println!("  {} · {kind}{score}{why}", tag.category);
    }
    Ok(())
}
pub fn list(b: &Book, deleted: bool) {
    let entries = b.entries(deleted);
    if entries.is_empty() {
        println!(
            "{}",
            if deleted {
                "回收站为空"
            } else {
                "还没有有效记忆"
            }
        );
    }
    for r in entries {
        display(&r)
    }
}
pub fn status(path: &Path, b: &Book) {
    println!(
        "{}　有效 {} 条　回收站 {} 条　共 {} 次写入",
        path.display(),
        b.entries(false).len(),
        b.entries(true).len(),
        b.count()
    );
}
fn prompt(message: &str) -> Result<Option<String>> {
    print!("{message}");
    io::stdout().flush().map_err(|e| e.to_string())?;
    let mut line = String::new();
    let n = io::stdin()
        .read_line(&mut line)
        .map_err(|e| e.to_string())?;
    Ok((n > 0).then(|| line.trim().to_owned()))
}
pub fn destroy_dialog(path: &Path) -> Result<bool> {
    if !io::stdin().is_terminal() || !io::stdout().is_terminal() {
        return Err("销毁需要在交互终端逐次确认，未执行".into());
    }
    let name = path
        .file_name()
        .and_then(|n| n.to_str())
        .filter(|s| !s.chars().any(char::is_control))
        .ok_or("库文件名无效")?;
    let removed = destroy(path, |b| {
        status(path, b);
        println!(
            "将删除这个库文件及其中的全部历史，无法从回收站恢复。不会删除已导出的图和其他副本。"
        );
        let expected = format!("确认销毁 {name}");
        Ok(
            prompt(&format!("请输入「{expected}」，其他输入取消 > "))?.as_deref()
                == Some(expected.as_str()),
        )
    })?;
    println!(
        "{}",
        if removed {
            "已销毁当前库"
        } else {
            "已取消，库文件保留"
        }
    );
    Ok(removed)
}
fn sibling(path: &Path, name: &str) -> Result<PathBuf> {
    if name.is_empty()
        || name.chars().count() > 40
        || !name
            .chars()
            .all(|c| c.is_alphanumeric() || matches!(c, '-' | '_'))
    {
        return Err("库名限 1 至 40 个汉字、字母、数字、短横线或下划线，无需加 .mem".into());
    }
    Ok(path.with_file_name(format!("{name}.mem")))
}
fn libraries(path: &Path) -> Result<()> {
    let dir = path
        .parent()
        .filter(|p| !p.as_os_str().is_empty())
        .unwrap_or(Path::new("."));
    let mut names = Vec::new();
    for entry in fs::read_dir(dir).map_err(|e| e.to_string())? {
        let entry = entry.map_err(|e| e.to_string())?;
        if !entry.file_type().map_err(|e| e.to_string())?.is_file() {
            continue;
        }
        let file = entry.path();
        if file.extension().is_some_and(|e| e == "mem")
            && let Some(name) = file.file_stem().and_then(|n| n.to_str())
            && sibling(path, name).is_ok()
        {
            names.push(name.to_owned());
        }
    }
    names.sort();
    println!("当前路径 {}　可选库文件 {} 个", path.display(), names.len());
    for name in names {
        println!("  {name}")
    }
    Ok(())
}
fn export(path: &Path, at: Time, q: &str) -> Result<()> {
    let graph = load(path)?.graph(at)?;
    let output = view::export(&graph, q)?;
    let dest = path.with_file_name(format!("记忆图-{}.html", at.format("%Y%m%d-%H%M%S-%f")));
    let mut opts = fs::OpenOptions::new();
    opts.create_new(true).write(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        opts.mode(0o600);
    }
    let mut out = opts.open(&dest).map_err(|e| e.to_string())?;
    out.write_all(output.as_bytes())
        .map_err(|e| e.to_string())?;
    println!(
        "已导出包含当前有效记忆正文的图（不附聊天来源），保存在 {}",
        dest.display()
    );
    Ok(())
}
fn key(s: &str) -> Result<String> {
    if let Some(id) = s.strip_prefix("id:") {
        if id.is_empty() || id.starts_with('#') {
            return Err("id: 后请填写消息 ID，库内编号用 #数字".into());
        }
        Ok(id.into())
    } else if !s.is_empty() && s.bytes().all(|c| c.is_ascii_digit()) {
        Ok(format!("#{s}"))
    } else {
        Ok(s.into())
    }
}
fn display_key(target: &str) -> String {
    if target.bytes().all(|c| c.is_ascii_digit()) {
        format!("id:{target}")
    } else {
        target.to_owned()
    }
}
fn node_key(s: &str) -> Result<String> {
    if s.starts_with("id:") {
        Ok(s.to_owned())
    } else {
        key(s)
    }
}
fn pair(args: &str) -> Result<(&str, &str)> {
    let (target, rest) = args
        .split_once(char::is_whitespace)
        .ok_or("参数不足，输入 /帮助 查看示例")?;
    Ok((target, rest.trim_start()))
}

struct Session {
    snapshot: ReadCache,
    cache: SearchCache,
    path: PathBuf,
    opened: bool,
}
impl Session {
    fn save(&mut self, at: Time, op: &[&str]) -> Result<()> {
        let id = format!("m{}", at.timestamp_nanos_opt().ok_or("时间超出范围")?);
        let fresh = if !self.opened && op[0] == "add" {
            write_one(&self.path, at, &id, op)?
        } else {
            write_existing(&self.path, at, &id, op)?
        };
        self.snapshot = ReadCache::default();
        self.opened = true;
        if !fresh {
            println!("相同消息已存在，未重复写入");
            return Ok(());
        }
        match op[0] {
            "add" | "append" | "revise" => {
                let book = load(&self.path).map_err(|e| format!("已写入，但回读失败，{e}"))?;
                let record = book
                    .get(&id)
                    .map_err(|e| format!("已写入，但版本已变，{e}"))?;
                let action = match op[0] {
                    "append" => "已补充",
                    "revise" => "已更正",
                    _ => "已记录",
                };
                println!(
                    "{action} #{}  {}  {}",
                    record.number,
                    id,
                    record.categories.join("+")
                );
            }
            "trash" => {
                let target = display_key(op[1]);
                println!("{target} 已移入回收站，用 /恢复 {target} 可恢复");
            }
            "restore" => println!("已恢复 {}", display_key(op[1])),
            "classify" => println!("已重新归类，提及次数不变"),
            "mention" => println!("已记录一次提及"),
            "redact" => println!("已逻辑撤回，用 /列表 核对保留的记录"),
            action if memory_net::requires_v4(action) => println!("已更新记忆策略"),
            "link" => println!("已更新详细记忆间的关联"),
            _ => return Err("未识别的操作".into()),
        }
        Ok(())
    }
    fn withdraw_dialog(&mut self, args: &str) -> Result<()> {
        let book = load(&self.path)?;
        let (target, phrase) = args.split_once(char::is_whitespace).unwrap_or((args, ""));
        let target = key(target)?;
        if target.is_empty()
            || (!target.starts_with('#')
                && !target
                    .chars()
                    .all(|c| c.is_alphanumeric() || matches!(c, '-' | '_')))
        {
            return Err("请指定一个编号或版本 ID".into());
        }
        let spec = if phrase.is_empty() {
            target.clone()
        } else {
            book.locate(&target, phrase.trim_start())?
        };
        let plan = book.preview(&[&spec])?;
        let affected: Vec<_> = book
            .entries(false)
            .into_iter()
            .chain(book.entries(true))
            .filter(|r| plan.withdraw.iter().any(|id| id == r.version))
            .map(|r| format!("#{}", r.number))
            .collect();
        println!(
            "将撤回 {} 及其历史，另存 {} 个独立片段。旧台账和备份仍含原数据。",
            affected.join("、"),
            plan.retain.len()
        );
        for (id, start, end) in &plan.retain {
            let r = book.get(id)?;
            let offset = book.source(id)?.map_or(0, |s| s.start);
            let text = book.source(id)?.map_or(r.text, |s| s.text.as_str());
            println!("保留「{}」", &text[start - offset..end - offset]);
        }
        let expected = format!("确认撤回 {target}");
        if prompt(&format!("请输入「{expected}」，其他输入取消 > "))?.as_deref()
            != Some(expected.as_str())
        {
            println!("已取消，未写入");
            return Ok(());
        }
        self.save(
            Local::now().fixed_offset(),
            &["redact", &plan.token, "--confirm", &spec],
        )
    }
    fn execute(&mut self, text: &str) -> Result<bool> {
        let at = Local::now().fixed_offset();
        let (cmd, args) = if text.starts_with('/') {
            let (cmd, args) = text.split_once(char::is_whitespace).unwrap_or((text, ""));
            (cmd, args.trim())
        } else if matches!(
            text.split_whitespace().next(),
            Some("确认销毁" | "确认撤回")
        ) {
            // Only the live confirmation dialog may consume this as a response.
            return Err("当前没有待确认的操作。若需记录这句话，请用 /记".into());
        } else {
            ("/记", text)
        };
        let path = &self.path;
        if !matches!(
            cmd,
            "/查"
                | "/路径"
                | "/深查"
                | "/记"
                | "/增"
                | "/补充"
                | "/帮助"
                | "/日期"
                | "/看"
                | "/列表"
                | "/状态"
        ) {
            self.cache = SearchCache::default();
            self.snapshot = ReadCache::default();
        }
        match (cmd, args) {
            ("/退出", "") => return Ok(true),
            ("/帮助", "") => println!("{GUIDE}"),
            ("/库", "") => libraries(path)?,
            ("/新建" | "/切换", name) => {
                let dest = sibling(path, name)?;
                if cmd == "/新建" {
                    create(&dest)?;
                } else if !fs::symlink_metadata(&dest).is_ok_and(|m| m.is_file()) {
                    return Err("找不到这个库文件，请用 /库 查看可选名称".into());
                }
                let book = load(&dest)?;
                status(&dest, &book);
                self.path = dest;
                self.opened = true;
            }
            ("/销毁", "") => return destroy_dialog(path),
            ("/记" | "/增", s) => self.save(at, &["add", s])?,
            ("/列表" | "/回收站" | "/状态" | "/类别" | "/查" | "/深查" | "/路径" | "/图", _)
                if !self.opened =>
            {
                println!("{} 尚未创建，首次记录时建库", path.display())
            }
            ("/状态", "") => read(path, at, &["status"])?,
            ("/列表", "") => read(path, at, &["list"])?,
            ("/回收站", "") => read(path, at, &["bin"])?,
            ("/联想", q) => read(path, at, &["ambient", q])?,
            ("/策略", s) => read(path, at, &["policy", &key(s)?])?,
            ("/禁提", s) => self.save(at, &["mute", &key(s)?])?,
            ("/解除禁提", s) => self.save(at, &["unmute", &key(s)?])?,
            ("/置顶", s) => self.save(at, &["pin", &key(s)?])?,
            ("/取消置顶", s) => self.save(at, &["unpin", &key(s)?])?,
            ("/确认记忆", s) => self.save(at, &["confirm", &key(s)?])?,
            ("/续期", s) => self.save(at, &["renew", &key(s)?])?,
            ("/到期", s) => {
                let (target, end) = pair(s)?;
                self.save(at, &["expire", &key(target)?, end])?;
            }
            ("/看", s) => read(path, at, &["get", &key(s)?])?,
            ("/来源", s) => read(path, at, &["source", &key(s)?])?,
            ("/历史", s) => read(path, at, &["history", &key(s)?])?,
            (mode @ ("/查" | "/路径"), q) => read_cached(
                path,
                self.snapshot.read(path)?,
                at,
                &[if mode == "/查" { "search" } else { "route" }, q],
                &mut self.cache,
            )?,
            ("/深查", q) => read_cached(
                path,
                self.snapshot.read(path)?,
                at,
                &["deep", q],
                &mut self.cache,
            )?,
            ("/日期", d) => read(path, at, &["day", d])?,
            ("/类别", "") => read(path, at, &["categories"])?,
            ("/图", "") => read(path, at, &["show"])?,
            ("/图", id) => read(path, at, &["show", id])?,
            ("/导出", q) => export(path, at, q)?,
            ("/撤回", s) => self.withdraw_dialog(s)?,
            ("/删除" | "/删", s) => self.save(at, &["trash", &key(s)?])?,
            ("/恢复", s) => self.save(at, &["restore", &key(s)?])?,
            ("/提及", s) => self.save(at, &["mention", &node_key(s)?])?,
            ("/更正" | "/改" | "/补充" | "/归类", args) => {
                let (target, data) = pair(args)?;
                let op = match cmd {
                    "/补充" => "append",
                    "/归类" => "classify",
                    _ => "revise",
                };
                self.save(at, &[op, &key(target)?, data])?;
            }
            ("/关联" | "/断开", args) => {
                let (left, tail) = pair(args)?;
                let (right, why) = pair(tail)?;
                let kind = if cmd == "/关联" { "direct" } else { "deny" };
                self.save(
                    at,
                    &["link", &node_key(left)?, &node_key(right)?, kind, why],
                )?;
            }
            _ => return Err("命令或参数未识别，输入 /帮助 查看示例".into()),
        }
        Ok(false)
    }
}
pub fn talk(path: &Path) -> Result<()> {
    let mut session = Session {
        snapshot: ReadCache::default(),
        cache: SearchCache::default(),
        path: path.to_path_buf(),
        opened: match fs::symlink_metadata(path) {
            Ok(_) => true,
            Err(e) if e.kind() == io::ErrorKind::NotFound => false,
            Err(e) => return Err(format!("无法核验记录库，{e}")),
        },
    };
    println!(
        "独立记忆实验 · 本地明文存储\n直接输入一句话就能记录。用 /列表 找编号，用 /查 关键词 找记忆和关联。\n/新建 库名   /库   /切换 库名   /补充 1 内容   /更正 1 内容   /删除 1   /帮助   /退出"
    );
    if session.opened {
        status(path, session.snapshot.read(path)?);
    } else {
        println!("{} 首次记录时建库，也可 /切换 已有库名", path.display());
    }
    while let Some(line) = prompt(&format!(
        "[{}] > ",
        session
            .path
            .file_stem()
            .unwrap_or_default()
            .to_string_lossy()
    ))? {
        if line.is_empty() {
            continue;
        }
        match session.execute(&line) {
            Ok(true) => break,
            Ok(false) => (),
            Err(e) => eprintln!("操作失败，{e}"),
        }
    }
    Ok(())
}
