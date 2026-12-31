#!/bin/sh
# Rebuild the isolated local reader and Chinese vector bridge on this Mac.
set -eu
cd "$(dirname "$0")"
umask 077
export CARGO_TARGET_DIR="${CARGO_TARGET_DIR:-$PWD/source/target}"
mkdir -p rust/release mem derived home data/acceptance
cargo build --manifest-path source/Cargo.toml --release --locked
cp "$CARGO_TARGET_DIR/release/memory-net" rust/release/memory-net.new
mv rust/release/memory-net.new rust/release/memory-net
xcrun clang -fobjc-arc -O2 -Wall -Wextra -dynamiclib source/src/natural.m -framework Foundation -framework NaturalLanguage -o semantic.new.dylib
mv semantic.new.dylib semantic.dylib
