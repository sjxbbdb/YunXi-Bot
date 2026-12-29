#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
export PATH="$HOME/.cargo/bin:/opt/homebrew/bin:$PATH"
cargo build --locked --offline --release --quiet
dest="$PWD/target/desk"
app="$dest/记忆工作台.app/Contents"
mkdir -p "$app/MacOS" "$app/Resources"
# Rebuilding an ad-hoc signed Keychain client can cause macOS to request authorization again.
if [[ ! -x "$dest/cloud" || desk/Cloud.swift -nt "$dest/cloud" ]]; then
  swiftc -swift-version 5 -warnings-as-errors desk/Cloud.swift -o "$dest/cloud"
fi
if [[ ! -x "$dest/tester" || desk/Manager.swift -nt "$dest/tester" || desk/Lab.swift -nt "$dest/tester" ]]; then
  swiftc -swift-version 5 -warnings-as-errors desk/Manager.swift desk/Lab.swift -o "$dest/tester"
fi
if [[ ! -x "$app/MacOS/MemoryDesk" || desk/Manager.swift -nt "$app/MacOS/MemoryDesk" || desk/App.swift -nt "$app/MacOS/MemoryDesk" ]]; then
  swiftc -swift-version 5 -warnings-as-errors desk/Manager.swift desk/App.swift -o "$app/MacOS/MemoryDesk"
fi
cp desk/index.html "$app/Resources/index.html"
cp desk/Info.plist "$app/Info.plist"
