#!/bin/zsh
set -eu
cd "$(dirname "$0")"
export PATH="$HOME/.cargo/bin:$PATH"
umask 077
cargo build --release --locked --offline --quiet
mkdir -p data
exec ./target/release/memory-net data/记忆.mem talk
