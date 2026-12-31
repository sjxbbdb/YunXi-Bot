#!/bin/zsh
set -eu

cd -- "${0:A:h}"
/bin/zsh ./build.sh
xcrun swiftc -swift-version 5 -warnings-as-errors -module-cache-path .build/modules \
    Backend.swift BackendCheck.swift -o .build/BackendCheck
./.build/BackendCheck "$PWD/fake_backend.py"
python3 -B -m unittest discover -v -s .. -p 'test_unified_transport.py'
