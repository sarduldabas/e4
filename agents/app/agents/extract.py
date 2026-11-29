"""Plain-text understanding for the brief: what is the topic, which committee, which date, ...

Rule based on purpose: fast, free, deterministic and easy to test. A language-model extractor can replace
these functions later without changing the agent's contract.
"""
from __future__ import annotations

import re
from datetime import date

from ..schemas import BriefFile

MONTHS_EN = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
MONTHS_DE = ["januar", "februar", "märz", "april", "mai", "juni", "juli", "august", "september", "oktober", "november", "dezember"]

_STOP_SIMPLE = r"(?:[.,;]|$)"


def _next_date(day: int, month: int, today: date) -> str | None:
    """dd.mm.yyyy for the next occurrence of day/month (this year, or next year if already past)."""
    for year in (today.year, today.year + 1):
        try:
            d = date(year, month, day)
        except ValueError:
            return None
        if d >= today:
            return d.strftime("%d.%m.%Y")
    return None


def parse_date(text: str, today: date) -> str | None:
    m = re.search(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4})\b", text)
    if m:
        return f"{int(m[1]):02d}.{int(m[2]):02d}.{m[3]}"
    m = re.search(r"\b(\d{1,2})\.?\s+(" + "|".join(MONTHS_DE) + r")\b", text, re.I)
    if m:
        return _next_date(int(m[1]), MONTHS_DE.index(m[2].lower()) + 1, today)
    m = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(" + "|".join(MONTHS_EN) + r")\b", text, re.I)
    if m:
        return _next_date(int(m[1]), MONTHS_EN.index(m[2].lower()) + 1, today)
    m = re.search(r"\b(" + "|".join(MONTHS_EN) + r")\s+(\d{1,2})(?:st|nd|rd|th)?\b", text, re.I)
    if m:
        return _next_date(int(m[2]), MONTHS_EN.index(m[1].lower()) + 1, today)
    return None


# ---- named fields: "the topic is ...", "audience: ...", "Zielgruppe ist ..." ---------------------------------------
_ART = r"(?:the |our |my |this |der |die |das |unser(?:e|em|en)? |mein(?:e|em|en)? )?"
_LABEL_WORDS = (r"topic|subject|title|audience|target group|decision|date|deadline|committee|meeting|thema|titel|zielgruppe|zielpublikum|entscheidung|datum|termin|gremium|sitzung")
# where a value ends: sentence end, or the next label ("... the date is ...", "... Zielgruppe: ..."), or speech-recognition slips for "date is" ("8 is", "date" heard as a number)
_STOP = (r"(?=\s*(?:[.;!?\n]|$)|\s*,?\s*(?:and |und |also |außerdem )?" + _ART + r"(?:" + _LABEL_WORDS + r")(?: requested| needed| gewünscht)?\s*(?:is|are|or|:|=|ist|sind)\b"
         r"|\s+\d{1,2}\s+is\b|\s*,\s*(?:and |und )?(?:the |die |der )?(?:" + _LABEL_WORDS + r")\b)")
_IS = r"\s*(?:is|are|:|=|ist|sind|lautet|-)\s+"


def _field(text: str, labels: str, *, also: str = "") -> str | None:
    """The value written after a label ("the topic is X"), up to the next label or the end of the sentence. `also` allows more link words (a dictated "is" can come out as "or")."""
    link = r"\s*(?:is|are|:|=|ist|sind|lautet|-" + (("|" + also) if also else "") + r")\s+"
    m = re.search(r"\b" + _ART + r"(?:" + labels + r")(?: requested| needed| required| gewünscht)?" + link + r"(?P<v>[^\n]{2,160}?)" + _STOP, text, re.I)
    if not m:
        return None
    v = re.sub(r"\s+", " ", m["v"]).strip(" \"'“”„:-")
    return v or None


def infer_audience(text: str) -> str | None:
    v = _field(text, r"audience|target group|zielgruppe|zielpublikum|readers|adressaten", also="or")
    if v:
        return _cap(_no_when(v)[:120])
    m = re.search(r"\b(?:presented? to|presenting to|for (?:the )?(?:senior management|management|board|steering committee|executives?|leadership)|vor dem|vor der|für den vorstand|für die geschäftsführung)\s*(?P<v>[^.,;\n]{0,80})", text, re.I)
    if m:
        whole = m[0].strip()
        whole = re.sub(r"^(?:presented? to|presenting to|for)\s+(?:the\s+)?", "", whole, flags=re.I)
        whole = _no_when(whole)
        return _cap(whole[:120]) if whole else None
    return None


