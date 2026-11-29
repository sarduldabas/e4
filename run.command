#!/bin/bash
# macOS: one script that does everything. Checks and installs what is missing (first time: 15-30 minutes), starts all three services, opens the app.
#   Terminal:  bash run.command        (works on a freshly downloaded folder; or double-click it in Finder)
# Equivalent of run.bat on Windows. The Terminal window stays open while the app runs; close it or press Ctrl+C to stop.
cd "$(dirname "$0")" || exit 1
xattr -dr com.apple.quarantine . 2>/dev/null   # a downloaded folder is marked "from the internet"
chmod +x setup.sh start-all.sh check-model.sh 2>/dev/null
bash ./setup.sh "$@" || { echo; echo "Setup did not finish. Read the messages above; running it again continues where it stopped."; read -n 1 -s -r -p "Press any key to close."; exit 1; }
bash ./start-all.sh
