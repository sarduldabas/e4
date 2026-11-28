"""A depth check for a written section. The verifier asks whether every claim is supported; this asks whether the section is worth reading: does it answer its questions, compare
and quantify where the figures allow, name the decisive number in its headline, and show a chart where the plan asks for one. Pure code; the findings go back to the analyst once."""
from __future__ import annotations

import re

_DIGIT = re.compile(r"\d")


def _t(lang: str, de: str, en: str) -> str:
    return de if lang == "de" else en


def questions_of(sec: dict, draft: dict) -> list[dict]:
    """Every question of the section with the analyst's answer (open when it gave none)."""
    by = {a["question_id"]: a for a in draft.get("answers", [])}
    out = []
    for n, q in enumerate(sec.get("questions", []), 1):
        a = by.get(f"q{n}", {})
        out.append({"id": f"q{n}", "text": q, "status": a.get("status", "open"), "claim_ids": a.get("claim_ids", []), "note": a.get("note", "")})
    return out


def comparable(ev: list[dict]) -> bool:
    """Two or more figures of one unit about different things or periods: a comparison, a ranking or a development is possible."""
    by_unit: dict[str, set] = {}
    for e in ev:
        if e.get("value") is None or not e.get("unit"):
            continue
        by_unit.setdefault(e["unit"], set()).add((e.get("entity") or e.get("statement", "")[:40], e.get("period") or "", e["value"]))
    return any(len(v) >= 2 for v in by_unit.values())


def problems(lang: str, draft: dict, ev: list[dict], calcs: list[dict], sec: dict) -> list[str]:
    claims = draft.get("claims", [])
    out: list[str] = []
    numeric = [e for e in ev if e.get("value") is not None]
    if len(ev) >= 6 and len(claims) < 4:
        out.append(_t(lang, f"Nur {len(claims)} Aussagen bei {len(ev)} Belegen: jede Frage des Abschnitts, jeder Vergleich und die Folgerung brauchen eine eigene Aussage.",
                      f"Only {len(claims)} claims from {len(ev)} findings: every question of the section, every comparison and the consequence need a claim of their own."))
    if comparable(numeric) and not any(c.get("kind") == "analysis" and (c.get("calc_ids") or len(c.get("evidence_ids", [])) >= 2) for c in claims):
        out.append(_t(lang, "Die Zahlen erlauben einen Vergleich (Optionen, Zeiträume oder Rangfolge), aber keine Aussage vergleicht sie: Differenz absolut und in Prozent nennen, mit den Optionen des Briefs in gleicher Reihenfolge.",
                      "The figures allow a comparison (options, periods or ranking) but no claim compares them: state the difference in absolute and relative terms, with the options of the brief in the same order."))
    if any(c.get("kind") in ("number", "analysis") for c in claims) and not _DIGIT.search(draft.get("headline", "")):
        out.append(_t(lang, "Die Überschrift nennt keine Zahl: sie soll die Kernaussage mit der entscheidenden Zahl und ihrer Folge für die Entscheidung enthalten.",
                      "The headline has no figure: it should carry the key message with the decisive number and its consequence for the decision."))
    for q in questions_of(sec, draft):
        if q["status"] == "open" and ev:
            out.append(_t(lang, f"Frage {q['id']} ist nicht beantwortet: „{q['text']}“. Mit den Belegen beantworten oder in open_points begründen, was fehlt.",
                          f"Question {q['id']} is not answered: “{q['text']}”. Answer it from the findings or state in open_points what is missing."))
    if sec.get("visual") in ("comparison", "trend", "share") and comparable(numeric) and not draft.get("charts"):
        out.append(_t(lang, f"Der Plan sieht ein Diagramm vor ({sec['visual']}) und die Zahlen reichen dafür: ein Diagramm mit Werten aus den Belegen oder Berechnungen liefern.",
                      f"The plan calls for a chart ({sec['visual']}) and the figures allow one: return a chart with values from the findings or calculations."))
    return out[:6]


def open_points_from(lang: str, draft: dict, sec: dict) -> list[str]:
    """Questions that stay open are told to the author as open points."""
    have = {p.lower() for p in draft.get("open_points", [])}
    out = []
    for q in questions_of(sec, draft):
        if q["status"] != "answered":
            text = _t(lang, f"Offen: {q['text']}", f"Open: {q['text']}") + (f" ({q['note']})" if q["note"] else "")
            if text.lower() not in have:
                out.append(text[:240])
    return out
