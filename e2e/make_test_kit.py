"""Two files for testing by hand:
  1. Vorlage_TESTKIT.pptx    an empty 5-slide template that is easy to recognise (magenta / yellow, serif font, badge, footer "VORLAGE TESTKIT 7731")
  2. Material_Ladeinfrastruktur.pdf   a 6-page PDF with text, a table, three charts (bar, line, donut) and two pictures, all with consistent dummy numbers
Run:  python e2e/make_test_kit.py <folder>
"""
from __future__ import annotations

import io
import re
import sys
from pathlib import Path

MAGENTA, YELLOW, DARK = (200, 20, 120), (255, 200, 0), (45, 20, 60)


def _png(draw_fn, size) -> bytes:
    from PIL import Image, ImageDraw
    im = Image.new("RGB", size, "white")
    draw_fn(ImageDraw.Draw(im), size)
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def _cover_art(d, s):
    w, h = s
    d.rectangle([0, 0, w, h], fill=MAGENTA)
    for i in range(-h, w, 60):
        d.polygon([(i, h), (i + 30, h), (i + 30 + h, 0), (i + h, 0)], fill=YELLOW)
    d.rectangle([w * 0.18, h * 0.32, w * 0.82, h * 0.68], fill=DARK)
    d.text((w * 0.22, h * 0.45), "TEMPLATE COVER ART  7731", fill="white")


