#!/usr/bin/env bash
cd "$(dirname "$0")/agents" || exit 1
[ -x .venv/bin/python ] || { echo "Run setup.sh first."; exit 1; }
.venv/bin/python check_vision.py "$@"
