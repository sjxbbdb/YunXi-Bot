# 云熙整合版记忆系统

[跨记录检索实测](lab/parallel/convergence.md) · [立体加权图并行检索指南](../docs/立体加权图并行检索指南.md) · [并行检索实验](lab/parallel/README.md) · [开发与验收记录](https://github.com/sjxbbdb/YunXi/blob/main/docs/architecture/history.md)

这是一个能独立运行的 macOS 对话实验。可以在同一窗口保存事实、追问原话、改正旧值、限制主动提及、恢复或撤回记录。窗口使用独立的本地库，日用 Bot、DSH 服务和个人库都保持原状。

## 在 Mac 上试用

准备 Rust 1.88 或更新版本、Apple 命令行开发工具、Python 3.11+、Node.js 22+。窗口在 Homebrew 常用目录和系统目录查找 Node 与 Python。首次编译可能需要 Cargo 下载锁定的依赖。到本文件所在目录运行以下命令。

```sh
sh runtime/work/rebuild.sh
/bin/zsh transport/ui/打开云熙记忆实验.command
```

也可双击[打开云熙记忆实验.command](transport/ui/打开云熙记忆实验.command)。首次启动会构建缺少的程序。修改 Rust 或 Objective-C 源码后重新执行上面的构建命令。

1. 发送「记住，我的露营灯放在玄关的红箱子里。」检查预览，点确认。
2. 问「我之前把露营灯放在哪了？」发送「记录列表」查看编号。以下假定编号是 #1。
3. 发送「更正 #1 我的露营灯放在书房的蓝柜子里。」确认后再查看「原话 #1」「历史 #1」「整理记忆」。
4. 确认「别主动提 #1」后，普通聊天不再主动使用该条。「查 #1」仍可明确回查。「允许提及 #1」恢复主动提及。
5. 试「移到回收站 #1」「回收站」「恢复 #1」。确认「忘掉 #1」会让整条修订链退出正常读取。只用虚构内容测试。

## 对话中实际接入的机制

| 环节 | 处理与入口 |
| --- | --- |
| 保存与更正 | [会话服务](runtime/server.py)识别明确命令或候选事实，展示预览。确认票据绑定会话，5 分钟有效且只用一次。提交前校验版本，完成后回读。 |
| 记忆组织 | [Rust v4 引擎](runtime/work/source/src/)保留原文、概括、类别、关联、修订和可见性。[多向量索引](runtime/work/mv_store.py)按版本派生，使用 macOS NaturalLanguage。 |
| 回想与筛选 | [检索](runtime/work/wake.py)和[图检索与回复](runtime/work/graph_first.py)结合近期上下文、话题切换、冷记忆、近轮去重、适用性和[可回答性](runtime/work/answerability/)，按需复核证据。离线模式使用本地规则选取和展示原文。 |
| 整理 | [空闲整理](runtime/work/rounds.py)在进程内分批处理，每批最多 8 条，可主动查看有来源的摘要。未自动将整份摘要送入每轮对话。 |
| 桌面交互 | [Swift 窗口](transport/ui/)通过[隔离面板](bridge/README.md)连接后端。面板保留插件的对话和确认协议，只读工作示例使用合成库存与模拟 Worker。这里没有启动真实 DSH 或提供系统沙箱。 |

[Memory Lab](../memory-lab/README.md) 仍保留完整管理工作台和早期实验，包括[遗忘](../memory-lab/experiments/forgetting/README.md)、[记忆适用性](../memory-lab/experiments/memory-use/README.md)与[流式复核](../memory-lab/experiments/stream-review/README.md)。这些实验可独立运行。整合窗口显示核验后的完整回复，未启用流式推送，也未开放全部 CLI 管理命令。整合版内置对应的 Rust 源码，包含独立的视图和控制接口。

## 数据与选配服务

默认离线，不需要密钥。选择 OpenAI 会将消息和必要的候选记忆发给云端并可能产生费用。需要保留同级 memory-lab 目录，按[工作台说明](../memory-lab/desk/README.md)构建并授权 YunXiOpenAI，再在实验窗口确认切换。只使用该辅助程序的非交互模式，模型设置见[传输模块](transport/unified_transport.py)。工作台的其他模型选项不随此窗口切换。

两种模式分库存放。相同模式重启后保留已确认的记忆，聊天气泡和未批准的改动不会恢复。本地明文台账位于 runtime/work/mem，派生索引和摘要位于 runtime/work/derived，面板临时文件在 bridge/panel-* 下。逻辑撤回不会抹除历史台账、备份和已发送的云端内容。不要上传运行目录。

## 离线回归

从本目录运行 `sh checks.sh`。脚本构建引擎，依次检查 Rust、Python、面板协议、合成对话、桌面通信、Swift 后端与模型传输协议。合成测试会创建独立的本地测试库。这里没有附带开发机的会话、历史模型回执、基准题库或编译产物。测试通过只能说明相应机制可用，不能据此推断真实对话质量或云端延迟。
