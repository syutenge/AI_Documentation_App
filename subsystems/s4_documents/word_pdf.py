"""DOCX -> PDF with Microsoft Word, run as a separate process so a stuck Word can be stopped.

Usage (by export.py, not by people): python -m subsystems.s4_documents.word_pdf <input.docx> <output.pdf>
The first line printed is "WORD_PID <n>": the process id of the private Word instance, so the
caller can end that Word (and only that one) if the conversion hangs on a hidden dialog.
"""

import sys
import uuid
from pathlib import Path

WORD_PDF_FORMAT = 17  # Word's code for "save as PDF".
WORD_WINDOW_CLASS = "OpusApp"  # Window class of Word's main window, used to find its process id.
PID_PREFIX = "WORD_PID"


def _word_process_id(word) -> int | None:
    """Find the process id of this Word instance through its (hidden) main window."""
    import win32gui
    import win32process

    caption = f"grimoire-{uuid.uuid4().hex}"  # A unique window title identifies this instance.
    word.Caption = caption
    window = win32gui.FindWindow(WORD_WINDOW_CLASS, caption)
    if not window:
        return None
    return win32process.GetWindowThreadProcessId(window)[1]


def convert(docx: Path, pdf: Path) -> None:
    """Open the DOCX read-only in a new, hidden Word instance and save it as PDF."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    word = None
    try:
        word = win32com.client.DispatchEx("Word.Application")  # DispatchEx = a new, separate Word process.
        word.Visible = False
        word.DisplayAlerts = 0
        print(f"{PID_PREFIX} {_word_process_id(word) or 0}", flush=True)
        document = word.Documents.Open(str(docx.resolve()), ReadOnly=True, AddToRecentFiles=False)
        try:
            document.SaveAs(str(pdf.resolve()), FileFormat=WORD_PDF_FORMAT)
        finally:
            document.Close(0)
    finally:
        if word is not None:
            word.Quit()
        pythoncom.CoUninitialize()


if __name__ == "__main__":
    convert(Path(sys.argv[1]), Path(sys.argv[2]))
