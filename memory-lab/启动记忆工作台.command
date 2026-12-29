#!/bin/zsh
set -euo pipefail
cd "$(dirname "$0")"
bash desk/build.sh
open "target/desk/记忆工作台.app"
