"""Tests for the reviewer date fix, language checks, switching document type, settings/branding, the queue and RAG."""

import asyncio
import dataclasses
import struct
import zlib
from io import BytesIO

import pytest
from docx import Document as WordDocument

from core.config import settings
from core.errors import AuthError
from subsystems.s2_gateway import admin, app_settings, documents, orchestrator
from subsystems.s2_gateway.auth import CurrentUser
from subsystems.s3_ai.loop import (
    GenerationRequest,
    ResultEvent,
    ReviewIssue,
    StepEvent,
    build_draft_messages,
    filter_review_issues,
    run_generation,
)
from subsystems.s3_ai.provider import LLMProvider
from subsystems.s3_ai.retrieval import Example, bm25_scores, select_examples, tokenize
from subsystems.s3_ai.validators import DocumentRules, check_document, language_problem
from subsystems.s4_documents.export import HeaderBranding, apply_header
from subsystems.s5_records import repositories as repo
from subsystems.s5_records.models import ROLE_ADMIN, ROLE_USER


# ---------------------------------------------------------------------------
# Reviewer dates
# ---------------------------------------------------------------------------
def test_reviewer_date_findings_dropped_once_code_checked_dates():
    """The reviewer's 'next week should be 31 December' is dropped when code has verified every date."""
    wrong = ReviewIssue("high", "The next meeting date 'Thursday 24 December 2026' is wrong for 'next week'.",
                        "Change it to Thursday 31 December 2026.")
    other = ReviewIssue("medium", "The chairperson's name differs between sections.", "Use 'Tan' in both.")
    assert filter_review_issues([wrong, other], dates_verified=True) == [other]
    assert filter_review_issues([wrong, other]) == [wrong, other]  # Kept when dates could not be verified.


# ---------------------------------------------------------------------------
# Language
# ---------------------------------------------------------------------------
ENGLISH = "# Leave Request\n\nI would like to apply for annual leave from 24 to 26 December 2026 for a family trip."
CHINESE = "# 请假申请\n\n本人申请于2026年12月24日至26日休年假，以便陪同家人出游。工作已交接给同事，[TO BE CONFIRMED: approver]。"


@pytest.mark.parametrize("document, language, wrong", [
    (ENGLISH, "Chinese (Simplified)", True),
    (CHINESE, "Chinese (Simplified)", False),
    (CHINESE, "English", True),
    (ENGLISH, "English", False),
    (ENGLISH, "Bahasa Melayu", False),  # Malay and English share an alphabet: not checked.
    ("# 请假\n\n短。", "English", False),  # Too short to judge.
])
def test_language_check(document, language, wrong):
    """A document mostly in the wrong script is sent back to be rewritten in the chosen language."""
    assert (language_problem(document, language) is not None) == wrong


def test_translated_headings_are_counted_not_matched():
    """Chinese headings cannot match 'Purpose' word for word, so only the number of sections is checked."""
    rules = DocumentRules(["Purpose", "Details"], [], "Chinese (Simplified)")
    two = "# 备忘录\n\n## 目的\n\n说明本次调整的原因与范围。\n\n## 详情\n\n办公室将于下周搬迁到新的地点，请各位同事提前整理物品。"
    assert not any("heading" in p or "sections" in p for p in check_document(two, rules))
    one = two.split("## 详情")[0]
    assert any("sections" in p for p in check_document(one, rules))


# ---------------------------------------------------------------------------
# Switching to a different kind of document
# ---------------------------------------------------------------------------
class Recorder(LLMProvider):
    """Stand-in AI that plans a leave request and records what it was asked to write."""

    def __init__(self, different_document: bool = False):
        """Set whether the planner notices the user asked for a different document."""
        self.plan = {"on_topic": True, "template_id": "leave_request", "different_document": different_document,
                     "title": "Leave", "ready": True, "questions": [], "reply": "Done."}
        self.calls, self.draft_messages = 0, []

    def health(self):
        """Not used."""

    async def stream_text(self, messages, temperature, max_tokens=None):
        """Record the writing prompt and return a short leave request."""
        self.draft_messages.append(messages)
        yield ("# Leave Request\n\n## Leave Details\n\nAnnual leave from 24 December 2026 to 26 December 2026.\n\n"
               "## Reason\n\nFamily matters.\n\n## Handover\n\n[TO BE CONFIRMED: handover]\n\n## Contact During Leave\n\n"
               "[TO BE CONFIRMED: contact]")

    async def chat_json(self, messages, schema, temperature):
        """Plan first, then an empty review."""
        self.calls += 1
        return self.plan if self.calls == 1 else {"issues": [], "summary": "ok"}


