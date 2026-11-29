#!/usr/bin/env bash
# Checks the connection to the model (Foundry / Azure OpenAI) in plain words. Reads agents/.env.
cd "$(dirname "$0")/agents" || exit 1
[ -x .venv/bin/python ] || { echo "Run ./setup.sh first."; exit 1; }
.venv/bin/python check_model.py
