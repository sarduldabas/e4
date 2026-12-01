"""A PowerPoint file as pictures (LibreOffice to PDF, then one PNG per slide).

Used to LOOK at a template or a finished deck: the checks after rendering, the vision reading of a template, the exact preview in the app. LibreOffice is not PowerPoint: fonts that
are not installed are replaced and autofit differs a little, so a picture made here is a close view, never the file's truth. Everything here is optional: when LibreOffice or
pdftoppm is missing `available()` is False and the callers go on without pictures.
"""
from __future__ import annotations

import glob
import hashlib
import os
import shutil
import subprocess
import tempfile

TIMEOUT = 150


def available() -> bool:
    return bool(shutil.which("soffice") or shutil.which("libreoffice")) and bool(shutil.which("pdftoppm"))


def to_pdf(data: bytes, suffix: str = ".pptx") -> bytes | None:
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        return None
    with tempfile.TemporaryDirectory(prefix="frr-r-") as d:
        src = os.path.join(d, "in" + suffix)
        with open(src, "wb") as fh:
            fh.write(data)
        profile = os.path.join(tempfile.gettempdir(), "frr-lo-profile")
        try:
            subprocess.run([exe, f"-env:UserInstallation=file://{profile}", "--headless", "--convert-to", "pdf", "--outdir", d, src], check=True, capture_output=True, timeout=TIMEOUT)
        except (subprocess.SubprocessError, OSError):
            return None
        out = os.path.join(d, "in.pdf")
        return open(out, "rb").read() if os.path.exists(out) else None


def pngs(data: bytes, dpi: int = 60, suffix: str = ".pptx") -> list[bytes]:
    """One PNG per slide ([] when pictures cannot be made here)."""
    if not available():
        return []
    pdf = to_pdf(data, suffix)
    if not pdf:
        return []
    with tempfile.TemporaryDirectory(prefix="frr-p-") as d:
        p = os.path.join(d, "x.pdf")
        with open(p, "wb") as fh:
            fh.write(pdf)
        try:
            subprocess.run(["pdftoppm", "-r", str(dpi), "-png", p, os.path.join(d, "s")], check=True, capture_output=True, timeout=TIMEOUT)
        except (subprocess.SubprocessError, OSError):
            return []
        return [open(f, "rb").read() for f in sorted(glob.glob(os.path.join(d, "s-*.png")))]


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