MINUTES = "# Minutes\n\n## Attendees\n\nTan, Priya\n\n## Decisions\n\nBudget approved."


def _run(provider, message, **kwargs):
    """Run the loop and return the final event."""
    request = GenerationRequest(message, orchestrator.document_specs("Org", "Clinic"), "Org", **kwargs)

    async def collect():
        return [e async for e in run_generation(provider, request)]
    return asyncio.run(collect())[-1]


def test_new_document_type_starts_a_fresh_page():
    """'Write a leave request' while minutes are open makes a new leave request, not minutes with leave added."""
    provider = Recorder(different_document=False)  # Even when the planner misses it, naming the type counts.
    result = _run(provider, "write a leave request from 24 to 26 dec", current_document=MINUTES,
                  current_template_id="meeting_minutes")
    assert isinstance(result, ResultEvent) and result.template_id == "leave_request"
    assert "fresh page" in result.reply
    prompt = provider.draft_messages[0][-1]["content"]
    assert "Budget approved" not in prompt  # The minutes were not sent to be revised.


def test_finalizing_a_new_type_makes_a_new_record(db, tmp_path, monkeypatch):
    """A leave request finalized in a chat that already saved minutes becomes its own document (v1)."""
    monkeypatch.setattr(documents, "settings", dataclasses.replace(settings, data_dir=tmp_path / "data"))
    user = CurrentUser(repo.create_user("amy", "x", ROLE_USER).id, "amy", ROLE_USER)
    chat_id = repo.create_chat(user.id).id

    def finalize(template_id, title):
        draft = documents.FinalizeDraft(title, "", "", template_id, template_id, "English", 1, None, [])
        return documents.finalize(user, chat_id, f"# {title}\n\nText.", draft, title, "", "", want_pdf=False)
    minutes = finalize("meeting_minutes", "Minutes")
    leave = finalize("leave_request", "Leave")
    assert leave.document_id != minutes.document_id and leave.version_no == 1


# ---------------------------------------------------------------------------
# Waiting for another document
# ---------------------------------------------------------------------------
def test_second_request_is_told_it_is_waiting(monkeypatch):
    """While one document is being written, a second request first shows 'Waiting for another document'."""
    async def scenario():
        slot = asyncio.Semaphore(1)
        monkeypatch.setattr(orchestrator, "_ai_slots", slot)
        monkeypatch.setattr(orchestrator, "_run", _instant)
        await slot.acquire()  # Someone else is writing.
        stream = orchestrator.generate("memo: hello", None, "", None, "English")
        first = await stream.__anext__()
        slot.release()
        rest = [e async for e in stream]
        return first, rest

    async def _instant(request):
        yield StepEvent("plan", "done", "")
    first, rest = asyncio.run(scenario())
    assert first.state == "waiting" and "Waiting for another document" in first.detail
    assert rest and rest[0].state == "done"


# ---------------------------------------------------------------------------
# Settings and branding
# ---------------------------------------------------------------------------
def _png(width: int, height: int) -> bytes:
    """A tiny valid PNG of the given size."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    rows = b"".join(b"\x00" + b"\x80\x20\x60\xff" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


@pytest.fixture
def boss(db, tmp_path, monkeypatch):
    """An admin, with settings files kept in a temporary folder."""
    test_settings = dataclasses.replace(settings, data_dir=tmp_path / "data")
    for module in (app_settings, documents, admin):
        monkeypatch.setattr(module, "settings", test_settings)
    return CurrentUser(repo.create_user("boss", "x", ROLE_ADMIN).id, "boss", ROLE_ADMIN)


def test_settings_are_saved_checked_and_admin_only(boss):
    """Names and alignment are saved; empty names, bad alignment and non-admins are refused."""
    saved = app_settings.save(boss, "  Lotus   Design Pte Ltd ", "Lotus Clinic", "", "center", False)
    assert saved.organisation_name == "Lotus Design Pte Ltd" and saved.header_alignment == "center"
    assert saved.use_examples is False and app_settings.current().clinic_name == "Lotus Clinic"
    with pytest.raises(AuthError):
        app_settings.save(boss, "", "C", "", "left", True)
    with pytest.raises(AuthError):
        app_settings.save(boss, "A", "C", "", "diagonal", True)
    user = CurrentUser(repo.create_user("u", "x", ROLE_USER).id, "u", ROLE_USER)
    with pytest.raises(AuthError):
        app_settings.save(user, "A", "C", "", "left", True)


def test_names_reach_the_templates(boss):
    """The saved organisation and clinic names are written into the AI's template instructions."""
    app_settings.save(boss, "Lotus Design Pte Ltd", "Lotus Clinic", "", "left", True)
    specs = orchestrator.document_specs()
    assert "Lotus Design Pte Ltd" in specs["formal_letter"].instructions
    assert "Lotus Clinic" in specs["medical_certificate"].instructions
    assert "<<" not in "".join(s.instructions for s in specs.values())


