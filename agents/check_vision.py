"""Proves that the VISION model really reads pictures: sends a test page (printed text, a table and a bar chart) through the running agents service and shows
what the model read. A model that cannot see answers with invented or empty text; the check compares the answer with what is printed on the page.

  python check_vision.py [http://localhost:8002]

Run it after `check-model` is green. Needs the agents service running; no key is shown anywhere.
"""
from __future__ import annotations

import base64
import io
import json
import sys
import urllib.error
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8002").rstrip("/")


def page() -> str:
    from PIL import Image, ImageDraw, ImageFont

    try:
        f = ImageFont.truetype("DejaVuSans.ttf", 30)
        small = ImageFont.truetype("DejaVuSans.ttf", 22)
    except OSError:
        f = small = ImageFont.load_default()
    im = Image.new("RGB", (1100, 1000), "white")
    d = ImageDraw.Draw(im)
    d.text((60, 40), "Lieferantenstrategie 2027 - Beschlussvorlage", fill="black", font=f)
    d.text((60, 100), "Gesamtkosten: 4,2 Mio EUR, Umsetzung bis 31.03.2027", fill="black", font=small)
    d.text((60, 140), "Referenznummer ZX-7731-Q", fill="black", font=small)
    for i, (q, v) in enumerate((("Q1", 120), ("Q2", 210), ("Q3", 170), ("Q4", 330))):
        x = 140 + i * 200
        d.rectangle((x, 880 - v, x + 120, 880), fill=(40, 80, 160))
        d.text((x + 30, 890), q, fill="black", font=small)
        d.text((x + 25, 850 - v), str(v), fill="black", font=small)
    d.text((140, 930), "Abbildung 1: Umsatz je Quartal in TEUR", fill="black", font=small)
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=90)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def post(path: str, payload: dict) -> dict:
    req = urllib.request.Request(BASE + path, json.dumps(payload).encode(), {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=180) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        return {"error": f"HTTP {e.code}: {e.read().decode()[:300]}"}
    except Exception as e:  # noqa: BLE001
        return {"error": f"{e.__class__.__name__}: {e}"}


def main() -> int:
    img = page()
    print(f"Agents service: {BASE}\n")
    bad = 0
    r = post("/v1/agents/document-reader/run", {"lang": "de", "file_name": "test.pdf", "pages": [{"key": "p1", "locator": "S. 1", "reason": "scanned", "image": img}]})
    print("1. document-reader (OCR of a scanned page)")
    if "error" in r:
        print("   FAIL", r["error"])
        return 1
    print(f"   mode: {r['mode']}   model: {r.get('model')}   {r.get('duration_ms')} ms   note: {r.get('note') or '-'}")
    pg = (r["output"]["pages"] or [{}])[0]
    text = pg.get("text", "")
    print("   text read:", " | ".join(text.splitlines()[:6])[:300] or "(nothing)")
    print(f"   legibility: {pg.get('legibility')}   figures found: {len(pg.get('figures', []))}")
    for fg in pg.get("figures", []):
        print(f"     - {fg['kind']} box=({fg['x0']:.2f},{fg['y0']:.2f})-({fg['x1']:.2f},{fg['y1']:.2f}) caption={fg.get('caption')!r}")
    checks = {"printed text read": "ZX-7731" in text.replace(" ", "") or "ZX-7731-Q" in text, "number read": "4,2" in text, "chart found as a figure": any(f["kind"] == "chart" for f in pg.get("figures", []))}
    if r["mode"] != "llm":
        print("   FAIL: the agent ran in RULES mode, so no picture was looked at. Run check-model first (agents/.env: endpoint, deployment, key or Entra sign-in).")
        bad += 1
    for k, v in checks.items():
        print(f"   {'OK  ' if v else 'FAIL'} {k}")
        bad += 0 if v else 1
    print("\n2. asset-analyst (chart data from a picture)")
    r2 = post("/v1/agents/asset-analyst/run", {"lang": "de", "sections": [{"key": "s1", "title": "Umsatz"}], "assets": [{"id": "a1", "caption": "", "width": 1100, "height": 1000, "image": img}]})
    if "error" in r2:
        print("   FAIL", r2["error"])
        return 1
    a = (r2["output"]["assets"] or [{}])[0]
    ch = a.get("chart") or {}
    vals = [v for s in ch.get("series", []) for v in s.get("values", [])]
    print(f"   mode: {r2['mode']}   role: {a.get('role')}   treatment: {a.get('treatment')}   legibility: {a.get('legibility')}   whole page: {a.get('whole_page')}")
    print(f"   chart: labels={ch.get('labels')} values={vals}")
    ok_chart = sorted(vals) == [120, 170, 210, 330] or sorted(vals) == [120.0, 170.0, 210.0, 330.0]
    print(f"   {'OK  ' if ok_chart else 'FAIL'} the four printed bar values were read exactly")
    bad += 0 if ok_chart and r2["mode"] == "llm" else 1
    print("\nRESULT:", "vision works" if not bad else f"{bad} check(s) failed: see above")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
