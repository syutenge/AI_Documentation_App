"""Read the text and structure of a sample document (Word, Excel or PDF) an admin uploads to make a template.

Only text and layout are read: headings, paragraphs and tables. Nothing in the file is run (no macros,
formulas are read as their saved values), and a file is checked to be what it claims before it is opened.
"""

import io
import zipfile
from dataclasses import dataclass

from core.errors import ExportError

MAX_SAMPLE_BYTES = 5 * 1024 * 1024
MAX_SAMPLE_CHARS = 12_000  # Enough to show a layout; keeps the AI's memory free for the instructions.
# Word and Excel files are zip archives: refuse ones that would unpack to something huge (a "zip bomb").
MAX_UNZIPPED_BYTES = 60 * 1024 * 1024
MAX_ZIP_ENTRIES = 3000
MAX_PDF_PAGES = 20
MAX_SHEETS, MAX_ROWS_PER_SHEET, MAX_COLUMNS = 5, 200, 30

ZIP_SIGNATURE = b"PK\x03\x04"
PDF_SIGNATURE = b"%PDF-"
OLE_SIGNATURE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # Old .doc / .xls format.


@dataclass(frozen=True)
class SampleText:
    """What was read from a sample: its kind, the text in Markdown form, and whether it was cut short."""

    kind: str  # "Word", "Excel" or "PDF"
    text: str
    truncated: bool


def _check_zip(data: bytes) -> zipfile.ZipFile:
    """Open a Word/Excel file as a zip, refusing broken or oversized archives."""
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as error:
        raise ExportError("This file is damaged or is not a real Word or Excel file.") from error
    entries = archive.infolist()
    if len(entries) > MAX_ZIP_ENTRIES or sum(e.file_size for e in entries) > MAX_UNZIPPED_BYTES:
        raise ExportError("This file is too large to read once unpacked.")
    return archive


def _cell_text(text: str) -> str:
    """One table cell on one line, safe inside a Markdown table."""
    return " ".join(str(text).split()).replace("|", "/")


def _table_markdown(rows: list[list[str]]) -> list[str]:
    """Write rows of cell text as a Markdown table (first row as the header)."""
    rows = [r for r in rows if any(c.strip() for c in r)]
    if not rows:
        return []
    width = max(len(r) for r in rows)
    rows = [r + [""] * (width - len(r)) for r in rows]
    lines = ["| " + " | ".join(rows[0]) + " |", "|" + "---|" * width]
    lines += ["| " + " | ".join(r) + " |" for r in rows[1:]]
    return lines + [""]


def _read_docx(data: bytes) -> str:
    """Headings, paragraphs and tables of a Word file, in document order."""
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    _check_zip(data)
    document = Document(io.BytesIO(data))
    lines: list[str] = []
    for block in document.element.body.iterchildren():
        tag = block.tag.rsplit("}", 1)[-1]
        if tag == "p":
            paragraph = Paragraph(block, document)
            text = paragraph.text.strip()
            if not text:
                continue
            style = (paragraph.style.name if paragraph.style is not None else "").lower()
            if style == "title":
                lines += [f"# {text}", ""]
            elif style.startswith("heading"):
                level = "".join(ch for ch in style if ch.isdigit()) or "1"
                lines += [f"{'#' * min(int(level) + 1, 4)} {text}", ""]
            else:
                lines += [text, ""]
        elif tag == "tbl":
            table = Table(block, document)
            lines += _table_markdown([[_cell_text(cell.text) for cell in row.cells] for row in table.rows])
    return "\n".join(lines)


def _read_xlsx(data: bytes) -> str:
    """Each sheet's filled cells as a table (saved values only; formulas are never calculated or run)."""
    from openpyxl import load_workbook

    _check_zip(data)
    try:
        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception as error:  # noqa: BLE001 - any failure means the workbook cannot be read.
        raise ExportError("This Excel file could not be read.") from error
    lines: list[str] = []
    for sheet in workbook.worksheets[:MAX_SHEETS]:
        rows = []
        for row in sheet.iter_rows(max_row=MAX_ROWS_PER_SHEET, max_col=MAX_COLUMNS, values_only=True):
            cells = [_cell_text("" if value is None else value) for value in row]
            while cells and not cells[-1]:
                cells.pop()
            if cells:
                rows.append(cells)
        if rows:
            lines += [f"## Sheet: {sheet.title}", ""] + _table_markdown(rows)
    workbook.close()
    return "\n".join(lines)


def _read_pdf(data: bytes) -> str:
    """The text of each page of a PDF (scanned PDFs have no text and are refused)."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ExportError("This PDF is password-protected. Upload an unprotected copy.")
        pages = [page.extract_text() or "" for page in reader.pages[:MAX_PDF_PAGES]]
    except ExportError:
        raise
    except (PdfReadError, ValueError, KeyError, OSError) as error:
        raise ExportError("This PDF is damaged and could not be read.") from error
    text = "\n\n".join(p.strip() for p in pages if p.strip())
    if not text:
        raise ExportError("No text was found in this PDF. It may be a scanned image; upload a Word or text-based PDF instead.")
    return text


def read_sample(data: bytes) -> SampleText:
    """Read a Word (.docx), Excel (.xlsx) or PDF sample, checking what the file really is from its content."""
    if not data:
        raise ExportError("The file is empty.")
    if len(data) > MAX_SAMPLE_BYTES:
        raise ExportError("The sample must be smaller than 5 MB.")
    if data.startswith(OLE_SIGNATURE):
        raise ExportError("This is an old-style .doc or .xls file. Open it and save it as .docx or .xlsx first.")
    if data.startswith(PDF_SIGNATURE):
        kind, text = "PDF", _read_pdf(data)
    elif data.startswith(ZIP_SIGNATURE):
        names = set(_check_zip(data).namelist())
        if "word/document.xml" in names:
            kind, text = "Word", _read_docx(data)
        elif "xl/workbook.xml" in names:
            kind, text = "Excel", _read_xlsx(data)
        else:
            raise ExportError("Upload a Word (.docx), Excel (.xlsx) or PDF file.")
    else:
        raise ExportError("Upload a Word (.docx), Excel (.xlsx) or PDF file.")
    text = text.strip()
    if len(text) < 20:
        raise ExportError("This file has almost no text, so there is no layout to learn from.")
    truncated = len(text) > MAX_SAMPLE_CHARS
    return SampleText(kind, text[:MAX_SAMPLE_CHARS], truncated)