def test_logo_upload_is_validated(boss):
    """Only real PNG/JPEG images of sensible size are accepted; the stored name comes from the content."""
    good = app_settings.upload_logo(boss, _png(64, 64))
    assert good.logo_path.exists() and good.logo_path.name.startswith("logo_")
    for bad in (b"", b"GIF89a....", b"\x89PNG\r\n\x1a\nnot really", _png(4, 4)):
        with pytest.raises(AuthError):
            app_settings.upload_logo(boss, bad)
    with pytest.raises(AuthError):
        app_settings.upload_logo(boss, b"\x89PNG\r\n\x1a\n" + b"0" * (app_settings.MAX_LOGO_BYTES + 1))
    assert app_settings.reset_logo(boss).logo_file == ""


def test_header_uses_name_logo_and_alignment(tmp_path):
    """The exported header carries the chosen name and alignment, replacing the reference header."""
    logo = tmp_path / "logo.png"
    logo.write_bytes(_png(32, 32))
    document = WordDocument()
    document.sections[0].header.paragraphs[0].add_run("Old Company")
    apply_header(document, HeaderBranding("Lotus Design Pte Ltd", "Since 2001", logo, "right"))
    buffer = BytesIO()
    document.save(buffer)
    header = WordDocument(BytesIO(buffer.getvalue())).sections[0].header
    text = "".join(p.text for p in header.paragraphs)
    assert "Lotus Design Pte Ltd" in text and "Old Company" not in text and "Since 2001" in text
    assert header.paragraphs[0].alignment == 2  # RIGHT
    assert header.part.package.image_parts  # The logo is embedded.


# ---------------------------------------------------------------------------
# RAG
# ---------------------------------------------------------------------------
def test_tokenizer_handles_chinese():
    """Chinese is split into pairs of characters so it can be searched without spaces."""
    assert tokenize("请假申请") == ["请假", "假申", "申请"]
    assert "the" not in tokenize("The office move")


def test_bm25_prefers_the_relevant_document():
    """The document sharing the request's words scores highest."""
    scores = bm25_scores("office relocation memo", ["Office relocation to Jurong", "Canteen menu update"])
    assert scores[0] > scores[1]


def _example(doc_id, template_id, title, content, language="English"):
    """Make a pool entry."""
    return Example(doc_id, title, template_id, language, 1, content)


def test_examples_are_same_type_and_similar():
    """Only documents of the chosen type are used, most similar first, at most two."""
    pool = [
        _example(1, "memo", "Office relocation", "The office moves to Jurong East."),
        _example(2, "memo", "Canteen menu", "New canteen menu from Monday."),
        _example(3, "memo", "Office relocation phase 2", "Second phase of the office move."),
        _example(4, "formal_letter", "Office relocation letter", "Dear Sir, our office is moving."),
    ]
    chosen = select_examples("memo about the office relocation", pool, "memo", "English")
    assert [e.document_id for e in chosen] == [1, 3] or [e.document_id for e in chosen] == [3, 1]
    assert select_examples("anything", pool, "incident_report", "English") == []


def test_examples_go_into_the_prompt_but_never_count_as_facts():
    """Examples are shown for layout only; a date copied from one is still flagged as invented."""
    pool = [_example(9, "leave_request", "Leave for wedding", "## Leave Details\n\nLeave on 3 March 2025.")]
    provider = Recorder()
    result = _run(provider, "leave request please for my wedding", example_pool=pool)
    system = provider.draft_messages[0][0]["content"]
    assert "Leave for wedding" in system and "Never copy names, dates" in system
    assert result.references == ["Leave for wedding (v1)"] and "Leave for wedding" in result.reply


