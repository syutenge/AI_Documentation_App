"""Excel export of lists (document library, activity log), safe to open in Excel.

A cell that starts with = + - @ (or a tab / line break) would be run by Excel as a formula. Document
titles and companies come from users and the AI, so such cells are prefixed with an apostrophe and
always stored as text ("formula injection" protection).
"""

from datetime import datetime
from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

FORMULA_STARTS = ("=", "+", "-", "@", "\t", "\r", "\n")
HEADER_FILL = PatternFill("solid", fgColor="1E3A5F")
MAX_COLUMN_WIDTH = 60
XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def safe_cell(value: object) -> object:
    """Return a value Excel will show as plain text, never run as a formula."""
    if isinstance(value, str) and value.startswith(FORMULA_STARTS):
        return "'" + value
    return value


def table_to_xlsx(sheet_title: str, headers: list[str], rows: list[list[object]], note: str = "") -> bytes:
    """Build an .xlsx file with a bold header row, frozen panes and an auto filter; return its bytes."""
    book = Workbook()
    sheet = book.active
    sheet.title = sheet_title[:31]  # Excel's limit for sheet names.
    first_row = 1
    if note:
        sheet.cell(row=1, column=1, value=safe_cell(note)).font = Font(italic=True, color="666666")
        first_row = 3
    for column, header in enumerate(headers, start=1):
        cell = sheet.cell(row=first_row, column=column, value=header)
        cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEADER_FILL
    for offset, row in enumerate(rows, start=1):
        for column, value in enumerate(row, start=1):
            cell = sheet.cell(row=first_row + offset, column=column, value=safe_cell(value))
            if isinstance(cell.value, str):
                cell.data_type = "s"  # Text, even if it looks like a number or formula.
    for column, header in enumerate(headers, start=1):
        longest = max([len(str(header))] + [len(str(r[column - 1])) for r in rows if column - 1 < len(r)])
        sheet.column_dimensions[get_column_letter(column)].width = min(longest + 2, MAX_COLUMN_WIDTH)
    sheet.freeze_panes = sheet.cell(row=first_row + 1, column=1)
    sheet.auto_filter.ref = f"A{first_row}:{get_column_letter(len(headers))}{first_row + max(len(rows), 1)}"
    book.properties.creator = "Grimoire"
    book.properties.created = datetime.now()
    buffer = BytesIO()
    book.save(buffer)
    return buffer.getvalue()
