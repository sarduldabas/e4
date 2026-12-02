#!/usr/bin/env bash
# Can this computer draw slides as pictures (LibreOffice / PowerPoint)? Needed for the vision check and the exact view.
cd "$(dirname "$0")/backend" || exit 1
[ -x .venv/bin/python ] || { echo "Run setup.sh first."; exit 1; }
.venv/bin/python check_render.py "$@"
