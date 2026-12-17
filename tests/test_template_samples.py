"""Tests for creating a template from an uploaded Word, Excel or PDF sample."""

import asyncio
import io
import zipfile

import pytest
from docx import Document as WordDocument
from openpyxl import Workbook

from core.errors import ExportError, GrimoireError
from subsystems.s2_gateway import app_settings, orchestrator
from subsystems.s2_gateway import templates as service
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s3_ai import provider as provider_module
from subsystems.s3_ai.provider import LLMProvider
from subsystems.s3_ai.template_designer import TemplateProposal, clean_proposal
from subsystems.s4_documents.samples import MAX_SAMPLE_BYTES, read_sample
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.models import ROLE_ADMIN, ROLE_USER


def _docx() -> bytes:
    """A small Word sample with a title, a heading, a paragraph and a table."""
    document = WordDocument()
    document.add_heading("Overtime Claim", level=0)
    document.add_heading("Employee Details", level=1)
    document.add_paragraph("Name: Tan Ah Kow, NRIC S1234567D")
    table = document.add_table(rows=2, cols=3)
    for cell, text in zip(table.rows[0].cells, ("Date", "Hours", "Reason")):
        cell.text = text
    for cell, text in zip(table.rows[1].cells, ("12 December 2026", "4", "Server | migration")):
        cell.text = text
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def _xlsx() -> bytes:
    """A small Excel sample with one filled sheet."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Register"
    sheet.append(["No.", "Instruction", "Date Issued"])
    sheet.append([1, "Change tiles", "3 March 2026"])
    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def _pdf(text: str) -> bytes:
    """A minimal one-page PDF containing a line of text."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, offsets = io.BytesIO(), []
    out.write(b"%PDF-1.4\n")
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        out.write(f"{offset:010d} 00000 n \n".encode())
    out.write(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode())
    return out.getvalue()


# ---------------------------------------------------------------------------
# Reading samples
# ---------------------------------------------------------------------------
def test_word_sample_keeps_headings_and_tables():
    """Headings become Markdown headings and tables become Markdown tables, in order."""
    sample = read_sample(_docx())
    assert sample.kind == "Word" and "# Overtime Claim" in sample.text and "## Employee Details" in sample.text
    assert "| Date | Hours | Reason |" in sample.text and "Server / migration" in sample.text


def test_excel_sample_reads_each_sheet():
    """Each sheet's filled cells are read as a table."""
    sample = read_sample(_xlsx())
    assert sample.kind == "Excel" and "## Sheet: Register" in sample.text and "| 1 | Change tiles | 3 March 2026 |" in sample.text


def test_pdf_sample_reads_text():
    """Text-based PDFs are read page by page."""
    sample = read_sample(_pdf("Incident Report Form - Location - Description of incident"))
    assert sample.kind == "PDF" and "Incident Report Form" in sample.text


@pytest.mark.parametrize("data", [
    b"",
    b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 100,  # Old .doc / .xls
    b"just some text that is not a document at all",
    b"%PDF-1.4 broken",
    b"\x89PNG\r\n\x1a\n" + b"0" * 100,
])
def test_unusable_files_are_refused(data):
    """Empty, old-format, damaged or non-document files get a clear message."""
    with pytest.raises(ExportError):
        read_sample(data)


def test_zip_that_is_not_word_or_excel_is_refused():
    """A zip that is neither a Word nor an Excel file is refused."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("hello.txt", "hi")
    with pytest.raises(ExportError):
        read_sample(buffer.getvalue())


def test_zip_bomb_and_large_files_are_refused():
    """A small file that unpacks to something huge, or a file over 5 MB, is refused before it is opened."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"0" * (70 * 1024 * 1024))
    assert len(buffer.getvalue()) < MAX_SAMPLE_BYTES
    with pytest.raises(ExportError, match="too large"):
        read_sample(buffer.getvalue())
    with pytest.raises(ExportError, match="5 MB"):
        read_sample(b"%PDF-" + b"0" * MAX_SAMPLE_BYTES)


# ---------------------------------------------------------------------------
# The AI's proposal
# ---------------------------------------------------------------------------
def test_proposal_has_facts_removed_and_house_rules_added():
    """Lines with dates, NRICs, emails, phone numbers or amounts are dropped; the two house rules are added."""
    proposal = clean_proposal(TemplateProposal(
        name="Overtime Claim", category="HR", description="Claim for overtime.",
        headings=["1. Employee Details", "## Hours", "Hours", "Dated 12 December 2026"],
        instructions="- 'Employee Details': name and department.\n- Tan S1234567D worked 12 December 2026.\n"
                     "- Contact tan@example.com or 9123 4567.\n- Pay SGD 1,200.00.\n'Hours': table of date and hours.",
    ))
    assert proposal.headings == ["Employee Details", "Hours"]
    text = proposal.instructions
    assert "S1234567D" not in text and "example.com" not in text and "9123" not in text and "1,200" not in text
    assert "- 'Hours': table of date and hours." in text
    assert "[TO BE CONFIRMED" in text and "calculate" in text