def _no_when(v: str) -> str:
    """"senior management next week" -> "senior management": a time that follows the audience belongs to the date."""
    return re.sub(r"\s+(?:next|this|last)\s+\w+$|\s+(?:tomorrow|today|morgen|heute)$|\s+(?:nächste|diese)[rn]?\s+\w+$", "", v, flags=re.I).strip()


def infer_decision_text(text: str) -> str | None:
    """What the author asks the committee to decide, in their own words, when they said it ("decision requested: approve option A", "we need approval for the budget")."""
    v = _field(text, r"decision|entscheidung|beschlussvorschlag|ask|ziel der sitzung")
    if v:
        return _cap(v[:200])
    m = re.search(r"\b(?:we|i) (?:need|request|ask for|seek|want|require)\s+(?:an? )?(?P<what>decision|approval|release|go-ahead|sign-off)(?:\s+(?P<prep>on|for|of|to)\s+(?P<v>[^.;\n]{3,150}?))?" + _STOP, text, re.I) or \
        re.search(r"\bwir (?:benötigen|brauchen|erbitten)\s+(?:eine |die )?(?P<what>entscheidung|freigabe|genehmigung|zustimmung)(?:\s+(?P<prep>für|zu|über|von)\s+(?P<v>[^.;\n]{3,150}?))?" + _STOP, text, re.I)
    if m:
        return _cap(f"{m['what']} {m['prep']} {m['v']}" if m["v"] else m["what"])
    return None


def infer_web(text: str) -> bool | None:
    """False when the author says no web research is wanted ("no website", "ohne Internet"). Nothing is inferred the other way round: the switch is on by default."""
    if re.search(r"\b(?:no|without|skip|don'?t use|do not use|kein(?:e|en)?|ohne)\s+(?:the\s+)?(?:web ?sites?|web|internet|online|websuche|web ?search|web ?research|recherche im (?:web|internet))\b", text, re.I):
        return False
    return None


def infer_topic(text: str) -> str | None:
    named = _field(text, r"topic|subject|title|thema|titel")
    if named:
        return _cap(named[:90])
    m = re.search(r"\bon (?:our |the |my )?([^.,;]{12,90}?)" + _STOP_SIMPLE, text, re.I) or re.search(
        r"\b(?:zu|zur|zum|über)\s+(?:unserer |unserem |der |dem |die |das )?([^.,;]{12,90}?)(?:\s+(?:vorbereiten|besprechen|präsentieren)|" + _STOP_SIMPLE + ")",
        text,
        re.I,
    )
    if m:
        return _cap(m[1].strip())
    first = re.split(r"[.!?]", text)[0].strip()
    return _cap(first[:80]) if len(first) >= 12 else None


_C_WORD = r"(?:committee|board|council|gremium|ausschuss|lenkungskreis|lenkungsausschuss|steering group)"
_C_STOP = {"report", "bericht", "meeting", "sitzung", "paper", "vorlage", "decision", "decide", "decides", "members", "presentation", "deck", "slides", "approval", "should", "must", "needs", "need", "can", "has", "have", "soll", "muss", "on", "at", "for", "with", "and", "or", "about", "by", "to", "in", "of", "from", "next", "this", "that", "which", "where", "when", "no", "without", "using", "is", "was", "will",
           "am", "um", "für", "mit", "und", "oder", "zum", "zur", "zu", "bei", "von", "ohne", "über", "nächste", "diese", "dieser", "ist", "wird", "wir", "ich", "i", "we", "the", "a", "an", "to", "das", "der", "die", "den", "dem", "ein", "eine"}
_NOT_COMMITTEE = {"pdf", "csv", "xls", "xlsx", "ppt", "pptx", "docx", "zip", "url", "api", "usd", "eur", "tco", "roi", "kpi", "ceo", "cfo", "cto", "sap", "web", "ai", "faq"}


def _committee_words(rest: str, limit: int = 5) -> str:
    """The words of a name that follow "committee is ..." / "Gremium: ...", up to a stop word, a punctuation mark or a date."""
    out: list[str] = []
    for w in re.findall(r"[^\s,.;:!?()]+", rest):
        if w.lower() in _C_STOP or re.match(r"\d", w) or len(out) >= limit:
            break
        out.append(w)
    return " ".join(out)


