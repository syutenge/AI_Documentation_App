"""Turn a finished Markdown document into DOCX (pandoc + house style) and PDF (Word, else LibreOffice)."""

import hashlib
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pypandoc
from docx import Document

from core.errors import ExportError

logger = logging.getLogger("grimoire.export")

ASSETS_DIR = Path(__file__).resolve().parents[2] / "assets"
REFERENCE_DOCX = ASSETS_DIR / "reference.docx"

# Word's code for "save as PDF".
WORD_PDF_FORMAT = 17
# Converting is memory-hungry, so only one conversion runs at a time.
_CONVERT_LOCK = threading.Lock()
LIBREOFFICE_TIMEOUT_SECONDS = 120
LIBREOFFICE_PATHS = [
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
]
MAX_SLUG_LENGTH = 40


@dataclass(frozen=True)
class DocumentProperties:
    """Metadata written into the Word file (File > Info in Word)."""

    title: str
    author: str
    organisation: str
    topic: str
    template_name: str
    version_no: int
    language: str
    created: datetime


def slugify(text: str, max_length: int = MAX_SLUG_LENGTH) -> str:
    """Make a safe ASCII file-name part: 'Q1 Budget (Draft)!' -> 'Q1_Budget_Draft'."""
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^A-Za-z0-9]+", "_", ascii_text).strip("_")
    return slug[:max_length].rstrip("_") or "document"


def export_basename(template_id: str, title: str, version_no: int, when: datetime) -> str:
    """File name without extension, e.g. 'formal_letter_Complaint_Office_Chairs_v2_20261216'."""
    return f"{template_id}_{slugify(title)}_v{version_no}_{when:%Y%m%d}"


def download_name(title: str, version_no: int, when: datetime, extension: str) -> str:
    """The friendlier name the browser saves the file as (may contain Chinese or Tamil)."""
    clean = re.sub(r'[\\/:*?"<>|\r\n]+', " ", title)
    clean = re.sub(r"\s+", " ", clean).strip() or "Document"
    return f"{clean} v{version_no} {when:%Y-%m-%d}.{extension}"


def sha256_of(path: Path) -> str:
    """Fingerprint of a file, stored so later tampering can be detected."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def render_docx(markdown: str, output: Path, properties: DocumentProperties) -> None:
    """Convert Markdown to a styled Word document and fill in its document properties."""
    if not REFERENCE_DOCX.exists():
        raise ExportError("The Word style file is missing. Run: python -m scripts.build_assets",
                          detail=str(REFERENCE_DOCX))
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        pypandoc.convert_text(
            markdown, "docx", format="gfm", outputfile=str(output),
            extra_args=[f"--reference-doc={REFERENCE_DOCX}"],
        )
    except (RuntimeError, OSError) as error:
        raise ExportError("Could not create the Word document.", detail=str(error)) from error

    document = Document(str(output))
    core = document.core_properties
    core.title = properties.title
    core.author = properties.author
    core.last_modified_by = properties.author
    core.subject = properties.topic
    core.category = properties.template_name
    core.keywords = f"{properties.organisation}; {properties.template_name}; {properties.language}"
    core.version = f"v{properties.version_no}"
    core.revision = properties.version_no
    core.comments = f"Finalized in Grimoire as version {properties.version_no}."
    core.created = core.modified = properties.created.replace(tzinfo=None)
    document.save(str(output))


def _pdf_with_word(docx: Path, pdf: Path) -> None:
    """Convert with a private, hidden Word instance (never touches Word windows the user has open)."""
    import pythoncom  # Windows only; imported here so the module loads on other systems.
    import win32com.client

    pythoncom.CoInitialize()  # Needed because this runs in a worker thread.
    word = None
    try:
        word = win32com.client.DispatchEx("Word.Application")  # DispatchEx = a new, separate Word process.
        word.Visible = False
        word.DisplayAlerts = 0
        document = word.Documents.Open(str(docx.resolve()), ReadOnly=True, AddToRecentFiles=False)
        try:
            document.SaveAs(str(pdf.resolve()), FileFormat=WORD_PDF_FORMAT)
        finally:
            document.Close(0)
    finally:
        if word is not None:
            word.Quit()
        pythoncom.CoUninitialize()


def _find_libreoffice() -> str | None:
    """Return the LibreOffice program path, or None if it is not installed."""
    found = shutil.which("soffice") or shutil.which("libreoffice")
    return found or next((p for p in LIBREOFFICE_PATHS if Path(p).exists()), None)


def _pdf_with_libreoffice(soffice: str, docx: Path, pdf: Path) -> None:
    """Convert with LibreOffice in headless mode."""
    with tempfile.TemporaryDirectory() as out_dir:
        subprocess.run(
            [soffice, "--headless", "--convert-to", "pdf", "--outdir", out_dir, str(docx)],
            check=True, capture_output=True, timeout=LIBREOFFICE_TIMEOUT_SECONDS,
        )
        shutil.move(str(Path(out_dir) / f"{docx.stem}.pdf"), str(pdf))


def render_pdf(docx: Path, pdf: Path) -> None:
    """Make a PDF from the DOCX with Microsoft Word, falling back to LibreOffice; raise ExportError if neither works."""
    with _CONVERT_LOCK:
        failures: list[str] = []
        if sys.platform == "win32":
            try:
                _pdf_with_word(docx, pdf)
                if pdf.exists():
                    return
            except Exception as error:  # Word missing, licence prompt, COM error, ...
                failures.append(f"Word: {error!r}")
        soffice = _find_libreoffice()
        if soffice:
            try:
                _pdf_with_libreoffice(soffice, docx, pdf)
                if pdf.exists():
                    return
            except (subprocess.SubprocessError, OSError) as error:
                failures.append(f"LibreOffice: {error!r}")
        logger.warning("PDF conversion failed: %s", failures or "no converter installed")
        raise ExportError(
            "The PDF could not be created (it needs Microsoft Word or LibreOffice). The Word file was saved.",
            detail="; ".join(failures),
        )