class Designer(LLMProvider):
    """Stand-in AI that proposes a template and records the sample it was shown."""

    def __init__(self):
        """Start with no calls."""
        self.seen = ""

    def health(self):
        """Not used."""

    async def stream_text(self, messages, temperature, max_tokens=None):
        """Not used."""
        yield ""

    async def chat_json(self, messages, schema, temperature):
        """Return a proposal."""
        self.seen = messages[-1]["content"]
        return {"name": "Overtime Claim", "category": "HR", "description": "An employee's claim for overtime.",
                "headings": ["Employee Details", "Overtime Hours"],
                "instructions": "- 'Overtime Hours': a table of date, hours and reason.",
                "ready_when": "the dates and hours.", "name_chinese": "加班申请", "name_malay": "Tuntutan Lebih Masa"}


@pytest.fixture
def boss(db, monkeypatch):
    """An admin, with a stand-in AI."""
    service.refresh()
    fake = Designer()
    monkeypatch.setattr(provider_module, "get_provider", lambda: fake)
    user = CurrentUser(repo.create_user("boss", "x", ROLE_ADMIN).id, "boss", ROLE_ADMIN)
    return user, fake


def test_upload_proposes_a_template_without_saving(boss):
    """An uploaded sample gives a pre-filled form; NRICs are masked before the AI or the database sees them."""
    admin, fake = boss
    proposal = asyncio.run(service.propose_from_sample(admin, _docx(), "Org"))
    assert proposal.kind == "Word" and proposal.form.name == "Overtime Claim"
    assert proposal.form.headings == "Employee Details\nOvertime Hours" and proposal.form.name_chinese == "加班申请"
    assert "S1234567D" not in fake.seen and "S****567D" in proposal.form.sample_text
    assert not any(r.template.id.startswith("custom_") for r in service.admin_list(admin))  # Nothing saved yet.
    user = CurrentUser(repo.create_user("u", "x", ROLE_USER).id, "u", ROLE_USER)
    with pytest.raises(GrimoireError):
        asyncio.run(service.propose_from_sample(user, _docx(), "Org"))


def test_saved_sample_guides_new_drafts_even_with_examples_off(boss):
    """A template's sample is shown to the AI as a layout example, even when finalized examples are off."""
    admin, _ = boss
    proposal = asyncio.run(service.propose_from_sample(admin, _docx(), "Org"))
    template = service.create(admin, proposal.form)
    app_settings.save(admin, "Org", "Clinic", "", "left", use_examples=False)
    pool = orchestrator.example_pool(admin)
    assert [e.title for e in pool if e.template_id == template.id] == ["Overtime Claim sample"]
    edited = service.update(admin, template.id, service.TemplateForm(
        "Overtime Claim", "HR", "An employee's claim for overtime.", "- 'Overtime Hours': a table.", "Overtime Hours"))
    assert service.sample_of(edited.id) == ""  # Unticking "use the sample" removes it.


def test_ready_when_is_kept_short():
    """'Needs before drafting' keeps at most two facts, so users are not questioned about every field."""
    proposal = clean_proposal(TemplateProposal(
        name="Site Visit Report", category="General office", description="Records a site visit.", headings=["Details"],
        instructions="- 'Details': who and where.",
        ready_when="the project name, visit date, visited by, attendees, observations and next visit."))
    assert proposal.ready_when == "the project name and visit date."


def test_reply_notes_come_before_the_follow_up_questions():
    """'I followed the layout of ...' is not wedged between 'would help complete it:' and the questions."""
    from tests.test_fixes_rag import Recorder, _example, _run
    provider = Recorder()
    provider.plan.update(ready=False, questions=["What is your employee ID?"])
    pool = [_example(9, "leave_request", "Leave for wedding", "## Leave Details\n\nLeave.")]
    result = _run(provider, "leave request for my wedding from 24 to 26 dec, I am Max from the HR department",
                  example_pool=pool)
    assert result.reply.endswith("These details would help complete it:")
    assert "I followed the layout of: Leave for wedding (v1)." in result.reply


def test_calculation_rule_added_unless_explicitly_forbidden():
    """'List each item with its total amount' is not a ban on calculating, so the house rule is added."""
    def rules(instructions):
        return clean_proposal(TemplateProposal(name="Purchase Requisition", category="Finance", description="A request to buy items.",
                                               headings=["Items"], instructions=instructions)).instructions
    assert "Do not add up" in rules("- 'Items': list each item with its quantity and total amount.")
    assert rules("- 'Items': a table.\n- Never calculate totals.").count("calculat") == 1


def test_category_matches_existing_case(boss):
    """A proposed 'General Office' joins the existing 'General office' category."""
    admin, fake = boss
    original = fake.chat_json

    async def general_office(messages, schema, temperature):
        data = await original(messages, schema, temperature)
        return {**data, "category": "GENERAL OFFICE"}
    fake.chat_json = general_office
    assert asyncio.run(service.propose_from_sample(admin, _docx(), "Org")).form.category == "General office"
