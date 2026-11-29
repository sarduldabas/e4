"""Builds the sample PowerPoint and PDF of the web demo, with the same text as the demo report (dual sourcing for battery cells).

    python e2e/make_sample_deck.py          writes committee-report-assistant/src/sample/Committee_report_sample_{de,en}.{pptx,pdf}

The slides are built by the real slide engine of the backend (the same one that makes the PowerPoint in Live mode), so the file shows what the product delivers.
Needs: Node (for tools/dump-demo-data.mjs), the backend's Python packages, and LibreOffice only for the PDF (skipped when it is not installed).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.core.slides import normalise  # noqa: E402
from app.core.slides.render_pptx import build_pptx  # noqa: E402

FRONT = Path(os.environ.get("FRONT_DIR") or ROOT / "committee-report-assistant")
OUT = FRONT / "src" / "sample"

T = {
    "en": {"decision": "Decision requested", "scope": "Scope", "rec": "Recommendation", "cols": ["Option", "Cell cost (€/kWh)", "Premium (€/kWh)", "Qual. cost", "First volume", "Risk score"],
           "risk_cols": ["ID", "Risk", "Likelihood", "Impact", "Level", "Mitigation"], "ms_cols": ["Milestone", "When"], "levels": {1: "Low", 2: "Medium", 3: "High"},
           "lh": {"High": "High", "Medium": "Medium", "Low": "Low"}, "cap": "Committed capacity at Supplier B (GWh)", "cap_note": "Capacity beyond 2029 is not yet confirmed.",
           "price": "Cell price outlook (€ per kWh)", "price_note": "Prices fall about 2% per year; Supplier B stays 2–3% above Supplier A.", "A": "Supplier A", "B": "Supplier B", "M": "Market",
           "recommended": "Recommended: option 2, dual source 60/40.", "kpis": [("+0.6", "€ per kWh", "premium for the 60/40 split"), ("19", "M€ per year", "extra cost at 32 GWh"),
                                                                                  ("46,000", "vehicles", "at risk in a six-week outage"), ("Mar 2028", "", "first volume from Supplier B")]},
    "de": {"decision": "Beschlussvorschlag", "scope": "Abgrenzung", "rec": "Empfehlung", "cols": ["Option", "Zellkosten (€/kWh)", "Aufpreis (€/kWh)", "Qualif.-Kosten", "Erstes Volumen", "Risk Score"],
           "risk_cols": ["ID", "Risiko", "Wahrscheinlichkeit", "Auswirkung", "Stufe", "Gegenmaßnahme"], "ms_cols": ["Meilenstein", "Wann"], "levels": {1: "Niedrig", 2: "Mittel", 3: "Hoch"},
           "lh": {"High": "Hoch", "Medium": "Mittel", "Low": "Niedrig"}, "cap": "Zugesagte Kapazität bei Lieferant B (GWh)", "cap_note": "Die Kapazität nach 2029 ist noch nicht bestätigt.",
           "price": "Preisausblick Zellen (€ pro kWh)", "price_note": "Die Preise sinken um etwa 2 % pro Jahr; Lieferant B bleibt 2–3 % über Lieferant A.", "A": "Lieferant A", "B": "Lieferant B", "M": "Markt",
           "recommended": "Empfohlen: Option 2, Dual Source 60/40.", "kpis": [("+0,6", "€ pro kWh", "Aufpreis für die 60/40-Aufteilung"), ("19", "Mio. € pro Jahr", "Mehrkosten bei 32 GWh"),
                                                                                  ("46.000", "Fahrzeuge", "gefährdet bei sechs Wochen Ausfall"), ("März 2028", "", "erstes Volumen von Lieferant B")]},
}


def num(x: float, lang: str) -> str:
    s = f"{x:.1f}"
    return s.replace(".", ",") if lang == "de" else s


def specs_for(lang: str, d: dict) -> list[dict]:
    L = T[lang]
    sl = {s["id"]: s for s in d["slides"]}
    bl = lambda items: {"slot": "bullets", "type": "bullets", "items": [{"text": x} for x in items]}  # noqa: E731
    out = [normalise({"kind": "title", "title": sl["sl-title"]["title"], "subtitle": f"{d['committee']} · {d['date']} · {d['dept']} · v2"}, lang)[0]]

    s1 = sl["sl-s1"]
    out.append(normalise({"layout": "exec-summary", "kind": "summary", "title": s1["title"], "notes": s1["notes"], "blocks": [
        {"slot": "kpis", "type": "kpis", "items": [{"value": v, "unit": u, "label": lab} for v, u, lab in L["kpis"]]}, bl(s1["bullets"]),
        {"slot": "callout", "type": "callout", "title": L["decision"], "text": (s1["decision"] or "").split(":", 1)[-1].strip(), "tone": "decision"}]}, lang)[0])

    s2 = sl["sl-s2"]
    out.append(normalise({"layout": "text-callout", "title": s2["title"], "notes": s2["notes"], "blocks": [
        bl(s2["bullets"][:3]), {"slot": "callout", "type": "callout", "title": L["scope"], "text": s2["bullets"][3], "tone": "info"}]}, lang)[0])

    s3 = sl["sl-s3"]
    known = [c for c in d["capacity"] if c["gwh"] is not None]
    out.append(normalise({"layout": "text-chart", "title": s3["title"], "notes": s3["notes"], "blocks": [
        bl(s3["bullets"]), {"slot": "chart", "type": "chart", "chart": {"type": "column", "title": L["cap"], "unit": "GWh", "labels": [str(c["year"]) for c in known],
                                                                          "series": [{"name": "GWh", "values": [c["gwh"] for c in known]}]}}]}, lang)[0])

    s4 = sl["sl-s4a"]
    rows = [[f"{o['id']}. {o['name']}", num(o["cost"], lang), "–" if o["premium"] is None else "+" + num(o["premium"], lang), o["qual"], o["first"], num(o["risk"], lang)] for o in d["options"]]
    out.append(normalise({"layout": "table-callout", "title": s4["title"], "notes": s4["notes"], "blocks": [
        {"slot": "table", "type": "table", "header": L["cols"], "rows": rows, "highlight_row": next(i for i, o in enumerate(d["options"]) if o.get("recommended"))},
        {"slot": "callout", "type": "callout", "title": L["rec"], "text": L["recommended"], "tone": "good"}]}, lang)[0])

    s4b = sl["sl-s4b"]
    p = d["price"]
    pick = [0, 2, 5]  # 2027, 2029, 2032: three points keep the chart readable
    out.append(normalise({"layout": "chart-callout", "title": s4b["title"], "notes": s4b["notes"], "blocks": [
        {"slot": "chart", "type": "chart", "chart": {"type": "column", "title": L["price"], "unit": "€/kWh", "labels": [str(p["years"][i]) for i in pick],
                                                       "series": [{"name": L["A"], "values": [p["a"][i] for i in pick]}, {"name": L["B"], "values": [p["b"][i] for i in pick]}]}},
        {"slot": "callout", "type": "callout", "title": "", "text": L["price_note"], "tone": "info"}]}, lang)[0])

    s5 = sl["sl-s5"]
    rrows = [[r["id"], r["name"], L["levels"][r["l"]], L["levels"][r["i"]], L["lh"][("High" if r["l"] * r["i"] >= 6 else "Medium" if r["l"] * r["i"] >= 3 else "Low")], r["mitigation"]] for r in d["risks"]]
    out.append(normalise({"layout": "table", "title": s5["title"], "notes": s5["notes"], "blocks": [{"slot": "table", "type": "table", "header": L["risk_cols"], "rows": rrows}]}, lang)[0])

    s6 = sl["sl-s6"]
    out.append(normalise({"layout": "table-text", "title": s6["title"], "notes": s6["notes"], "blocks": [
        {"slot": "table", "type": "table", "header": L["ms_cols"], "rows": [[m["label"], m["text"]] for m in d["milestones"]]}, bl(s6["bullets"])]}, lang)[0])

    s7 = sl["sl-s7"]
    first, rest = s7["bullets"][0], s7["bullets"][1:]
    half = (len(rest) + 1) // 2
    out.append(normalise({"layout": "decision", "kind": "decision", "title": s7["title"], "notes": s7["notes"], "blocks": [
        {"slot": "callout", "type": "callout", "title": L["decision"], "text": first, "tone": "decision"},
        bl(rest[:half]), {"slot": "bullets2", "type": "bullets", "items": [{"text": x} for x in rest[half:]]}]}, lang)[0])
    return out


def main() -> None:
    data = json.loads(subprocess.run(["node", "tools/dump-demo-data.mjs"], cwd=FRONT, capture_output=True, text=True, check=True).stdout)
    OUT.mkdir(parents=True, exist_ok=True)
    for lang in ("de", "en"):
        specs = specs_for(lang, data[lang])
        pptx = OUT / f"Committee_report_sample_{lang}.pptx"
        pptx.write_bytes(build_pptx(specs, lang=lang))
        print("written", pptx.name, f"({len(specs)} slides)")
        soffice = shutil.which("soffice") or shutil.which("libreoffice")
        if soffice:
            with tempfile.TemporaryDirectory() as tmp:
                subprocess.run([soffice, "--headless", "--convert-to", "pdf", "--outdir", tmp, str(pptx)], check=True, capture_output=True, timeout=240, env={"HOME": tmp, "PATH": "/usr/bin:/bin:/usr/local/bin"})
                shutil.copy(Path(tmp) / pptx.with_suffix(".pdf").name, OUT / pptx.with_suffix(".pdf").name)
            print("written", pptx.with_suffix(".pdf").name)
        else:
            print("LibreOffice not found: PDF skipped")


if __name__ == "__main__":
    main()