def test_revisions_do_not_use_examples():
    """An open document already has its layout, so examples are only used for new documents."""
    pool = [_example(9, "leave_request", "Leave for wedding", "Leave on 3 March 2025.")]
    provider = Recorder()
    result = _run(provider, "make the leave request shorter", example_pool=pool,
                  current_document="# Leave Request\n\nText.", current_template_id="leave_request")
    assert result.references == []
    assert "Leave for wedding" not in provider.draft_messages[0][0]["content"]


def test_example_pool_respects_owner_sharing_and_exclusion(boss):
    """Users get their own documents and shared ones; excluded ones never; switched off gives none."""
    alice = CurrentUser(repo.create_user("alice", "x", ROLE_USER).id, "alice", ROLE_USER)
    bob = CurrentUser(repo.create_user("bob", "x", ROLE_USER).id, "bob", ROLE_USER)

    def make(user, title):
        chat_id = repo.create_chat(user.id).id
        draft = documents.FinalizeDraft(title, "", "", "memo", "memo", "English", 1, None, [])
        return documents.finalize(user, chat_id, f"# {title}\n\nNRIC S1234567D.", draft, title, "", "",
                                  want_pdf=False).document_id
    a1, a2, b1 = make(alice, "A one"), make(alice, "A two"), make(bob, "B one")

    def titles(user):
        return {e.title for e in orchestrator.example_pool(user)}
    assert titles(alice) == {"A one", "A two"} and titles(bob) == {"B one"}
    admin.set_example_status(boss, a1, "shared")
    admin.set_example_status(boss, a2, "excluded")
    assert titles(bob) == {"B one", "A one"} and titles(alice) == {"A one"}
    assert all("S1234567D" not in e.content for e in orchestrator.example_pool(bob))
    admin.set_example_status(boss, a1, "")
    assert titles(bob) == {"B one"}
    app_settings.save(boss, "Org", "Clinic", "", "left", use_examples=False)
    assert titles(alice) == set()
    assert [r.example_status for r in admin.library(boss) if r.id == a2] == ["excluded"]


# ---------------------------------------------------------------------------
# Found in the live check: ranges naming the month once, and translated gap markers
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("request_text", ["leave from 24 to 26 dec", "leave 24-26 December", "leave Dec 24 to 26",
                                          "从12月24日至26日请假", "24th until 26th dec"])
def test_date_ranges_ground_both_ends(request_text):
    """Both ends of '24 to 26 Dec' count as dates the user gave, so neither is replaced by a placeholder."""
    from datetime import date
    from subsystems.s3_ai.validators import ungrounded_dates
    document = "Leave from 24 December 2026 to 26 December 2026 (2026年12月24日至2026年12月26日)."
    assert ungrounded_dates(document, [request_text], date(2026, 12, 17)) == []


def test_range_is_spelled_out_once():
    """The dates note writes a range as one phrase."""
    from datetime import date
    from subsystems.s3_ai.loop import dates_note
    assert "'24 to 26 dec' means 24 December 2026 to 26 December 2026" in dates_note("leave 24 to 26 dec", date(2026, 12, 17))


def test_translated_gap_markers_are_restored():
    """[待确认: 日期] and [PERLU DISAHKAN] become [TO BE CONFIRMED: ...] so finalize still spots the gaps."""
    from subsystems.s3_ai.validators import clean_output, find_placeholders
    text = clean_output("姓名：[待确认]\n日期：【待确认：开始日期】\nNama: [PERLU DISAHKAN: nama]")
    assert text.count("[TO BE CONFIRMED") == 3 and "开始日期" in find_placeholders(text)


# ---------------------------------------------------------------------------
# Second round of testing: chat language, type named earlier, header layouts
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("max and my department is hr", "English"),
    ("请帮我写一份请假申请", "Chinese (Simplified)"),
    ("saya mahu minta cuti untuk dua hari", "Bahasa Melayu"),
    ("எனக்கு விடுப்பு வேண்டும்", "Tamil"),
])
def test_chat_language_follows_what_the_user_typed(text, expected):
    """Chat replies use the language the user types in, whatever language the document is set to."""
    from subsystems.s3_ai.validators import chat_language
    assert chat_language(text) == expected


