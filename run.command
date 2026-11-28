#!/bin/bash
# macOS: double-click in Finder (or run ./run.command). Installs what is missing, starts all three services, opens the app.
# Equivalent of run.bat on Windows. The Terminal window stays open while the app runs; close it or press Ctrl+C to stop.
cd "$(dirname "$0")" || exit 1
./start-all.sh --install || { echo "Install failed. See the messages above."; read -n 1 -s -r -p "Press any key to close."; exit 1; }
./start-all.sh
