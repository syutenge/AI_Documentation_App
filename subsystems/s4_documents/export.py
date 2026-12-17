"""Turn a finished Markdown document into DOCX (pandoc + house style) and PDF (Word, else LibreOffice)."""

import hashlib
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import pypandoc
from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor

from core.errors import ExportError

logger = logging.getLogger("grimoire.export")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
ASSETS_DIR = PROJECT_ROOT / "assets"
REFERENCE_DOCX = ASSETS_DIR / "reference.docx"
DEFAULT_LOGO = ASSETS_DIR / "logo.png"
HEADER_ALIGNMENTS = {"left": WD_ALIGN_PARAGRAPH.LEFT, "center": WD_ALIGN_PARAGRAPH.CENTER, "right": WD_ALIGN_PARAGRAPH.RIGHT}
HEADER_LOGO_WIDTH_CM = 1.3
BRAND_COLOUR = RGBColor(0x4B, 0x2E, 0x83)  # Matches the heading colour in reference.docx.

# Longest a Word conversion may take before its private Word instance is stopped.
WORD_TIMEOUT_SECONDS = 90
WORD_PID_PREFIX = "WORD_PID"  # Must match subsystems/s4_documents/word_pdf.py.
# Converting is memory-hungry, so only one conversion runs at a time.
_CONVERT_LOCK = threading.Lock()
LIBREOFFICE_TIMEOUT_SECONDS = 120
LIBREOFFICE_PATHS = [
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    "/Applications/LibreOffice.app/Contents/MacOS/soffice",
]
MAX_SLUG_LENGTH = 40
# Pandoc must never read files or fetch URLs named in a document: an image path such as
# C:/somewhere/file.png would otherwise be copied into the exported DOCX. --sandbox forbids that.
PANDOC_SAFETY_ARGS = ["--sandbox"]


@dataclass(frozen=True)
class HeaderBranding:
    """What goes in the page header of every exported document."""

    organisation: str
    tagline: str = ""
    logo: Path = DEFAULT_LOGO
    alignment: str = "left"  # left, center or right
    layout: str = "beside"  # beside, above (logo over the name), logo_only, text_only or none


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


def apply_header(document, branding: HeaderBranding) -> None:
    """Replace the page header with the organisation's logo, name and tagline, aligned as chosen."""
    for section in document.sections:
        header = section.header
        header.is_linked_to_previous = False
        paragraphs = header.paragraphs
        for extra in paragraphs[1:]:
            extra._element.getparent().remove(extra._element)
        paragraph = paragraphs[0]
        for run in list(paragraph.runs):
            run._element.getparent().remove(run._element)
        paragraph.alignment = HEADER_ALIGNMENTS.get(branding.alignment, WD_ALIGN_PARAGRAPH.LEFT)
        if branding.layout == "none":
            continue  # An empty header: for letterhead paper that already has the company details printed.
        logo = branding.logo if branding.logo.exists() else DEFAULT_LOGO
        show_logo = branding.layout != "text_only" and logo.exists()
        show_text = branding.layout != "logo_only"
        if show_logo:
            paragraph.add_run().add_picture(str(logo), width=Cm(HEADER_LOGO_WIDTH_CM))
        if show_text:
            if show_logo and branding.layout == "above":
                paragraph.add_run().add_break()  # Name on its own line under the logo.
            spacer = "   " if show_logo and branding.layout == "beside" else ""
            name = paragraph.add_run(f"{spacer}{branding.organisation}")
            name.bold, name.font.size, name.font.color.rgb = True, Pt(14), BRAND_COLOUR
            if branding.tagline:
                paragraph.add_run().add_break()
                paragraph.add_run(branding.tagline).font.size = Pt(8)


def render_docx(markdown: str, output: Path, properties: DocumentProperties,
                branding: HeaderBranding | None = None) -> None:
    """Convert Markdown to a styled Word document, set its header and fill in its document properties."""
    if not REFERENCE_DOCX.exists():
        raise ExportError("The Word style file is missing. Run: python -m scripts.build_assets",
                          detail=str(REFERENCE_DOCX))
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        pypandoc.convert_text(
            markdown, "docx", format="gfm", outputfile=str(output),
            extra_args=[f"--reference-doc={REFERENCE_DOCX}", *PANDOC_SAFETY_ARGS],
        )
    except (RuntimeError, OSError) as error:
        raise ExportError("Could not create the Word document.", detail=str(error)) from error

    document = Document(str(output))
    if branding is not None:
        apply_header(document, branding)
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
    """Convert with a private, hidden Word instance in a child process, stopping it if it hangs.

    Word can freeze on a hidden dialog (licence, recovery, safe mode). Running it in a child process
    with a time limit means one stuck Word cannot block every later export, and only that private
    Word instance is ended, never Word windows the user has open.
    """
    started = time.time()
    process = subprocess.Popen(
        [sys.executable, "-m", "subsystems.s4_documents.word_pdf", str(docx), str(pdf)],
        cwd=PROJECT_ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        output, errors = process.communicate(timeout=WORD_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        output, errors = process.communicate()
        if not _end_word(output):  # Stopped before Word reported its id: find it another way.
            _end_new_automation_word(started)
        raise RuntimeError(f"Word did not finish within {WORD_TIMEOUT_SECONDS} seconds and was stopped.")
    if process.returncode != 0:
        _end_word(output)  # Normally Word has quit already; this only cleans up after a crash.
        raise RuntimeError(f"Word conversion failed: {errors.strip()[-300:]}")


def _end_word(output: str) -> bool:
    """End the private Word instance whose process id the child printed; return False if none was printed."""
    for line in output.splitlines():
        if line.startswith(f"{WORD_PID_PREFIX} "):
            pid = line.split()[1]
            if pid.isdigit() and int(pid) > 0:
                subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True, check=False)
                return True
    return False


def _end_new_automation_word(started: float) -> None:
    """End Word instances started by automation (not by a person) since `started`.

    Word opened by a person has no "-Embedding" argument, so the user's own documents are never touched.
    """
    time.sleep(1)  # Let a Word that was still starting appear in the process list.
    query = ("Get-CimInstance Win32_Process -Filter \"Name='WINWORD.EXE'\" | "
             "Select-Object ProcessId, CommandLine, @{n='Started';e={[DateTimeOffset]$_.CreationDate}} | "
             "ForEach-Object { '{0}|{1}|{2}' -f $_.ProcessId, $_.Started.ToUnixTimeSeconds(), $_.CommandLine }")
    try:
        listing = subprocess.run(["powershell.exe", "-NoProfile", "-Command", query], capture_output=True,
                                 text=True, timeout=30, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except (OSError, subprocess.SubprocessError):
        logger.warning("Could not look for a stuck Word process")
        return
    for line in listing.splitlines():
        pid, _, rest = line.partition("|")
        created, _, command = rest.partition("|")
        if pid.isdigit() and created.isdigit() and "-Embedding" in command and int(created) >= int(started) - 1:
            subprocess.run(["taskkill", "/PID", pid, "/F"], capture_output=True, check=False)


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
