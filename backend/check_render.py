"""Can this computer draw slides as pictures? Everything that LOOKS at the deck (the vision check of every slide, the repair loop, the exact view in the app) depends on it.
Prints what was found and, if something is missing, the one command that fixes it. Exit code 0 = slides can be drawn."""
import json
import sys

from app.core.slides import raster

d = raster.diagnose()
print(json.dumps(d, indent=2))
if d["available"] and d["test_render"] == "ok":
    print(f"\nOK: slides are drawn by {d['engine']}. The vision check and the exact view can run.")
    sys.exit(0)
print("\nNOT READY: slides cannot be drawn on this computer, so nothing is looked at before the draft is shown.")
for f in d["fix"]:
    print(" ->", f)
sys.exit(1)
