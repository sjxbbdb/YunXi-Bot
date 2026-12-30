# 立体加权图的记忆复核与流式回复

这是独立实验，正式工作台、Bot 和 DSH 都不会自动加载。它在[上一版记忆激活实验](../memory-use/)的基础上，验证同一条记忆能否帮助当前问题，以及用户要等多久才能读到第一句话。既有 v4 台账仍是事实来源，向量索引可以重建。

## 已验证的处理顺序

1. [建立可见视图](wake.py)。先限制来源、有效期、禁提和近期重复内容。更严格的过滤移除记录后，重新绑定受影响的概括，避免沿概括或关联边把隐藏内容带回。
2. [维护多用途向量](mv_store.py)。详情按原文提取全文、类别范围、对象、动作、情景、条件、结果和经验，缺失维度留空。概括和类别各保留自身文本及可见下层节点的中心向量。由 macOS 中文 NaturalLanguage 计算。索引失效后重建，异常返回降级标记。
3. [检索与扩展](graph_first.py)。结合树上的类别、概括、详情，沿[加权边](graph_links.py)补充关联信息。综合词面、语义、上下文和来源，最多六个候选。匹配分数不授予读取权限。
4. [决定是否复核](on_demand.py)。没有适用候选或整组隐含关联弱时直接聊天。证据相互印证、候选唯一且无风险时直接带入一条。涉及指代、时间变化、对象冲突、图上关联或证据不足时，按[适用性规则](scope_policy.py)交给独立复核，再答复。复核选中的记录仍可被回复模型弃用。
5. [流式提交](stream_io.py)。同一进程复用连接。内部复核不展示，回复只显示解码后的正文。先检查使用决定，首字前复核来源，后续片段重新检查冻结快照，结束时校验完整答复及记忆来源。中断时取消未完成输出，已显示的文字无法收回。当前版本仅针对模拟库实验。

[VectorMemory](vector_memory.py) 提供本地检索和聊天入口。聊天需要调用方提供会话窗口和模型回调。使用相同会话对象逐轮传入用户文本与对应记忆 ID，不能把内部候选列表当作回复。模型不能自行突破权限、改变台账或跳过审批。

## 这版测到了什么

同一批 672 轮回归对话和 96 轮附加题，GPT-6.2 Sol 低推理档，最多 11 路模拟会话并发，单会话有序。首字从 macOS 测试窗口收到发送事件算到正文首次绘制并提交刷新。完整回复包含最终校验和窗口刷新。窗口可能截断长文本，时间不含人工授权和屏幕物理扫描。参见[分段实测数据](phases.json)。

| 路径 | 轮数 | 首字平均 | 完整平均 | 首字 P95 | 完整 P95 |
|---|---:|---:|---:|---:|---:|
| 无需单独复核 | 179 | 1.236 秒 | 1.707 秒 | 1.822 秒 | 2.358 秒 |
| 先复核记忆 | 589 | 2.746 秒 | 3.261 秒 | 3.706 秒 | 4.407 秒 |
| 全部 | 768 | 2.394 秒 | 2.899 秒 | 3.633 秒 | 4.232 秒 |

共 1,357 次成功请求，无重试。761 轮在模型完成事件前绘制首字。独立复核本身平均占用 1.486 秒，按发生复核的 589 轮计算。按是否命中指定来源或按要求不引用记忆计分，本轮 762/768，上轮非流式 763/768。上轮完整结果平均 2.890 秒，只计到后端返回。两轮模型输出和环境不同，不能由此推断流式传输导致准确率变化。

## 在 Mac 上离线运行

需要 Python 3.10 或更高版本、Rust 1.88 或更高版本、Apple 命令行工具、系统中文语义资源及已缓存的 Cargo 依赖。首次可在 Memory Lab 根目录执行 `cargo fetch --locked`。在当前 README 所在目录运行以下命令，复用同一提交内的基础实验源码，只在临时目录构建和写入模拟库。

```sh
(
  set -eu
  umask 077
  root=$(mktemp -d "${TMPDIR:-/tmp}/yunxi-stream.XXXXXXXX")
  echo "$root"
  d="$root/lab/source/work"
  mkdir -p "$d/source"
  cp -R ../../Cargo.toml ../../Cargo.lock ../../build.rs ../../src ../../tests ../../example.tsv ../../view.html "$d/source/"
  cp -R ../memory-use/rust-overlay/. "$d/source/"
  cp natural.m "$d/source/src/"
  cp ../memory-use/*.py "$d/"
  cp ./*.py "$d/"
  cd "$d"
  export MEMORY_CACHE_ONLY=1
  unset MEMORY_SYNTHETIC_AUDIT ALLOW_SYNTHETIC_LIVE SYNTHETIC_RUN
  cargo fmt --all --manifest-path source/Cargo.toml -- --check
  cargo test --manifest-path source/Cargo.toml --locked --offline --target-dir rust
  cargo build --manifest-path source/Cargo.toml --release --locked --offline --target-dir rust
  xcrun clang -dynamiclib -O2 -fobjc-arc -framework Foundation -framework NaturalLanguage source/src/natural.m -o semantic.dylib
  python3 -B -m unittest discover -p 'test_*.py'
  python3 -B mv_demo.py
)
```

公开组合在本机通过 195 项 Rust 测试与 220 项 Python 测试。演示写入三条虚构记录并检索布丁用的杯子，不连接云端。需要演示用的虚构样例以外的数据时，须由使用者准备自己的获准数据。

## 实验组件的边界

- [Swift 传输](meter/Transport.swift)、[原生测速窗口](ui/Display.swift)和[流式解析器](stream_decoder.py)分别处理 Responses 事件、绘制回执和结构化正文。Swift 编译脚本只构建，离线示例不启动凭证程序。运行直连程序会请求 macOS 钥匙串授权，并可能发送数据及产生 API 费用。
- [测速入口](stream_run.py)、[逐轮校验](stream_check.py)、[统计](stream_stats.py)、[回放页面生成](stream_page.py)和 [归档测试](archive-tests/) 依赖实验输入、只读快照或回执。历史对话、逐条记录、向量缓存、密钥及可执行程序均不随仓库分发，公开测试无法重新生成上表。
- [早期计时程序](meter/LatencyTransport.swift)对应独立测速通道。当前流式版本使用 Transport.swift。两份 Swift 文件分别编译，不能一起传给编译器。
