"""The look of the deck that the author can change after the slides are made: colours, fonts, the footer.

Two levels. The DECK style (kept with the report) overrides the theme of the template for all slides; a SLIDE style (inside the slide's spec)
overrides it for one slide. Everything is checked here, so a model that suggests something odd ("colour: nicely green", font "Comic Zalando") can
not break a slide: unknown keys and values are dropped, colour words are turned into hex, fonts must come from a short safe list.
"""
from __future__ import annotations

import copy
import re

HEX = re.compile(r"^#?([0-9A-Fa-f]{6})$")
COLOR_KEYS = ("title", "primary", "accent", "text", "muted")  # title = slide headlines; primary = the main brand colour (titles by default, key figures, table headers, title slide)
FONTS = ("Arial", "Calibri", "Cambria", "Candara", "Century Gothic", "Garamond", "Georgia", "Helvetica", "Segoe UI", "Tahoma", "Times New Roman", "Trebuchet MS", "Verdana")
SLIDE_KEYS = ("title_color", "primary_color", "table", "hide_footer", "hide_page_number")
TABLE_LOOKS = ("striped", "plain", "grid", "minimal")  # striped: filled header, every second row tinted · plain: filled header, thin lines · grid: all borders · minimal: no fill, coloured header text with a line below

# Colour words (German and English) -> a hex that reads well on white and next to the other colours of a VW-style deck.
NAMED = {
    "blue": "#001E50", "blau": "#001E50", "dark blue": "#001E50", "dunkelblau": "#001E50", "light blue": "#00B0F0", "hellblau": "#00B0F0", "cyan": "#00B0F0",
    "green": "#1E8E5A", "grün": "#1E8E5A", "gruen": "#1E8E5A", "dark green": "#0B5D3B", "dunkelgrün": "#0B5D3B", "light green": "#5CB85C", "hellgrün": "#5CB85C",
    "red": "#C0392B", "rot": "#C0392B", "dark red": "#8E1B12", "dunkelrot": "#8E1B12",
    "orange": "#E67E22", "yellow": "#F2B600", "gelb": "#F2B600", "purple": "#6C3FA0", "violett": "#6C3FA0", "lila": "#6C3FA0",
    "black": "#111111", "schwarz": "#111111", "white": "#FFFFFF", "weiß": "#FFFFFF", "weiss": "#FFFFFF",
    "gray": "#5B6670", "grey": "#5B6670", "grau": "#5B6670", "teal": "#0F8B8D", "petrol": "#0F8B8D", "türkis": "#0F8B8D", "pink": "#C2185B", "brown": "#6D4C41", "braun": "#6D4C41",
}


def color_of(v) -> str | None:
    """'#1e8e5a', '1E8E5A' or a colour word -> '#1E8E5A'; anything else -> None."""
    if not isinstance(v, str):
        return None
    t = v.strip()
    m = HEX.match(t)
    if m:
        return "#" + m.group(1).upper()
    return NAMED.get(t.lower())


def font_of(v) -> str | None:
    if not isinstance(v, str):
        return None
    low = v.strip().lower()
    return next((f for f in FONTS if f.lower() == low), None)


def _flag(v) -> bool | None:
    return v if isinstance(v, bool) else None


def clean_table(raw) -> dict:
    """How tables look: {"look": one of TABLE_LOOKS, "header_color": colour}. Only valid entries survive."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {}
    look = str(raw.get("look") or "").strip().lower()
    if look in TABLE_LOOKS:
        out["look"] = look
    if (c := color_of(raw.get("header_color"))):
        out["header_color"] = c
    return out


def clean_style(raw) -> dict:
    """A deck style: {"colors": {...}, "fonts": {...}, "footer": {"show", "source_line", "page_number", "text"}}. Only valid entries survive."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {}
    colors = {k: c for k in COLOR_KEYS if (c := color_of((raw.get("colors") or {}).get(k)))}
    if colors:
        out["colors"] = colors
    fonts = {k: f for k in ("heading", "body") if (f := font_of((raw.get("fonts") or {}).get(k)))}
    if fonts:
        out["fonts"] = fonts
    if (table := clean_table(raw.get("table"))):
        out["table"] = table
    ft = raw.get("footer") if isinstance(raw.get("footer"), dict) else {}
    footer = {k: v for k in ("show", "source_line", "page_number") if (v := _flag(ft.get(k))) is not None}
    if isinstance(ft.get("text"), str):
        footer["text"] = re.sub(r"\s+", " ", ft["text"]).strip()[:160]
    if footer:
        out["footer"] = footer
    return out


def merge_style(base: dict | None, patch: dict | None) -> dict:
    """Puts `patch` over `base`, entry by entry (the footer text '' clears a custom text)."""
    out = copy.deepcopy(clean_style(base))
    for part, vals in clean_style(patch).items():
        out.setdefault(part, {}).update(vals)
    for part in ("footer",):
        if out.get(part, {}).get("text") == "":
            out[part].pop("text")
    return {k: v for k, v in out.items() if v}


def clean_slide_style(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    out: dict = {}
    if (c := color_of(raw.get("title_color"))):
        out["title_color"] = c
    if (c := color_of(raw.get("primary_color"))):
        out["primary_color"] = c  # the main colour of this slide: its table header and key figures (the headline has its own, title_color)
    if (table := clean_table(raw.get("table"))):
        out["table"] = table
    for k in ("hide_footer", "hide_page_number"):
        if raw.get(k) is True:
            out[k] = True
    return out


def apply_style(theme: dict, style: dict | None) -> dict:
    """The theme with the deck style on top. The result also carries `footer`: what the footer of the slides shows."""
    th = copy.deepcopy(theme)
    st = clean_style(style)
    th["colors"].setdefault("title", th["colors"]["primary"])
    for k, v in st.get("colors", {}).items():
        th["colors"][k] = v
    if "primary" in st.get("colors", {}):
        if "title" not in st["colors"]:
            th["colors"]["title"] = st["colors"]["primary"]
        th["palette"][0] = st["colors"]["primary"]
    if "accent" in st.get("colors", {}) and len(th["palette"]) > 1:
        th["palette"][1] = st["colors"]["accent"]
    th["table"] = st.get("table", {})
    th["fonts"].update(st.get("fonts", {}))
    th["fonts_set"] = sorted(st.get("fonts", {}))  # which fonts the author chose (they win over the template's)
    th["colors_set"] = sorted(st.get("colors", {}))
    th["footer_set"] = sorted(st.get("footer", {}))  # what the author chose for the footer (otherwise a template keeps its own)
    th["footer"] = {"show": True, "source_line": True, "page_number": True, "text": "", **st.get("footer", {})}
    return th


def title_color(theme: dict, spec: dict) -> str:
    return (spec.get("style") or {}).get("title_color") or theme["colors"].get("title") or theme["colors"]["primary"]


def footer_parts(theme: dict, spec: dict) -> tuple[bool, str, bool]:
    """(draw the footer?, left text, show the page number?) for one slide."""
    f = theme.get("footer") or {"show": True, "source_line": True, "page_number": True, "text": ""}
    st = spec.get("style") or {}
    if not f["show"] or st.get("hide_footer"):
        return False, "", False
    left = f["text"] or (spec.get("source_line", "") if f["source_line"] else "")
    return True, left, bool(f["page_number"]) and not st.get("hide_page_number")

