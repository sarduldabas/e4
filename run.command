#!/bin/bash
# macOS: double-click in Finder (or run ./run.command). Checks and installs everything that is missing (first time: 15-30 minutes), starts all three services, opens the app.
# Equivalent of run.bat on Windows. The Terminal window stays open while the app runs; close it or press Ctrl+C to stop.
cd "$(dirname "$0")" || exit 1
chmod +x setup.sh start-all.sh 2>/dev/null
./setup.sh || { echo; echo "Setup did not finish. Read the messages above; running run.command again continues where it stopped."; read -n 1 -s -r -p "Press any key to close."; exit 1; }
./start-all.sh
