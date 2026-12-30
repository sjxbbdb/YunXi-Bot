#!/bin/sh
set -eu
cd "$(dirname "$0")"
umask 077
swiftc -swift-version 5 -parse-as-library -O -import-objc-header KeychainUI.h Transport.swift -o YunXiStream
codesign --force --sign - --identifier ai.yunxi.experiment.stream YunXiStream
codesign --verify --strict YunXiStream
