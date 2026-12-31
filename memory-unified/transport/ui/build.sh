#!/bin/zsh
set -eu

cd -- "${0:A:h}"
umask 077
mkdir -p .build
if [[ ! -x .build/YunXiMemoryTrial || Backend.swift -nt .build/YunXiMemoryTrial || main.swift -nt .build/YunXiMemoryTrial ]]; then
    scratch="$(mktemp -d .build/compile.XXXXXX)"
    trap 'rm -rf -- "$scratch"' EXIT
    xcrun swiftc -swift-version 5 -warnings-as-errors -module-cache-path .build/modules \
        Backend.swift main.swift -o "$scratch/YunXiMemoryTrial"
    mv -f -- "$scratch/YunXiMemoryTrial" .build/YunXiMemoryTrial
fi