def _badge(d, s):
    w, h = s
    d.rectangle([0, 0, w, h], fill=YELLOW)
    d.rectangle([4, 4, w - 5, h - 5], outline=DARK, width=3)
    d.text((12, h // 2 - 5), "SAMPLE TEMPLATE", fill=DARK)


def make_template() -> bytes:
    """Empty template: only titles and instructions. Nothing in it is a real report."""
    from pptx import Presentation
    from pptx.dml.color import RGBColor
    from pptx.enum.shapes import MSO_SHAPE
    from pptx.util import Emu, Inches, Pt

    prs = Presentation()
    prs.slide_width, prs.slide_height = Emu(12192000), Emu(6858000)
    # a 16:9 template: the standard layouts are 4:3, so stretch their placeholders to the wider slide
    k = 12192000 / 9144000
    todo = []
    for holder in [prs.slide_masters[0]] + list(prs.slide_layouts):
        for sh in holder.shapes:
            if sh._element.xpath("./p:spPr/a:xfrm"):  # only shapes with a position of their own (the others inherit the master's)
                todo.append((sh, sh.left, sh.top, sh.width, sh.height))
    for sh, l, t, w, h in todo:
        sh.left, sh.top, sh.width, sh.height = int(l * k), t, int(w * k), h
    for holder in [prs.slide_masters[0]] + list(prs.slide_layouts):  # titles stop before the badge in the top right corner
        for sh in holder.shapes:
            if sh.is_placeholder and sh.placeholder_format.type == 1 and sh.left is not None and sh.left + sh.width > 9700000 and sh.left < 5000000:
                sh.width = 9700000 - sh.left
    # theme: magenta / yellow colours and a serif font, so a deck made from it cannot be mistaken for the default look
    from pptx.opc.constants import RELATIONSHIP_TYPE as RT
    master = prs.slide_masters[0]
    th = master.part.part_related_by(RT.THEME)
    xml = th.blob.decode("utf-8")
    for key, col in (("accent1", "C81478"), ("accent2", "FFC800"), ("accent3", "2D143C"), ("accent4", "7A1FA2"), ("accent5", "FF7A00"), ("accent6", "5B6670"), ("dk2", "2D143C")):
        xml = re.sub(rf"(<a:{key}>\s*)<a:srgbClr val=\"[0-9A-Fa-f]{{6}}\"", rf'\1<a:srgbClr val="{col}"', xml)
    xml = re.sub(r"(<a:majorFont>\s*<a:latin typeface=\")[^\"]*", r"\1Georgia", xml)
    xml = re.sub(r"(<a:minorFont>\s*<a:latin typeface=\")[^\"]*", r"\1Georgia", xml)
    th._blob = xml.encode("utf-8")

    def label(sl, text, x, y, w, h, size=12, color=DARK, bold=False):
        tb = sl.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
        tb.text_frame.text = text
        r = tb.text_frame.paragraphs[0].runs[0]
        r.font.size, r.font.bold, r.font.color.rgb = Pt(size), bold, RGBColor(*color)

    cover = prs.slides.add_slide(prs.slide_layouts[0])
    cover.shapes.title.text = "[Titel des Berichts]"
    cover.placeholders[1].text = "[Gremium · Datum · Version]"
    for ph in (cover.shapes.title, cover.placeholders[1]):  # keep the texts clear of the picture on the right
        l, t, w, h = ph.left, ph.top, ph.width, ph.height
        ph.left, ph.top, ph.width, ph.height = Inches(0.5), t, Inches(6.4), h
    cover.shapes.add_picture(io.BytesIO(_png(_cover_art, (900, 520))), Inches(7.2), Inches(1.0), Inches(5.6), Inches(3.2))
    label(cover, "VORLAGE TESTKIT 7731 - nur zum Testen", 0.5, 6.9, 6, 0.4, 14, MAGENTA, True)

    slides = [("Management Summary", ["[Antwort in einem Satz]", "[Die 3 wichtigsten Kennzahlen]", "[Was soll das Gremium entscheiden?]"]),
              ("Hintergrund und Ziel", ["[Ausgangslage in 3 Sätzen beschreiben]", "[Ziel und Umfang nennen]"]),
              ("Optionen und Kosten", ["[Optionen im Vergleich darstellen: Tabelle mit Kosten je Option]", "[Entwicklung der Kosten als Diagramm zeigen]"]),
              ("Empfehlung und Beschlussvorschlag", ["[Beschlussvorschlag formulieren]", "[Nächste Schritte mit Terminen]"])]
    for title, lines in slides:
        sl = prs.slides.add_slide(prs.slide_layouts[1])
        sl.shapes.title.text = title
        sl.placeholders[1].text = "\n".join(lines)
        band = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, 0, prs.slide_width, Inches(0.28))
        band.fill.solid()
        band.fill.fore_color.rgb = RGBColor(*MAGENTA)
        band.line.fill.background()
        sl.shapes.add_picture(io.BytesIO(_png(_badge, (260, 60))), Inches(10.9), Inches(0.4), Inches(2.1), Inches(0.5))
        label(sl, "VORLAGE TESTKIT 7731 - nur zum Testen", 0.5, 7.0, 6, 0.35, 11, MAGENTA, True)
        stripe = sl.shapes.add_shape(MSO_SHAPE.RECTANGLE, 0, Inches(7.4), prs.slide_width, Inches(0.1))
        stripe.fill.solid()
        stripe.fill.fore_color.rgb = RGBColor(*YELLOW)
        stripe.line.fill.background()
    out = io.BytesIO()
    prs.save(out)
    return out.getvalue()


# ------------------------------------------------------------------------------------------------ PDF
OPT = {"A: Eigenbau": 14.2, "B: Betreibermodell": 9.8, "C: Hybrid": 11.5}  # Mio. EUR over 5 years
LOAD = {2024: 3.1, 2025: 4.6, 2026: 6.8, 2027: 9.4, 2028: 12.0, 2029: 14.1, 2030: 15.9}  # MWh per day, forecast
MIX = {"Eigenstrom (PV)": 38, "Netzstrom (Ökostrom)": 52, "Netzstrom (Standard)": 10}


def _chart_bar() -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(6, 3.4), dpi=150)
    b = ax.bar(list(OPT), list(OPT.values()), color=["#2D7FA6", "#008075", "#CD7F0A"])
    ax.bar_label(b, fmt="%.1f", padding=2)
    ax.set_ylabel("Mio. EUR (5 Jahre)")
    ax.set_title("Gesamtkosten je Option über 5 Jahre")
    ax.spines[["top", "right"]].set_visible(False)
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def _chart_line() -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(6, 3.4), dpi=150)
    ax.plot(list(LOAD), list(LOAD.values()), marker="o", color="#008075")
    for x, y in LOAD.items():
        ax.annotate(f"{y:g}", (x, y), textcoords="offset points", xytext=(0, 7), ha="center", fontsize=8)
    ax.set_ylabel("MWh pro Tag")
    ax.set_title("Prognose Ladebedarf der Werksflotte 2024 bis 2030")
    ax.spines[["top", "right"]].set_visible(False)
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def _chart_donut() -> bytes:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(5, 3.4), dpi=150)
    ax.pie(list(MIX.values()), labels=[f"{k} {v} %" for k, v in MIX.items()], colors=["#CD7F0A", "#008075", "#7A8084"], wedgeprops={"width": 0.45}, startangle=90, textprops={"fontsize": 8})
    ax.set_title("Geplanter Strommix 2028")
    buf = io.BytesIO()
    fig.tight_layout()
    fig.savefig(buf, format="png")
    plt.close(fig)
    return buf.getvalue()