def test_planner_and_reviewer_are_told_the_chat_language():
    """An English message gets English replies and review text, even when the document is in Chinese."""
    from subsystems.s3_ai.loop import build_planner_messages, build_review_messages
    request = GenerationRequest("max and my department is hr", orchestrator.document_specs("Org", "Clinic"), "Org",
                                language="Chinese (Simplified)")
    assert "Write the reply and the questions in English" in build_planner_messages(request)[0]["content"]
    assert "summary in English" in build_review_messages(request, "# 文档\n\n内容")[0]["content"]


def test_type_named_in_an_earlier_message_still_starts_a_new_page():
    """'write a leave request', then answers to the planner's questions, still gives a new leave request."""
    provider = Recorder(different_document=False)
    history = [{"role": "user", "content": "write a leave request from 24 to 26 dec"},
               {"role": "assistant", "content": "What is your name and department?"}]
    result = _run(provider, "max and my department is hr", history=history, current_document=MINUTES,
                  current_template_id="meeting_minutes")
    assert result.template_id == "leave_request" and "fresh page" in result.reply
    assert "Budget approved" not in provider.draft_messages[0][-1]["content"]


@pytest.mark.parametrize("layout, has_logo, has_name, lines", [
    ("beside", True, True, 1), ("above", True, True, 2), ("logo_only", True, False, 1),
    ("text_only", False, True, 1), ("none", False, False, 1),
])
def test_header_layouts(tmp_path, layout, has_logo, has_name, lines):
    """Each layout puts the logo and name where the admin chose, or leaves the header empty."""
    logo = tmp_path / "logo.png"
    logo.write_bytes(_png(32, 32))
    document = WordDocument()
    apply_header(document, HeaderBranding("Lotus Design", "", logo, "center", layout))
    paragraph = document.sections[0].header.paragraphs[0]
    pictures = paragraph._element.findall(".//{http://schemas.openxmlformats.org/drawingml/2006/main}blip")
    assert bool(pictures) == has_logo and ("Lotus Design" in paragraph.text) == has_name
    breaks = paragraph._element.findall(".//{http://schemas.openxmlformats.org/wordprocessingml/2006/main}br")
    assert len(breaks) + 1 == lines


def test_header_layout_setting_is_checked(boss):
    """The layout is saved, and an unknown layout is refused."""
    assert app_settings.save(boss, "Org", "Clinic", "", "left", True, "above").header.layout == "above"
    with pytest.raises(AuthError):
        app_settings.save(boss, "Org", "Clinic", "", "left", True, "sideways")


def test_prompt_gives_the_local_document_name():
    """A Chinese leave request is titled with the correct term, given to the model by code."""
    specs = orchestrator.document_specs("Org", "Clinic")
    request = GenerationRequest("leave 24 to 26 dec", specs, "Org", language="Chinese (Simplified)")
    prompt = build_draft_messages(request, specs["leave_request"])[-1]["content"]
    assert '"Leave Request" (in Chinese (Simplified): "请假申请"' in prompt


# ---------------------------------------------------------------------------
# Found while testing custom templates: "last Saturday" is in the past
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("claim last saturday 9am to 1pm and sunday 10am", {(12, 12), (12, 13)}),
    ("last sat, sun", {(12, 12), (12, 13)}),
    ("上周六加班", {(12, 12)}),
    ("sabtu lepas", {(12, 12)}),
    ("yesterday", {(12, 16)}),
    ("meeting on saturday", {(12, 19), (12, 26)}),
    ("last friday. meeting on monday", {(12, 11), (12, 21), (12, 28)}),
])
def test_past_weekdays(text, expected):
    """'Last Saturday' on Thursday 17 December 2026 is 12 December, not the coming Saturday."""
    from datetime import date
    from subsystems.s3_ai.dates import relative_dates
    assert {(d.month, d.day) for d in relative_dates(text, date(2026, 12, 17))} == expected


def test_past_weekdays_are_spelled_out_for_the_model():
    """The calendar only lists coming days, so past references are written out in the request."""
    from datetime import date
    from subsystems.s3_ai.loop import dates_note
    note = dates_note("I worked last saturday and sunday", date(2026, 12, 17))
    assert "'last saturday' means Saturday 12 December 2026" in note and "Sunday 13 December 2026" in note
