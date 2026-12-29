#!/bin/bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
export PATH="$HOME/.cargo/bin:/opt/homebrew/bin:$PATH"
cargo build --locked --offline --release --quiet
dest="$PWD/target/desk"
app="$dest/记忆工作台.app/Contents"
mkdir -p "$app/MacOS" "$app/Resources"
# Only these two files determine the login Keychain client's identity.
if [[ ! -x "$dest/YunXiOpenAI" || desk/KeychainTransport.swift -nt "$dest/YunXiOpenAI" || desk/KeychainUI.h -nt "$dest/YunXiOpenAI" ]]; then
  swiftc -swift-version 5 -warnings-as-errors -parse-as-library -import-objc-header desk/KeychainUI.h desk/KeychainTransport.swift -o "$dest/YunXiOpenAI"
fi
if [[ ! -x "$dest/cloud" || desk/ModelCatalog.swift -nt "$dest/cloud" || desk/Cloud.swift -nt "$dest/cloud" ]]; then
  swiftc -swift-version 5 -warnings-as-errors desk/ModelCatalog.swift desk/Cloud.swift -o "$dest/cloud"
fi
if [[ ! -x "$dest/tester" || desk/ModelCatalog.swift -nt "$dest/tester" || desk/Dialogue.swift -nt "$dest/tester" || desk/Manager.swift -nt "$dest/tester" || desk/Lab.swift -nt "$dest/tester" ]]; then
  swiftc -swift-version 5 -warnings-as-errors desk/ModelCatalog.swift desk/Dialogue.swift desk/Manager.swift desk/Lab.swift -o "$dest/tester"
fi
if [[ ! -x "$app/MacOS/MemoryDesk" || desk/ModelCatalog.swift -nt "$app/MacOS/MemoryDesk" || desk/Dialogue.swift -nt "$app/MacOS/MemoryDesk" || desk/Manager.swift -nt "$app/MacOS/MemoryDesk" || desk/App.swift -nt "$app/MacOS/MemoryDesk" ]]; then
  swiftc -swift-version 5 -warnings-as-errors desk/ModelCatalog.swift desk/Dialogue.swift desk/Manager.swift desk/App.swift -o "$app/MacOS/MemoryDesk"
fi
cp desk/index.html "$app/Resources/index.html"
cp desk/Info.plist "$app/Info.plist"
