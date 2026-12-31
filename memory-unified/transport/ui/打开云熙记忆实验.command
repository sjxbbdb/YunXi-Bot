#!/bin/zsh
set -eu

cd -- "${0:A:h}"
server="${PWD:h:h}/bridge/desktop.mjs"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.cargo/bin:$PATH"
if [[ ! -f "$server" ]] || ! command -v python3 >/dev/null || ! command -v node >/dev/null; then
    print -u2 '找不到实验后端、Node 或 Python。请保留实验目录结构后重试。'
    exit 1
fi
work="${PWD:h:h}/runtime/work"
if [[ ! -x "$work/rust/release/memory-net" || ! -f "$work/semantic.dylib" ]]; then
    /bin/sh "$work/rebuild.sh"
fi
/bin/zsh ./build.sh
exec ./.build/YunXiMemoryTrial "$server"
