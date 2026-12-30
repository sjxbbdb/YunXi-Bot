# 记忆激活与适用性判断实验

本目录保存性能优化前的独立实验版。举例来说，用户进楼时手里拿着台灯，家人以前怎么处理旧灯罩对这一步没有帮助。等用户准备按门铃时，如果家人要求先打电话的约定仍然有效，才有必要提醒。

实验与 [Memory Lab](../../README.md) 共用同一提交中的基础源码。实验新增的 Rust 视图和测试只在临时副本中构建。正式工作台、Bot、DSH 和已有记忆库均不加载本目录。

## 阅读与调用入口

| 文件 | 用途 |
| --- | --- |
| [use_memory.py](use_memory.py) | 当前读取入口。每个会话创建一个 `MemoryUse`，通过 `turn` 传入实验库、原句、带时区的时间、会话标识、最近用户消息和模型回调 |
| [union.py](union.py) · [plan.py](plan.py) | 模拟库与增、改、查判断。更正需要依据，提交前复验版本 |
| [wake.py](wake.py) · [rust-overlay](rust-overlay/) | 授权视图、类别与概括检索、详细证据、同层关系和冷却记忆激活 |
| [need.py](need.py) · [applicable.py](applicable.py) | 先用用户消息判断当下需求，再用原文核查对象、时间与用途 |
| [anchored.py](anchored.py) · [delivery.py](delivery.py) | 分歧时固定当前消息中的依据，保留历史限定，抑制重复展示 |
| [sample_response.py](sample_response.py) | 只把允许使用的片段交给回复模型，生成前后检查版本和来源 |

最近消息为按时间顺序排列的用户文本与已提交记录 ID 对，没有写入时用 `None`。模型回调接收任务名、说明、结构化资料和校验函数，返回通过校验的结果。完整返回值包含调试候选，不能原样发给回复模型。模型与外部服务均需调用方单独配置。下列离线测试使用合成示例和模拟回调，无需 API 密钥。

## 在 Mac 上离线验证

需要 Rust 1.88 或更新版本、Python 3.10 或更新版本、Xcode 命令行工具、系统中文语义资源以及已缓存的 Cargo 依赖。第一次准备依赖时可在 Memory Lab 根目录执行 `cargo fetch --locked`。从本 README 所在目录运行下面的命令。结果和模拟数据留在打印出的临时目录中。

```sh
(
  set -eu
  umask 077
  lab=$(mktemp -d "${TMPDIR:-/tmp}/yunxi-memory-use.XXXXXXXX")
  echo "$lab"
  mkdir "$lab/source"
  cp -R ../../Cargo.toml ../../Cargo.lock ../../build.rs ../../src ../../tests ../../example.tsv ../../view.html "$lab/source/"
  cp -R rust-overlay/. "$lab/source/"
  cp ./*.py "$lab/"
  cd "$lab"
  export MEMORY_CACHE_ONLY=1
  unset MEMORY_SYNTHETIC_AUDIT ALLOW_SYNTHETIC_LIVE
  cargo fmt --all --manifest-path source/Cargo.toml -- --check
  cargo test --manifest-path source/Cargo.toml --locked --offline --target-dir rust
  cargo build --manifest-path source/Cargo.toml --release --locked --offline --target-dir rust
  xcrun clang -dynamiclib -O2 -fobjc-arc -framework Foundation -framework NaturalLanguage source/src/natural.m -o semantic.dylib
  python3 -B -m unittest discover -p 'test_*.py'
)
```

## 冻结版验证范围

本机验证通过 Rust 195 项和 Python 121 项。旧题回放另用保留在本机的模拟快照和模型回执，按实际采用的来源编号计分，错误也计为未通过。两组 96 轮来自同一组对话的不同写入快照，各命中 25 次、正确不提 71 次。60 个故事的 240 条跨月分支通过 237 条，包含 118 条正确命中和 119 条正确不提。其余 2 条有时间冲突，1 条未通过上游摘录校验。

这些成绩用于回归比较。仓库不含原始对话库、模型请求回执、运行台账或本机二进制文件。公开的离线测试验证模块行为，无法从这些测试单独复现旧题成绩。优化方案尚未实施。
