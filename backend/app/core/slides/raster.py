"""A PowerPoint file as pictures (LibreOffice to PDF, then one PNG per slide).

Used to LOOK at a template or a finished deck: the checks after rendering, the vision reading of a template, the exact preview in the app. LibreOffice is not PowerPoint: fonts that
are not installed are replaced and autofit differs a little, so a picture made here is a close view, never the file's truth. Everything here is optional: when LibreOffice or
no PDF rasteriser is installed `available()` is False and the callers go on without pictures (and say so: see `diagnose()`).
"""
from __future__ import annotations

import hashlib
import io
import os
import platform
import shutil
import subprocess
import tempfile
from pathlib import Path

TIMEOUT = 150

_MAC_SOFFICE = ("/Applications/LibreOffice.app/Contents/MacOS/soffice", os.path.expanduser("~/Applications/LibreOffice.app/Contents/MacOS/soffice"), "/opt/homebrew/bin/soffice", "/usr/local/bin/soffice")
_WIN_SOFFICE = (r"C:\Program Files\LibreOffice\program\soffice.exe", r"C:\Program Files (x86)\LibreOffice\program\soffice.exe")
_MAC_POWERPOINT = "/Applications/Microsoft PowerPoint.app"


def soffice_path() -> str | None:
    """LibreOffice's command line program: SOFFICE_PATH, the PATH, then the places where the installers put it (on a Mac the app is usually NOT on the PATH)."""
    for c in (os.environ.get("SOFFICE_PATH", ""), shutil.which("soffice") or "", shutil.which("libreoffice") or "", *_MAC_SOFFICE, *_WIN_SOFFICE):
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def _powerpoint_ok() -> bool:
    """Microsoft PowerPoint for Mac can draw the file itself (the true view of the newer Office). Used when LibreOffice is missing, or when RENDERER=powerpoint."""
    return platform.system() == "Darwin" and os.path.isdir(_MAC_POWERPOINT) and bool(shutil.which("osascript")) and os.environ.get("RENDERER", "auto") != "libreoffice"


def _pdfium_ok() -> bool:
    try:
        import pypdfium2  # noqa: F401

        return True
    except Exception:  # noqa: BLE001
        return False


def engine() -> str | None:
    """"libreoffice" | "powerpoint" | None. RENDERER=libreoffice|powerpoint|auto (default: LibreOffice if it is installed, else PowerPoint on a Mac)."""
    want = os.environ.get("RENDERER", "auto")
    if want == "powerpoint" and _powerpoint_ok():
        return "powerpoint"
    if soffice_path() and want != "powerpoint":
        return "libreoffice"
    if _powerpoint_ok():
        return "powerpoint"
    return None


def available() -> bool:
    return engine() is not None and (_pdfium_ok() or bool(shutil.which("pdftoppm")))


def _libreoffice_pdf(data: bytes, suffix: str) -> bytes | None:
    exe = soffice_path()
    if not exe:
        return None
    with tempfile.TemporaryDirectory(prefix="frr-r-") as d:
        src = os.path.join(d, "in" + suffix)
        with open(src, "wb") as fh:
            fh.write(data)
        profile = Path(tempfile.gettempdir(), "frr-lo-profile").as_uri()
        try:
            subprocess.run([exe, f"-env:UserInstallation={profile}", "--headless", "--convert-to", "pdf", "--outdir", d, src], check=True, capture_output=True, timeout=TIMEOUT)
        except (subprocess.SubprocessError, OSError):
            return None
        out = os.path.join(d, "in.pdf")
        return open(out, "rb").read() if os.path.exists(out) else None


def _powerpoint_pdf(data: bytes, suffix: str) -> bytes | None:
    """PowerPoint for Mac saves the file as PDF (AppleScript). The files live in PowerPoint's own container folder, which the app may read and write without asking."""
    box = Path.home() / "Library" / "Containers" / "com.microsoft.Powerpoint" / "Data" / "frr-render"
    try:
        box.mkdir(parents=True, exist_ok=True)
        tag = hashlib.sha1(data).hexdigest()[:12]
        src, out = box / f"{tag}{suffix}", box / f"{tag}.pdf"
        src.write_bytes(data)
        out.unlink(missing_ok=True)
        script = (f'tell application "Microsoft PowerPoint"\n open POSIX file "{src}"\n set p to active presentation\n save p in POSIX file "{out}" as save as PDF\n'
                  f' close p saving no\nend tell')
        subprocess.run(["osascript", "-e", script], check=True, capture_output=True, timeout=TIMEOUT)
        pdf = out.read_bytes() if out.exists() else None
    except (subprocess.SubprocessError, OSError):
        return None
    finally:
        for f in (locals().get("src"), locals().get("out")):
            try:
                if f:
                    Path(f).unlink(missing_ok=True)
            except OSError:
                pass
    return pdf


