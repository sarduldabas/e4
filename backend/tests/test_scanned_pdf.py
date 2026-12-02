"""Scanned PDFs: the vision model reads them like OCR, names the figures on them, and the figures are cut out of the page at full resolution (never the whole page)."""
import io
from types import SimpleNamespace

from PIL import Image, ImageDraw, ImageFont

from app.core.ingest import Options, parse_bytes
from app.services.ingest import resolve_vision


def _scan() -> bytes:
    font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34)
    pages = []
    for with_chart in (False, True):
        im = Image.new("RGB", (1240, 1754), "white")
        d = ImageDraw.Draw(im)
        d.text((120, 120), "Beschlussvorlage Lieferantenstrategie", fill="black", font=font)
        d.text((120, 190), "Kosten: 4,2 Mio EUR (2027)", fill="black", font=font)
        if with_chart:
            for i, h in enumerate([200, 320, 260, 400]):
                d.rectangle((200 + i * 220, 1400 - h, 360 + i * 220, 1400), fill=(40, 80, 160))
            d.text((200, 1430), "Abbildung 1: Umsatz je Quartal", fill="black", font=font)
        pages.append(im)
    out = io.BytesIO()
    pages[0].save(out, "PDF", save_all=True, append_images=pages[1:], resolution=150)
    return out.getvalue()


class FakeRunner:
    def run_env(self, agent, payload, report_id=None):
        assert agent == "document-reader"
        pages = []
        for pg in payload["pages"]:
            fig = []
            if pg["key"] == "p2":  # the chart sits in the lower part of page 2
                fig = [{"kind": "chart", "x0": 0.1, "y0": 0.5, "x1": 0.9, "y1": 0.9, "caption": "Umsatz je Quartal", "description": "Säulen Q1-Q4", "informative": True}]
            pages.append({"key": pg["key"], "text": f"gelesener Text {pg['locator']}", "legibility": 0.9, "figures": fig})
        return {"mode": "model", "output": {"pages": pages}}


def test_scanned_pages_are_read_by_vision_and_figures_are_cut_out_not_whole_pages():
    data = _scan()
    p = parse_bytes("scan.pdf", data, Options())
    assert [v.reason for v in p.vision] == ["scanned", "scanned"]
    assert [v.page for v in p.vision] == [1, 2]
    assert p.images == []  # a scan is no figure: nothing is cut out by code
    ctx = SimpleNamespace(runner=FakeRunner(), settings=SimpleNamespace(parallel_calls=2))
    info = resolve_vision(ctx, "r1", p, "scan.pdf", "de", raw=data)
    assert info["figures"] == 1 and not info["unread"]
    assert any("gelesener Text S. 1" in c.text for c in p.chunks) and any("Abbildung" in c.text and "Säulen" in c.text for c in p.chunks)
    assert len(p.images) == 1
    im = p.images[0]
    assert im.width >= 1100 and im.caption == "Umsatz je Quartal" and im.height < im.width  # readable size, the region and not the page


def test_pictures_that_are_whole_pages_or_too_small_stay_off_the_slides_but_their_information_is_kept():
    from app.services.assets import usable_on_slide

    def A(**k):
        base = dict(kind="image", treatment="use", legibility=0.8, role="diagram", width=1400, height=800, origin="crop")
        return SimpleNamespace(**{**base, **k})

    assert usable_on_slide(A())
    assert not usable_on_slide(A(width=300, height=200))  # too few pixels at slide width
    assert not usable_on_slide(A(role="screenshot", origin="document", width=1309, height=1852))  # a page screenshot
    assert not usable_on_slide(A(legibility=0.3))
    assert not usable_on_slide(A(treatment="discard"))
