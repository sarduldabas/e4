"""Builds docs/COE4_Architecture_and_Hosting_Options.pdf (needs: pip install reportlab).   python docs/build_architecture_pdf.py"""
from __future__ import annotations

from pathlib import Path

from reportlab.graphics.shapes import Drawing, Line, Polygon, Rect, String
from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import BaseDocTemplate, Frame, KeepTogether, PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle

OUT = Path(__file__).with_name("COE4_Architecture_and_Hosting_Options.pdf")
NAVY, BLUE, SKY = colors.HexColor("#001E50"), colors.HexColor("#0B5CAD"), colors.HexColor("#E8F0FA")
GREY, LINE, PALE = colors.HexColor("#5B6573"), colors.HexColor("#C5CEDA"), colors.HexColor("#F5F7FA")
GREEN, GREENBG = colors.HexColor("#1E8E5A"), colors.HexColor("#E6F4EC")
AMBER, AMBERBG = colors.HexColor("#B7791F"), colors.HexColor("#FBF1DC")
RED, REDBG = colors.HexColor("#B3261E"), colors.HexColor("#FBE7E5")
W = A4[0] - 36 * mm  # text width

# ------------------------------------------------------------------------------------------------ styles
base = ParagraphStyle("base", fontName="Helvetica", fontSize=9.4, leading=13.2, textColor=colors.HexColor("#1B2430"), alignment=TA_LEFT, spaceAfter=5)
H1 = ParagraphStyle("h1", parent=base, fontName="Helvetica-Bold", fontSize=15, leading=19, textColor=NAVY, spaceBefore=4, spaceAfter=7)
H2 = ParagraphStyle("h2", parent=base, fontName="Helvetica-Bold", fontSize=10.8, leading=14, textColor=BLUE, spaceBefore=7, spaceAfter=3)
SMALL = ParagraphStyle("small", parent=base, fontSize=8, leading=10.6, textColor=GREY, spaceAfter=3)
CAP = ParagraphStyle("cap", parent=SMALL, fontName="Helvetica-Oblique", spaceAfter=8)
BUL = ParagraphStyle("bul", parent=base, leftIndent=11, bulletIndent=1, spaceAfter=2.2)
CELL = ParagraphStyle("cell", parent=base, fontSize=8.2, leading=10.6, spaceAfter=0)
CELLB = ParagraphStyle("cellb", parent=CELL, fontName="Helvetica-Bold", textColor=NAVY)
CELLH = ParagraphStyle("cellh", parent=CELL, fontName="Helvetica-Bold", textColor=colors.white)
TITLE = ParagraphStyle("title", parent=base, fontName="Helvetica-Bold", fontSize=23, leading=27, textColor=NAVY, spaceAfter=2)
SUB = ParagraphStyle("sub", parent=base, fontSize=11.5, leading=15, textColor=GREY, spaceAfter=8)


def P(t, s=base): return Paragraph(t, s)
def bullets(items, s=BUL): return [Paragraph(i, s, bulletText="•") for i in items]
def H(t, s=H1): return Paragraph(t, s)


def table(rows, widths, header=True, zebra=True, valign="TOP"):
    data = [[c if not isinstance(c, str) else Paragraph(c, CELLH if (header and r == 0) else (CELLB if ci == 0 else CELL)) for ci, c in enumerate(row)] for r, row in enumerate(rows)]
    t = Table(data, colWidths=[w * W for w in widths], repeatRows=1 if header else 0)
    st = [("VALIGN", (0, 0), (-1, -1), valign), ("BOX", (0, 0), (-1, -1), 0.5, LINE), ("INNERGRID", (0, 0), (-1, -1), 0.3, LINE),
          ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 3.5), ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5)]
    if header: st.append(("BACKGROUND", (0, 0), (-1, 0), NAVY))
    if zebra: st += [("BACKGROUND", (0, r), (-1, r), PALE) for r in range(2 if header else 1, len(rows), 2)]
    t.setStyle(TableStyle(st))
    return t