def _name_case(v: str) -> str:
    """Dictation comes in lower case: "technical development" -> "Technical Development"; what the author capitalised (FAKOM, VW) stays as written."""
    v = re.sub(r"^(?:the|der|das|die|dem|den|des|for|to|before|für|vor|im|beim|bei)\s+", "", v.strip(), flags=re.I)
    return " ".join(w[:1].upper() + w[1:] if w.islower() else w for w in v.split())


def detect_committee(text: str, preset_id: str | None = None) -> str | None:
    """The committee the author named, in their words: "the committee is technical development", "committee technical development", "Gremium: Technische Entwicklung",
    "for the Investment Committee", "FAKOM report". No list of committees: whatever is said is taken."""
    m = re.search(rf"\b(?i:{_C_WORD})\s*(?:(?i:is|ist|as|called|named|heißt|heisst|namens)|[=:–-])\s*(?:(?i:the|das|der|die)\s+)?(?P<v>[^\n]{{3,80}})", text)
    if m and (v := _committee_words(m["v"])):
        return _name_case(v)
    m = re.search(rf"(?P<v>(?:[A-ZÄÖÜ][\w&-]*\s+){{1,5}}(?i:committee|board|council|gremium|ausschuss|lenkungskreis))\b", text)  # "Technical Steering Committee"
    if m and len(v := _name_case(m["v"]).split()) > 1:
        return " ".join(v)
    m = re.search(r"(?P<v>(?:[A-ZÄÖÜ][\w-]*\s+){0,3}[\wÄÖÜäöü]*(?i:ausschuss|lenkungskreis))\b", text)  # "Technischen Lenkungsausschuss"
    if m:
        return _name_case(m["v"])
    m = re.search(rf"\b(?i:{_C_WORD})\s+(?P<v>[^\n]{{3,80}})", text)  # dictated without a verb: "committee technical development, no web"
    if m and (v := _committee_words(m["v"])):
        return _name_case(v)
    m = re.search(r"\b(?P<v>[A-ZÄÖÜ]{3,10})(?:(?:[- ](?i:report|bericht|meeting|sitzung|paper|vorlage|committee|ausschuss|gremium))|\s+(?i:on|am|vom)\s+\d)", text)
    if m and m["v"].lower() not in _NOT_COMMITTEE:
        return m["v"]
    return None


# ---- hints about what the text already says -------------------------------------------------

_DECISION = [
    ("postpone", r"postpone|verschieb"),
    ("info", r"for information|zur information|informieren|zur kenntnis|inform the committee"),
    ("budget", r"release (?:the )?budget|budget (?:release|freigeben)|budgetfreigabe|budget freigeb"),
    ("approve", r"approv|approval|decid|decision|genehmig|beschluss|entscheid|freigabe"),
]


def infer_decision(text: str) -> str | None:
    """Which kind of ask the user already named ('approve', 'budget', ...), or None."""
    for option_id, pattern in _DECISION:
        if re.search(pattern, text, re.I):
            return option_id
    return None


def states_favourite(text: str) -> bool:
    return bool(
        re.search(
            r"\bi (?:think|favou?r|prefer|recommend|believe)\b|my recommendation|we should\b"
            r"|\bich (?:halte|bevorzuge|empfehle|favorisiere|würde)\b|meine empfehlung|wir sollten",
            text,
            re.I,
        )
    )


def mentions_precedent(text: str) -> bool:
    return bool(
        re.search(
            r"last time|last year|previous (?:report|meeting|decision)|earlier (?:report|meeting|decision)"
            r"|letztes mal|beim letzten mal|letztes jahr|vorherig|früher(?:e|en|er)? (?:bericht|sitzung|beschluss)",
            text,
            re.I,
        )
    )


def find_precedent_file(files: list[BriefFile]) -> str | None:
    """A previous report among the uploads: 'report/bericht/minutes' plus a year, quarter or committee name."""
    for f in files:
        n = f.name
        if re.search(r"report|bericht|protokoll|minutes", n, re.I) and re.search(r"20\d\d|q[1-4]|fakom|committee|gremium", n, re.I):
            return n
    return None


def word_count(text: str) -> int:
    return len([w for w in text.split() if w])


def _cap(s: str) -> str:
    return s[:1].upper() + s[1:]
