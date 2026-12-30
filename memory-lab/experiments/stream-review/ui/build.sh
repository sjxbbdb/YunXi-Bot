#!/bin/sh
set -eu
cd "$(dirname "$0")"
swiftc -O Display.swift -o Display