def to_pdf(data: bytes, suffix: str = ".pptx") -> bytes | None:
    e = engine()
    if e == "powerpoint":
        return _powerpoint_pdf(data, suffix) or _libreoffice_pdf(data, suffix)
    return _libreoffice_pdf(data, suffix) if e else None


def pdf_pngs(pdf: bytes, dpi: int = 60) -> list[bytes]:
    """One PNG per page of a PDF: pypdfium2 (no other program needed), else pdftoppm."""
    try:
        import pypdfium2 as pdfium

        doc = pdfium.PdfDocument(pdf)
        out = []
        for i in range(len(doc)):
            page = doc[i]
            buf = io.BytesIO()
            page.render(scale=dpi / 72).to_pil().convert("RGB").save(buf, "PNG")
            out.append(buf.getvalue())
            page.close()
        doc.close()
        return out
    except Exception:  # noqa: BLE001
        pass
    if not shutil.which("pdftoppm"):
        return []
    import glob

    with tempfile.TemporaryDirectory(prefix="frr-p-") as d:
        p = os.path.join(d, "x.pdf")
        with open(p, "wb") as fh:
            fh.write(pdf)
        try:
            subprocess.run(["pdftoppm", "-r", str(dpi), "-png", p, os.path.join(d, "s")], check=True, capture_output=True, timeout=TIMEOUT)
        except (subprocess.SubprocessError, OSError):
            return []
        return [open(f, "rb").read() for f in sorted(glob.glob(os.path.join(d, "s-*.png")))]


def pngs(data: bytes, dpi: int = 60, suffix: str = ".pptx") -> list[bytes]:
    """One PNG per slide ([] when pictures cannot be made here)."""
    if not available():
        return []
    pdf = to_pdf(data, suffix)
    return pdf_pngs(pdf, dpi) if pdf else []


def diagnose() -> dict:
    """What this server can do about pictures of slides, and, if it cannot, exactly what to install. Renders a one-slide file to prove it (not only that a program exists)."""
    mac = platform.system() == "Darwin"
    d = {"platform": platform.system(), "engine": engine(), "libreoffice": soffice_path(), "powerpoint_mac": _powerpoint_ok(), "pypdfium2": _pdfium_ok(), "pdftoppm": shutil.which("pdftoppm"),
         "available": available(), "test_render": None, "fix": []}
    if not d["engine"]:
        d["fix"].append("Install LibreOffice: " + ("brew install --cask libreoffice  (or download it from libreoffice.org; the app is found in /Applications)" if mac else "https://www.libreoffice.org/download (Windows: the installer; Linux: apt install libreoffice-impress)"))
    if not d["pypdfium2"] and not d["pdftoppm"]:
        d["fix"].append("pip install pypdfium2  (in the backend environment)")
    if d["available"]:
        try:
            from pptx import Presentation
            from pptx.util import Inches

            prs = Presentation()
            sl = prs.slides.add_slide(prs.slide_layouts[6])
            sl.shapes.add_textbox(Inches(1), Inches(1), Inches(6), Inches(1)).text_frame.text = "render test"
            buf = io.BytesIO()
            prs.save(buf)
            pics = pngs(buf.getvalue(), 40)
            d["test_render"] = "ok" if pics and len(pics[0]) > 500 else "failed: the program ran but no picture came out"
            if d["test_render"] != "ok":
                d["fix"].append("The renderer is installed but produced nothing: try the file in LibreOffice by hand, close other LibreOffice windows, or set SOFFICE_PATH.")
        except Exception as e:  # noqa: BLE001
            d["test_render"] = f"failed: {e.__class__.__name__}: {str(e)[:120]}"
    return d


def digest(data: bytes) -> str:
    """A fingerprint of what the slides show: the content of the file's parts, not its dates (a deck built again from the same content has the same digest)."""
    import io
    import zipfile

    h = hashlib.sha1()
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            for n in sorted(z.namelist()):
                if not n.startswith(("docProps/", "ppt/embeddings/")):  # dates in the file, and the workbook behind a chart (its numbers are in the chart itself)
                    h.update(n.encode())
                    h.update(z.read(n))
    except zipfile.BadZipFile:
        h.update(data)
    return h.hexdigest()[:16]