def callout(text, kind="info"):
    bg, fg = {"info": (SKY, BLUE), "warn": (AMBERBG, AMBER), "good": (GREENBG, GREEN), "bad": (REDBG, RED)}[kind]
    t = Table([[Paragraph(text, ParagraphStyle("co", parent=base, fontSize=8.8, leading=12, spaceAfter=0))]], colWidths=[W])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), bg), ("LINEBEFORE", (0, 0), (0, -1), 3, fg), ("LEFTPADDING", (0, 0), (-1, -1), 8),
                           ("RIGHTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    return t


# ------------------------------------------------------------------------------------------------ drawing helpers
def wrap(text, font, size, maxw):
    out, cur = [], ""
    for word in text.split():
        trial = (cur + " " + word).strip()
        if stringWidth(trial, font, size) <= maxw or not cur: cur = trial
        else: out.append(cur); cur = word
    return out + ([cur] if cur else [])


def box(d, x, y, w, h, title, lines=(), fill=SKY, stroke=BLUE, tcolor=NAVY, fs=8.4, sub=6.9, dashed=False):
    r = Rect(x, y, w, h, rx=5, ry=5, fillColor=fill, strokeColor=stroke, strokeWidth=1)
    if dashed: r.strokeDashArray = [3, 2]
    d.add(r)
    tl = wrap(title, "Helvetica-Bold", fs, w - 8)
    sl = [s for t in lines for s in wrap(t, "Helvetica", sub, w - 8)]
    total = len(tl) * (fs + 2) + (len(sl) * (sub + 2.2) + 2 if sl else 0)
    if total > h - 4: print(f"  ! text too tall in box '{title}' ({total:.0f} > {h - 4})")
    ty = y + h / 2 + total / 2 - fs
    for t in tl:
        d.add(String(x + w / 2, ty, t, fontName="Helvetica-Bold", fontSize=fs, fillColor=tcolor, textAnchor="middle")); ty -= fs + 2
    ty -= 0 if not sl else 1.5
    for s in sl:
        d.add(String(x + w / 2, ty, s, fontName="Helvetica", fontSize=sub, fillColor=GREY, textAnchor="middle")); ty -= sub + 2.2
    return (x, y, w, h)


def arrow(d, x1, y1, x2, y2, label=None, color=BLUE, dashed=False, both=False, lpos=0.5, loff=(0, 4), fs=6.6):
    import math
    ln = Line(x1, y1, x2, y2, strokeColor=color, strokeWidth=1.1)
    if dashed: ln.strokeDashArray = [3, 2]
    d.add(ln)

    def head(x, y, ang):
        a, b = 5.2, 2.6
        d.add(Polygon([x, y, x - a * math.cos(ang) + b * math.sin(ang), y - a * math.sin(ang) - b * math.cos(ang),
                       x - a * math.cos(ang) - b * math.sin(ang), y - a * math.sin(ang) + b * math.cos(ang)], fillColor=color, strokeColor=color, strokeWidth=0.4))
    ang = math.atan2(y2 - y1, x2 - x1)
    head(x2, y2, ang)
    if both: head(x1, y1, ang + math.pi)
    if label:
        mx, my = x1 + (x2 - x1) * lpos + loff[0], y1 + (y2 - y1) * lpos + loff[1]
        d.add(String(mx, my, label, fontName="Helvetica", fontSize=fs, fillColor=GREY, textAnchor="middle"))


def zone(d, x, y, w, h, label, stroke=LINE, fill=None, bottom=False):
    r = Rect(x, y, w, h, rx=7, ry=7, fillColor=fill or colors.HexColor("#FBFCFE"), strokeColor=stroke, strokeWidth=0.9)
    r.strokeDashArray = [4, 3]
    d.add(r)
    d.add(String(x + 7, y + 4 if bottom else y + h - 11, label, fontName="Helvetica-Bold", fontSize=7.2, fillColor=GREY))


def note(d, x, y, text, size=7, color=GREY, anchor="start", bold=False):
    d.add(String(x, y, text, fontName="Helvetica-Bold" if bold else "Helvetica", fontSize=size, fillColor=color, textAnchor=anchor))


# ------------------------------------------------------------------------------------------------ diagrams
def d_current():
    d = Drawing(W, 250)
    bw, gap, y, h = 78, (W - 5 * 78) / 4, 160, 74
    xs = [i * (bw + gap) for i in range(5)]
    items = [("You", ["Web browser"], colors.white, LINE), ("Front end", ["React web page", "port 5173"], SKY, BLUE),
             ("Backend", ["FastAPI, port 8001", "workflow, files, slides, PowerPoint"], SKY, BLUE),
             ("Agents service", ["FastAPI, port 8002", "23 agents with their prompts"], SKY, BLUE), ("Azure Foundry", ["language and vision models, web search"], GREENBG, GREEN)]
    for x, (t, ls, f, s) in zip(xs, items): box(d, x, y, bw, h, t, ls, fill=f, stroke=s)
    for i, lab in enumerate(["HTTPS", "REST", "REST", "HTTPS"]):
        arrow(d, xs[i] + bw + 1, y + h / 2, xs[i + 1] - 1, y + h / 2, lab, both=True, loff=(0, 4))
    zone(d, 100, 30, 204, 92, "Data on this computer", bottom=True)
    box(d, 110, 46, 90, 62, "Database", ["SQLite: reports, claims, slides, log"], fill=colors.white)
    box(d, 206, 46, 90, 62, "File folder", ["uploads, pictures, PowerPoint files"], fill=colors.white)
    arrow(d, 225, y - 1, 155, 109, both=True)
    arrow(d, 268, y - 1, 251, 109, both=True)
    box(d, 330, 46, 163, 62, "Azure sign-in (Entra ID)", ["your own account, no key stored"], fill=GREENBG, stroke=GREEN)
    arrow(d, 350, 109, 350, y - 1, dashed=True, color=GREEN)
    arrow(d, 450, 109, 450, y - 1, dashed=True, color=GREEN)
    note(d, 0, 14, "Today everything runs on one computer. One script (run.bat on Windows, run.command on Mac) installs and starts the three services.", 7)
    note(d, 0, 4, "Nothing is stored in the agents service. Without model access the agents answer with simple built-in rules.", 7)
    return d


def d_flow():
    d = Drawing(W, 188)
    n, bw = 5, 88
    gap = (W - n * bw) / (n - 1)
    ph = [("1  Brief and structure", ["brief", "template-analyst", "template-reader", "interviewer"], "You: check the structure"),
          ("2  Collect", ["document-reader", "analysis-planner", "source-planner", "source-screener", "web-search", "web-researcher", "evidence-extractor", "asset-analyst", "asset-curator"], "You: add material"),
          ("3  Analyse", ["section-analyst", "verifier", "red-team"], "You: review findings and flags"),
          ("4  Build slides", ["storyline-architect", "slide-writer", "deck-inspector"], "automatic"),
          ("5  Refine and export", ["edit-planner", "slide-editor", "picture-placer", "feedback-interpreter"], "You: Ask AI, versions, download")]
    top, h, step = 186, 184, 13.5
    for i, (t, ags, you) in enumerate(ph):
        x = i * (bw + gap)
        d.add(Rect(x, top - h, bw, h, rx=5, ry=5, fillColor=SKY, strokeColor=BLUE, strokeWidth=1))
        d.add(Rect(x, top - 26, bw, 26, rx=5, ry=5, fillColor=NAVY, strokeColor=NAVY))
        for k, s in enumerate(wrap(t, "Helvetica-Bold", 8, bw - 8)):
            d.add(String(x + bw / 2, top - 11 - k * 9.5, s, fontName="Helvetica-Bold", fontSize=8, fillColor=colors.white, textAnchor="middle"))
        for k, a in enumerate(ags):
            d.add(Rect(x + 6, top - 42 - k * step, bw - 12, 11.5, rx=3, ry=3, fillColor=colors.white, strokeColor=LINE, strokeWidth=0.6))
            d.add(String(x + bw / 2, top - 39.2 - k * step, a, fontName="Helvetica", fontSize=6.6, fillColor=NAVY, textAnchor="middle"))
        auto = you == "automatic"
        ls = wrap(you, "Helvetica-Bold", 6.8, bw - 14)
        bh = 8 + 8.5 * len(ls)
        d.add(Rect(x + 4, top - h + 4, bw - 8, bh, rx=3, ry=3, fillColor=GREENBG if auto else AMBERBG, strokeColor=GREEN if auto else AMBER, strokeWidth=0.7))
        for k, s in enumerate(ls):
            d.add(String(x + bw / 2, top - h + 4 + bh - 10.5 - k * 8.5, s, fontName="Helvetica-Bold", fontSize=6.8, fillColor=GREEN if auto else AMBER, textAnchor="middle"))
        if i < n - 1: arrow(d, x + bw + 1, top - 13, x + bw + gap - 1, top - 13)
    return d


def d_vm():
    d = Drawing(W, 214)
    box(d, 0, 130, 70, 60, "Users", ["browser, company network or internet"], fill=colors.white, stroke=LINE)
    zone(d, 112, 6, 262, 204, "One Azure virtual machine (Linux, Docker)")
    box(d, 126, 142, 232, 38, "Reverse proxy (Caddy or nginx)", ["HTTPS certificate, one web address"], fill=SKY)
    box(d, 126, 88, 70, 40, "Front end", ["static files"], fill=SKY)
    box(d, 206, 88, 70, 40, "Backend", ["port 8001"], fill=SKY)
    box(d, 286, 88, 72, 40, "Agents", ["port 8002"], fill=SKY)
    box(d, 126, 16, 232, 56, "VM data disk", ["SQLite database and all files; daily disk snapshot as backup"], fill=colors.white)
    arrow(d, 71, 161, 125, 161, "HTTPS", both=True)
    arrow(d, 160, 141, 160, 129); arrow(d, 241, 141, 241, 129); arrow(d, 322, 141, 322, 129)
    arrow(d, 241, 87, 241, 73, both=True)
    arrow(d, 277, 108, 285, 108, both=True)
    box(d, 408, 82, 85, 56, "Azure Foundry", ["models, web search", "reached with managed identity"], fill=GREENBG, stroke=GREEN)
    arrow(d, 359, 108, 407, 108, color=GREEN, both=True)
    box(d, 408, 148, 85, 56, "Company login", ["Cloud IDP, later (section 6)"], fill=AMBERBG, stroke=AMBER, dashed=True)
    arrow(d, 407, 161, 359, 161, color=AMBER, dashed=True)
    return d


def d_appservice():
    d = Drawing(W, 200)
    box(d, 0, 120, 70, 56, "Users", ["browser"], fill=colors.white, stroke=LINE)
    zone(d, 112, 4, 262, 192, "Azure App Service (one plan, one instance each)")
    box(d, 126, 124, 232, 56, "Web app: front end", ["static site with the HTTPS address", "Azure login (\"Easy Auth\") can be switched on here"], fill=SKY)
    box(d, 126, 76, 110, 38, "Web app: backend", ["container, port 8001"], fill=SKY)
    box(d, 248, 76, 110, 38, "Web app: agents", ["container, port 8002"], fill=SKY)
    box(d, 126, 14, 232, 52, "Storage mounted into the backend", ["Azure Files share for database and files. SQLite on a file share is slower and less safe than on a disk"], fill=AMBERBG, stroke=AMBER)
    arrow(d, 71, 148, 125, 148, "HTTPS", both=True)
    arrow(d, 181, 123, 181, 115, both=True)
    arrow(d, 237, 95, 247, 95, both=True)
    arrow(d, 181, 75, 181, 67, both=True)
    box(d, 408, 67, 85, 56, "Azure Foundry", ["models, web search", "reached with managed identity"], fill=GREENBG, stroke=GREEN)
    arrow(d, 359, 95, 407, 95, color=GREEN, both=True)
    return d


def d_containers():
    d = Drawing(W, 246)
    o = -22  # the upper part sits lower, closer to the bottom row
    box(d, 0, 214 + o, 64, 46, "Users", ["browser"], fill=colors.white, stroke=LINE)
    box(d, 80, 208 + o, 90, 58, "Front Door or App Gateway", ["HTTPS, firewall, one address"], fill=SKY, sub=6.5)
    zone(d, 184, 104 + o, 192, 162, "Azure Container Apps environment")
    box(d, 196, 212 + o, 168, 38, "Front end", ["container app"], fill=SKY)
    box(d, 196, 162 + o, 168, 38, "Backend", ["container app (1 replica)"], fill=SKY)
    box(d, 196, 112 + o, 168, 38, "Agents", ["container app (internal only)"], fill=SKY)
    arrow(d, 65, 237 + o, 79, 237 + o, both=True)
    arrow(d, 171, 237 + o, 195, 231 + o, both=True)
    arrow(d, 280, 211 + o, 280, 201 + o)
    arrow(d, 280, 161 + o, 280, 151 + o)
    box(d, 408, 216 + o, 85, 44, "PostgreSQL", ["Flexible Server: all data"], fill=colors.white)
    box(d, 408, 156 + o, 85, 44, "Blob Storage", ["uploads, pictures, decks"], fill=colors.white)
    arrow(d, 365, 188 + o, 407, 236 + o, both=True)
    arrow(d, 365, 178 + o, 407, 178 + o, both=True)
    box(d, 408, 96 + o, 85, 48, "Azure Foundry", ["models, web search", "managed identity"], fill=GREENBG, stroke=GREEN)
    arrow(d, 365, 128 + o, 407, 120 + o, color=GREEN, both=True)
    box(d, 0, 26, 110, 44, "Key Vault", ["secrets and settings"], fill=colors.white, dashed=True)
    box(d, 122, 26, 110, 44, "Log Analytics", ["logs and alerts"], fill=colors.white, dashed=True)
    box(d, 244, 26, 249, 44, "Company login (Cloud IDP), later (section 6)", ["checked at the gateway or in the backend"], fill=AMBERBG, stroke=AMBER, dashed=True)
    note(d, 0, 8, "Needs two code additions first: PostgreSQL support (the setting exists, not yet tested) and a Blob Storage adapter for the file folder.", 7)
    return d


def d_signin():
    d = Drawing(W, 128)
    bw, y, h = 96, 62, 56
    gap = (W - 4 * bw) / 3
    xs = [i * (bw + gap) for i in range(4)]
    for x, (t, ls, f, s) in zip(xs, [("User", ["opens the app"], colors.white, LINE), ("The app", ["front end and backend"], SKY, BLUE),
                                     ("Cloud IDP", ["company login"], AMBERBG, AMBER), ("The app again", ["backend checks the token"], SKY, BLUE)]):
        box(d, x, y, bw, h, t, ls, fill=f, stroke=s)
    for i, lab in enumerate(["1", "2", "3"]):
        arrow(d, xs[i] + bw + 1, y + h / 2, xs[i + 1] - 1, y + h / 2, lab, fs=8, loff=(0, 5))
    note(d, 0, 42, "1  The user opens the app and is not signed in, so the app sends the user to Cloud IDP.      2  The user signs in at Cloud IDP.", 7)
    note(d, 0, 31, "3  Cloud IDP sends the user back with a signed token: who they are and which roles they have. The backend checks that it is genuine and not", 7)
    note(d, 0, 21, "expired, then decides what this person may see and do (for example own reports only, or all reports for an admin).", 7)
    note(d, 0, 6, "Separate from this, the app signs in to Azure Foundry with its own identity (managed identity on Azure). That is not the user's login.", 7, color=GREEN)
    return d


# ------------------------------------------------------------------------------------------------ content
def build():
    s = []
    # ---- page 1
    s += [P("COE4 Committee Report Assistant", TITLE), P("How it works today, and three ways to host it on Azure", SUB)]
    s += [P("Status: 29 November 2026. For product, architecture and IT/operations. Brief and high level: enough to choose a direction, not a deployment manual.", SMALL), Spacer(1, 4)]
    s += [H("1  Summary")]
    s += [P("The app helps the author of a committee report. The author describes the report (the brief), uploads material and optionally a template. The app proposes a "
            "structure, reads the material and the public web, analyses each section so that every claim is tied to a quote or a calculation, builds a PowerPoint draft, and lets the "
            "author refine it in plain words (Ask AI). Earlier states are kept as versions. The author downloads the PowerPoint file.")]
    s += [P("<b>Today</b> it runs on one computer as three small services, with a SQLite database, a folder of files and language models in Azure Foundry. It works on "
            "Windows and on a Mac, and one script installs and starts everything. <b>Not yet tried:</b> hosting on Azure, the company login (Cloud IDP), PostgreSQL, "
            "several users at the same time.")]
    s += [P("<b>What the team needs to decide</b>", H2)]
    s += bullets(["<b>Where to host it</b> for the proof of concept, and where later (three options in section 5).",
                  "<b>How users sign in</b>: the company login (Cloud IDP) in front of the app. Not needed for the first test, needed before real use (section 6).",
                  "<b>Where the data lives</b>: a disk on one machine is enough for a POC; a database and blob storage are the production shape."])
    s += [Spacer(1, 4), P("The three hosting options at a glance", H2)]
    s += [table([["", "A  One virtual machine", "B  App Service", "C  Container Apps + PostgreSQL + Blob"],
                 ["Idea", "Same as on the laptop, on one Linux VM", "Three web apps, managed by Azure", "Production shape: separate managed services"],
                 ["Moving parts", "1 (the VM)", "3 web apps + file share", "3 container apps + database + storage + gateway"],
                 ["Rough effort*", "about 1 day", "about 2 days", "1 to 2 weeks (includes code changes and tests)"],
                 ["Fits", "POC, 1 to 5 users", "POC, small team", "Real roll-out, many users, strict IT rules"],
                 ["Main risk", "You look after the VM (updates, backup)", "SQLite on a file share is fragile", "More to build and run than a POC needs"]],
                [0.15, 0.27, 0.27, 0.31])]
    s += [P("* Rough planning figures for one person who already has access to the Azure subscription and network. Approvals, firewall rules and security reviews at the company are not included and can take longer than the technical work.", SMALL)]
    s += [PageBreak()]

    # ---- page 2: current setup
    s += [H("2  The current setup (local)")]
    s += [KeepTogether([d_current(), P("Figure 1: the three services and what they use. REST = web calls that exchange JSON data.", CAP)])]
    s += [table([["Part", "What it is", "What it does"],
                 ["Front end", "React web page (Vite), port 5173", "Everything the author sees: brief, structure, collecting, draft with slide preview, Ask AI, versions, agent log. German and English."],
                 ["Backend", "Python FastAPI, port 8001", "The workflow: it runs the stages in order, keeps the data, reads documents (Word, PowerPoint, Excel, PDF, images), builds the slides and the PowerPoint file, records every step in a log."],
                 ["Agents service", "Python FastAPI, port 8002", "Holds the 23 agents. Each agent is one job with its own instructions and a fixed answer format. It calls the models in Azure Foundry. Stores nothing."],
                 ["Azure Foundry", "Microsoft cloud service", "The language and vision models, and the web search tool. Reached with your Azure account (Entra ID); no key is stored."],
                 ["Data", "SQLite file + a folder", "Reports, claims with their quotes, calculations, slides, versions, log. Uploaded files, extracted pictures and generated PowerPoint files."]],
                [0.15, 0.27, 0.58])]
    s += [Spacer(1, 6), P("What leaves the company", H2),
          P("Only text and pictures that the agents need for a model call go to Azure Foundry, in your own Azure tenant. The public web is searched by Foundry's search tool. "
            "Uploaded files stay in the data folder. If a model is not reachable, the agents answer with simple rules and say so; the app does not stop.")]
    s += [P("What is configured where", H2)]
    s += bullets(["<b>agents/.env</b>: the Foundry endpoint, the model name per kind of job, and the sign-in mode. Created from <b>agents/.env.example</b>, which lists everything and fills in nothing.",
                  "<b>Four model sizes</b>: small (cheap, high volume), standard, strong (analysis and writing) and vision (reads pictures). Today all four can point to the same model; "
                  "each can be changed on its own line later.",
                  "<b>backend/.env</b> (optional): the data folder, the database address, upload limits, web access."])
    s += [PageBreak()]

    # ---- page 3: flow and agents
    s += [H("3  How a report is produced")]
    s += [KeepTogether([d_flow(), P("Figure 2: the five stages, the agents in each, and where the author decides.", CAP)])]
    s += [table([["Stage", "What happens"],
                 ["1  Brief and structure", "The author speaks or types the brief. The app scores it and asks what is missing, then proposes the report structure from a template, an earlier report or the topic. The author checks it."],
                 ["2  Collect", "Uploaded files are read (scans and pictures with the vision model). Research is planned per section, the public web is searched, facts are extracted with a verbatim quote and location, pictures, charts and tables are catalogued."],
                 ["3  Analyse", "For each section the calculations are planned and claims are written, each tied to evidence or a calculation. A verifier checks every claim; a red-team agent reads the whole draft like a sceptical committee member. The author sees the flags."],
                 ["4  Build slides", "A storyline (answer first, key figures, decision slide) and then the slides of each section with title, figures, chart, table, bullets and speaker notes."],
                 ["5  Refine and export", "Ask AI changes a slide, a section or the whole deck from plain words (text, depth, colours, tables, pictures) and can be undone. \"Start new version\" keeps the earlier PowerPoint. The author downloads the .pptx."]],
                [0.19, 0.81]),
          Spacer(1, 5), P("Every change and decision is recorded in a log (the Agent log page), so it can be shown later how a number or a slide came about.", SMALL)]
    s += [PageBreak(), H("4  The 23 agents", H1)]
    rows = [["Agent", "Size", "What it does"],
            ["brief", "small", "Scores the brief, says what is missing, asks up to three optional questions."],
            ["template-analyst", "strong", "Works out the report structure from a template, an earlier report, both, or the topic."],
            ["template-reader", "vision", "Looks at each slide of the PowerPoint template: heading, labels, places to write, fixed text, instructions, and what each place asks for."],
            ["interviewer", "strong", "Captures what the author says, judges what is missing per section, asks the next question."],
            ["document-reader", "vision", "Reads scans, photos, charts and screenshots; returns text, tables and a description."],
            ["analysis-planner", "strong", "Frames the case before research: type of decision, core question, options, criteria."],
            ["source-planner", "strong", "Plans the research per topic: what the material covers, what is missing, which source to use."],
            ["source-screener", "small", "Rates search hits for relevance; removes duplicates and outdated versions."],
            ["web-search", "standard", "Searches the public web with Foundry's search tool."],
            ["web-researcher", "standard", "Reads fetched web pages and extracts findings, each with a verbatim quote."],
            ["evidence-extractor", "standard", "Extracts facts, figures and risks from one document, each with quote and location."],
            ["asset-analyst", "vision", "Looks at each picture: kind, usability, crop, and for charts the data to redraw them."],
            ["asset-curator", "standard", "Picks the pictures, charts and tables that fit a section, with a caption."],
            ["section-analyst", "strong", "Plans calculations for a section, then writes its claims, each tied to evidence or a calculation."],
            ["verifier", "strong", "Checks each claim against the quotes and calculations it cites; flags unsupported numbers."],
            ["red-team", "strong", "Reads the whole draft like a sceptical committee member: hard questions, gaps, contradictions."],
            ["storyline-architect", "strong", "Plans the opening of the deck: answer first, key figures, decision slide, slides per section."],
            ["slide-writer", "strong", "Turns approved claims into slides: title, figures, chart, table, bullets, speaker notes; for a template slide also the text of each place."],
            ["deck-inspector", "vision", "Looks at the finished deck next to the template and reports what is wrong: cut-off text, overlaps, a prompt left behind, an empty place."],
            ["edit-planner", "standard", "Turns an Ask AI request into concrete steps: rewrite, add or delete slides, colours, fonts."],
            ["slide-editor", "strong", "Carries out one instruction on one slide without leaving the evidence."],
            ["picture-placer", "vision", "Decides where a picture the author chose goes: slide, layout, crop, caption."],
            ["feedback-interpreter", "standard", "Turns free-text feedback on the finished deck into structured changes."]]
    s += [table(rows, [0.2, 0.09, 0.71])]
    s += [P("How they work together: the backend calls one agent at a time over the web (or several in parallel for different documents or sections), passes in what the agent needs, "
            "and stores the structured answer. The agents never talk to each other directly and never write to the database. This keeps each agent simple to test and replace.", SMALL)]
    s += [PageBreak()]

    # ---- page: going online
    s += [H("5  Running it on the internet: what changes")]
    s += [P("Going from one computer to a server changes six things, whichever option is chosen:")]
    s += [table([["Topic", "Today", "On a server"],
                 ["Address and HTTPS", "http://localhost", "A web address with a certificate; the front end calls the backend through that address (one setting is needed at build time)."],
                 ["Who can use it", "Whoever sits at the computer", "Users must sign in (section 6). Until then, anyone who can reach the address can use it and sees all reports."],
                 ["Access to Foundry", "Your own Azure sign-in (browser)", "The app's own identity (managed identity) with a role on the Foundry resource. No browser, no key."],
                 ["Data", "A folder on the computer", "A disk or storage that survives restarts, and a backup. Container disks without a volume are wiped at every restart."],
                 ["Running jobs", "Inside the backend process", "Fine for one instance. With several copies running, jobs are not shared: keep one backend replica for now."],
                 ["Updates and logs", "You restart the scripts", "A repeatable way to deploy a new version, and logs someone watches."]],
                [0.19, 0.25, 0.56])]
    s += [Spacer(1, 4), callout("<b>Several users:</b> every report has its own ID and its own data, so two people working at the same time do not mix up. What is missing is ownership: "
                                "there is no user concept yet, so everyone sees every report. Adding an owner to each report is small work and is best done together with the company login.", "warn")]
    s += [Spacer(1, 8), H("Option A: one virtual machine", H2)]
    s += [KeepTogether([d_vm(), P("Figure 3: Option A. The same three services on one Linux VM with Docker, behind one web address.", CAP)])]
    s += bullets(["<b>How:</b> Linux VM, Docker, the existing docker-compose file, a reverse proxy for HTTPS. Only the proxy is reachable from outside; backend and agents stay internal.",
                  "<b>Good:</b> closest to what already works; no new components; SQLite and files work as they are; cheapest; backup is a disk snapshot.",
                  "<b>Watch:</b> you maintain the VM (updates, certificate renewal, restarts); one machine means no failover; the company may restrict VMs or public addresses.",
                  "<b>Code changes:</b> none for function; set the front end's backend address and the allowed origin; use managed identity instead of the browser sign-in."])
    s += [PageBreak()]

    s += [H("Option B: Azure App Service", H2)]
    s += [KeepTogether([d_appservice(), P("Figure 4: Option B. Three web apps in one App Service plan, with a mounted file share for the data.", CAP)])]
    s += bullets(["<b>How:</b> one web app per service (front end as a static site, backend and agents as containers). Azure handles certificate, restarts and updates. "
                  "Azure's built-in login (Easy Auth) can be switched on for the whole app: a quick way to add the company login later.",
                  "<b>Good:</b> no VM to maintain; HTTPS and deployment slots included; the company may already use App Service.",
                  "<b>Watch:</b> the backend needs durable storage. A mounted Azure Files share works, but SQLite on a network share is slower and can corrupt if the app stops mid-write. "
                  "Acceptable for a POC with one or two users and regular backups; the reason to move to PostgreSQL soon after.",
                  "<b>Code changes:</b> as in A. Keep one backend instance."])
    s += [Spacer(1, 2), H("Option C: Container Apps with PostgreSQL and Blob Storage", H2)]
    s += [KeepTogether([d_containers(), P("Figure 5: Option C. The production shape. The agents service is internal only.", CAP)])]
    s += bullets(["<b>How:</b> each service is a container app; data in Azure Database for PostgreSQL; files in Blob Storage; a gateway gives the address, HTTPS and a firewall; secrets in Key Vault; logs in Log Analytics.",
                  "<b>Good:</b> survives restarts and redeploys by design; can scale and be monitored; the pattern IT security and operations know.",
                  "<b>Watch:</b> the most work and the most to run; more cost and approvals. Not needed to prove the concept.",
                  "<b>Code changes:</b> PostgreSQL driver and a test run (the database address is already a setting); a Blob Storage adapter (the file layer is already a small interface). One backend replica until jobs move out of the process."])
    s += [PageBreak()]

    # ---- comparison
    s += [H("Comparison")]
    s += [table([["", "A  VM", "B  App Service", "C  Container Apps + DB + Blob"],
                 ["Effort to get it online*", "Lowest", "Low", "High"],
                 ["Code changes", "None for function", "None for function", "PostgreSQL test, Blob adapter"],
                 ["Data safety", "Disk + snapshot", "File share + backup (SQLite is weak here)", "Managed database and storage with backup"],
                 ["Operations", "You patch and watch the VM", "Azure runs the platform", "Azure runs the platform; more parts to watch"],
                 ["Running cost", "Lowest", "Low to medium", "Medium to high"],
                 ["Add company login", "In the proxy or the backend", "Easy Auth switch or the backend", "At the gateway or in the backend"],
                 ["Growth path", "Move to C later", "Move to C later", "Already there"],
                 ["Good for", "Proving the concept quickly", "POC when IT prefers managed platforms", "Production with many users"]],
                [0.22, 0.22, 0.26, 0.30])]
    s += [P("* Effort and cost words are relative, from my own estimate of this code base. They have to be checked with the Azure platform team: the subscription, network rules and approval path decide the real timeline.", SMALL)]
    s += [Spacer(1, 6), H("Suggested path", H2)]
    s += bullets(["<b>Now:</b> Option A, or Option B if IT prefers a managed platform. Use one backend instance, keep the data on a persistent disk, back it up daily.",
                  "<b>Before real users:</b> add the company login and an owner on each report (section 6).",
                  "<b>When usage grows or IT requires it:</b> Option C. Do the PostgreSQL and Blob code changes then, not before."])
    s += [Spacer(1, 6), H("Questions for the team", H2)]
    s += bullets(["Which Azure subscription and network may this run in? Is a VM or a public address allowed, or must it be internal only?",
                  "Which hosting platform does the platform team already run and support (VM, App Service, Container Apps)?",
                  "Who looks after it after the POC (updates, backup, alerts)?",
                  "How many users in the first months, and must they see only their own reports?",
                  "What does Cloud IDP offer: OpenID Connect or SAML? Who registers the app, and which role names will be sent?"])
    s += [Spacer(1, 6), H("Glossary", H2)]
    s += [table([["Term", "Meaning"],
                 ["Entra ID", "Microsoft's sign-in service for Azure (formerly Azure Active Directory)."],
                 ["Managed identity", "An identity Azure gives to a service, so it can use other Azure services without a password or key."],
                 ["Reverse proxy", "A front door server that provides HTTPS and sends each request to the right service."],
                 ["Container / Docker", "A package that holds a service with everything it needs, so it runs the same everywhere."],
                 ["PostgreSQL / Blob Storage", "Managed database / managed file storage in Azure."],
                 ["OAuth / OIDC / SAML", "Standards for signing in with a company login; OIDC is the one built on OAuth that tells the app who the user is."]],
                [0.24, 0.76])]
    s += [PageBreak()]

    # ---- sign-in
    s += [H("6  Sign-in with the company login (Cloud IDP)")]
    s += [P("Nothing is built for this yet; it is not needed for the first test. This is how it would fit.")]
    s += [P("<b>OAuth and OpenID Connect in plain words.</b> The app never sees the user's password. It sends the user to the company login (Cloud IDP). After the user signs in there, "
            "Cloud IDP sends the user back with a signed token. OAuth 2.0 is the standard way of passing such a token; OpenID Connect (OIDC) is the part of it that says who the user is. "
            "The token also carries \"claims\", for example the user's name and roles. Most company logins work like this, but some use an older standard called SAML. "
            "Which one Cloud IDP uses is the first thing to ask.")]
    s += [KeepTogether([d_signin(), P("Figure 6: sign-in flow. The user logs in at Cloud IDP, never in the app.", CAP)])]
    s += [H("What is needed and what changes", H2)]
    s += bullets(["<b>From the Cloud IDP team:</b> register the app (client id, allowed return addresses), the standard used (OIDC or SAML), the names of the role claims, and the test users.",
                  "<b>In the app:</b> the front end sends the user to log in; the backend accepts only requests with a valid token and reads the user and roles from it.",
                  "<b>Ownership:</b> each report gets an owner. The report list then shows only the user's own reports; a role such as admin or committee secretary may see more.",
                  "<b>Alternative:</b> App Service and Container Apps can do the login for the whole app without code (Easy Auth), using an OIDC provider. The backend then reads the user from a header. "
                  "Quick to add; the roles still have to be mapped in the app.",
                  "<b>Two different sign-ins:</b> the user signs in with Cloud IDP. The app itself signs in to Azure Foundry with its managed identity. They do not depend on each other."])
    s += [Spacer(1, 6), H("7  Agent frameworks (LangGraph, Foundry agents): outlook", H1)]
    s += [P("The current agents are single-purpose model calls that the backend runs in a fixed order with the author's checkpoints in between: a workflow, not a set of agents deciding by themselves what to do. "
            "That is why the current structure (one agents service, one backend that orchestrates) is a good fit.")]
    s += [table([["", "What it is", "When it would help here"],
                 ["Current setup", "Own small runner: each agent has instructions, an answer format and a model size", "Works and is tested. Keep it for the POC."],
                 ["LangGraph (or similar library)", "Code library to describe a workflow as a graph, with saved state and pauses for people", "If the workflow becomes complex (loops, branches) and the current orchestration code gets hard to maintain."],
                 ["Foundry Agent Service", "Azure's managed place to host and monitor agents", "If the organisation requires agents to run there for governance, or other COE apps should reuse the same agents."]],
                [0.2, 0.38, 0.42])]
    s += [P("If one is adopted later, move one agent first (the analysis agent is the best candidate) and keep the backend as the orchestrator that calls each agent. No change is needed for hosting options A to C.", SMALL)]
    return s


def on_page(canv, doc):
    canv.saveState()
    canv.setFont("Helvetica", 7.5)
    canv.setFillColor(GREY)
    canv.drawString(18 * mm, 10 * mm, "COE4 Committee Report Assistant - architecture and hosting options")
    canv.drawRightString(A4[0] - 18 * mm, 10 * mm, f"Page {doc.page}")
    canv.setStrokeColor(LINE); canv.setLineWidth(0.4); canv.line(18 * mm, 14 * mm, A4[0] - 18 * mm, 14 * mm)
    canv.restoreState()


def main():
    doc = BaseDocTemplate(str(OUT), pagesize=A4, leftMargin=18 * mm, rightMargin=18 * mm, topMargin=16 * mm, bottomMargin=19 * mm,
                          title="COE4 Committee Report Assistant: architecture and hosting options", author="COE4 team")
    doc.addPageTemplates([PageTemplate(id="p", frames=[Frame(doc.leftMargin, doc.bottomMargin, doc.width, doc.height, id="f", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)], onPage=on_page)])
    doc.build(build())
    print("written", OUT)


if __name__ == "__main__":
    main()