def _site_plan(d, s):
    w, h = s
    d.rectangle([0, 0, w, h], fill=(236, 240, 238))
    d.rectangle([40, 40, w - 40, h - 40], outline=(60, 80, 80), width=4)
    for i, (x, y, ww, hh, name) in enumerate([(70, 70, 250, 140, "Halle 1"), (360, 70, 220, 140, "Halle 2"), (70, 260, 180, 120, "Logistik"), (300, 280, 280, 90, "Ladepark Nord (60 Punkte)")]):
        d.rectangle([x, y, x + ww, y + hh], fill=(200, 215, 210) if i < 3 else (0, 128, 117), outline=(60, 80, 80), width=2)
        d.text((x + 10, y + 10), name, fill="black" if i < 3 else "white")
    d.text((50, h - 30), "Lageplan Werk (Skizze)", fill=(60, 80, 80))


def _charger(d, s):
    w, h = s
    for y in range(h):
        d.line([(0, y), (w, y)], fill=(180 - y // 4, 210 - y // 5, 230 - y // 6))
    d.rectangle([0, h * 0.72, w, h], fill=(90, 95, 100))
    d.rectangle([w * 0.38, h * 0.22, w * 0.52, h * 0.78], fill=(235, 235, 235), outline=(60, 60, 60), width=3)
    d.rectangle([w * 0.41, h * 0.30, w * 0.49, h * 0.42], fill=(0, 128, 117))
    d.line([(w * 0.52, h * 0.5), (w * 0.68, h * 0.62)], fill=(30, 30, 30), width=6)
    d.rounded_rectangle([w * 0.62, h * 0.52, w * 0.9, h * 0.74], radius=20, fill=(200, 30, 40))
    d.text((12, 12), "Schnellladestation (Illustration)", fill="white")


def make_pdf() -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import cm
    from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontName="Helvetica-Bold", fontSize=17, textColor=colors.HexColor("#002733"), spaceAfter=8)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontName="Helvetica-Bold", fontSize=12.5, textColor=colors.HexColor("#006058"), spaceBefore=8, spaceAfter=4)
    body = ParagraphStyle("b", parent=ss["BodyText"], fontName="Helvetica", fontSize=10.5, leading=14.5)
    cap = ParagraphStyle("c", parent=body, fontSize=9, textColor=colors.HexColor("#4D6870"), spaceAfter=10)

    def img(data, w_cm):
        from PIL import Image as PI
        iw, ih = PI.open(io.BytesIO(data)).size
        return Image(io.BytesIO(data), width=w_cm * cm, height=w_cm * cm * ih / iw)

    def p(t, st=body): return Paragraph(t, st)

    f = []
    f += [p("Ladeinfrastruktur für die Werksflotte", h1), p("Machbarkeitsstudie und Kostenvergleich · Stand 15.10.2026 · Dummy-Daten zum Testen", cap),
          p("1. Ausgangslage", h2),
          p("Das Werk betreibt heute 85 Elektrofahrzeuge im Werksverkehr (Shuttle, Logistik, Service). Bis 2030 soll die Flotte auf 310 Fahrzeuge wachsen. "
            "Die vorhandenen 24 Ladepunkte (22 kW) reichen für den heutigen Bedarf von 3,1 MWh pro Tag knapp aus; bei 15,9 MWh pro Tag im Jahr 2030 fehlen rund 60 Schnellladepunkte."),
          p("Der Netzanschluss des Werks erlaubt zusätzlich 2,4 MW ohne Netzausbau. Ein weiterer Ausbau würde nach Angabe des Netzbetreibers 18 Monate dauern."),
          p("2. Zielbild", h2),
          p("Ab Q3 2027 stehen mindestens 60 Ladepunkte mit 150 kW bereit (Ladepark Nord). Der Anteil von Eigenstrom aus Photovoltaik soll 2028 bei 38 Prozent liegen, der Rest ist Ökostrom aus dem Netz."),
          Spacer(1, 6), img(_site_plan_png(), 13), p("Abbildung 1: Lageplan des Werks mit dem geplanten Ladepark Nord (Skizze).", cap), PageBreak()]
    f += [p("3. Entwicklung des Ladebedarfs", h1),
          p("Der Ladebedarf wächst von 3,1 MWh pro Tag (2024) auf 15,9 MWh pro Tag (2030). Der stärkste Zuwachs liegt zwischen 2026 und 2028 (+5,2 MWh), weil in dieser Zeit die Logistikflotte umgestellt wird."),
          img(_chart_line(), 14), p("Abbildung 2: Prognose Ladebedarf der Werksflotte in MWh pro Tag, 2024 bis 2030.", cap),
          p("Die Prognose beruht auf dem Fahrzeughochlauf der Fachbereiche und einer mittleren Tagesfahrleistung von 96 km je Fahrzeug."), PageBreak()]
    f += [p("4. Optionen und Kosten", h1),
          p("Drei Optionen wurden verglichen. Die Gesamtkosten umfassen Investition, Betrieb und Wartung über fünf Jahre."),
          Table([["Option", "Invest", "Betrieb", "Gesamt", "Start"],
                 ["A: Eigenbau", "10,4", "3,8", "14,2", "Q4 2027"],
                 ["B: Betreibermodell", "1,2", "8,6", "9,8", "Q2 2027"],
                 ["C: Hybrid", "5,1", "6,4", "11,5", "Q3 2027"]], colWidths=[3.6 * cm, 3.4 * cm, 3.6 * cm, 3.0 * cm, 3.0 * cm],
                style=TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#002733")), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                                  ("FONTSIZE", (0, 0), (-1, -1), 9), ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CACDD2")), ("ALIGN", (1, 1), (-1, -1), "RIGHT")])),
          p("Tabelle 1: Kostenvergleich der Optionen über fünf Jahre (alle Werte in Mio. EUR; Invest = Investition, Betrieb = Betrieb über fünf Jahre, Gesamt = Summe).", cap),
          img(_chart_bar(), 12.5), p("Abbildung 3: Gesamtkosten je Option über 5 Jahre in Mio. EUR.", cap),
          p("Option B ist mit 9,8 Mio. EUR die günstigste und die schnellste Variante, bindet aber das Werk fünf Jahre an einen Betreiber. Option A ist um 4,4 Mio. EUR (45 Prozent) teurer als B."), PageBreak()]
    f += [p("5. Energie und Betrieb", h1),
          p("Für 2028 ist ein Mix aus 38 Prozent Eigenstrom, 52 Prozent Ökostrom und 10 Prozent Standardstrom vorgesehen. Die Photovoltaikanlage auf den Hallendächern liefert 4,1 GWh pro Jahr."),
          img(_chart_donut(), 11), p("Abbildung 4: Geplanter Strommix 2028 in Prozent.", cap),
          img(_charger_png(), 11), p("Abbildung 5: Schnellladestation 150 kW, wie sie im Ladepark Nord vorgesehen ist (Illustration).", cap), PageBreak()]
    f += [p("6. Risiken und Empfehlung", h1),
          p("<b>Risiken:</b> (1) Lieferzeit der Ladeinfrastruktur 9 bis 12 Monate. (2) Der Netzanschluss reicht ab 2028 nicht mehr; ein Ausbau kostet 1,6 Mio. EUR. (3) Bei Option B ist die Vertragsbindung von 5 Jahren schwer zu ändern."),
          p("<b>Empfehlung:</b> Option C (Hybrid) mit 11,5 Mio. EUR. Sie ist 2,7 Mio. EUR günstiger als Option A, geht im dritten Quartal 2027 in Betrieb und lässt dem Werk die Kontrolle über 60 Prozent der Ladepunkte."),
          p("<b>Nächste Schritte:</b> Freigabe durch das Gremium im November 2026, Ausschreibung bis Januar 2027, Baubeginn März 2027.")]
    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=2.2 * cm, rightMargin=2.2 * cm, topMargin=2 * cm, bottomMargin=2 * cm, title="Ladeinfrastruktur für die Werksflotte", author="Dummy").build(f)
    return buf.getvalue()


def _site_plan_png(): return _png(_site_plan, (640, 420))
def _charger_png(): return _png(_charger, (640, 400))


if __name__ == "__main__":
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "sample-data/test-kit")
    out.mkdir(parents=True, exist_ok=True)
    (out / "Vorlage_TESTKIT.pptx").write_bytes(make_template())
    (out / "Material_Ladeinfrastruktur.pdf").write_bytes(make_pdf())
    print("written to", out)
