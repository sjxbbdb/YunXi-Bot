#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
export YUNXI_ISOLATED_PROVIDER=offline
sh runtime/work/rebuild.sh
(cd runtime/work/source && cargo fmt --all -- --check && cargo test --locked)
(cd runtime && python3 -B -m unittest discover -v)
node --test bridge/panel.test.mjs
node lab/dialogue.mjs
python3 -B lab/desktop_test.py offline
/bin/zsh transport/ui/test.sh
