"""Tests for the Phase 6d fixes: session timeout, safe export, lockout, NRIC masking, limits and draft keeping."""

import asyncio
import zipfile
from datetime import datetime

import pytest

import subsystems.s1_presentation.session as session
from subsystems.s2_gateway import auth
from subsystems.s2_gateway.orchestrator import MAX_REQUEST_CHARS, ErrorEvent, document_specs, generate
from subsystems.s3_ai import loop
from subsystems.s3_ai.loop import GenerationRequest, ResultEvent, fit_to_context, run_generation, word_count
from subsystems.s3_ai.provider import LLMProvider
from subsystems.s4_documents import export
from subsystems.s5_records.privacy import mask_nric

GOOD_PLAN = {"on_topic": True, "template_id": "general", "different_document": False, "title": "Note", "ready": True, "questions": [], "reply": "Done."}
GOOD_REVIEW = {"issues": [], "summary": "Looks fine."}
DOCUMENT = "# Office Note\n\nThe pantry will be cleaned on the usual schedule. Please keep it tidy."


# ---------------------------------------------------------------------------
# C1: the session times out even when a timer keeps checking it
# ---------------------------------------------------------------------------
@pytest.fixture
def fake_session(monkeypatch):
    """A browser session held in a plain dict, with a clock the test controls."""
    storage, clock = {}, [1_000_000.0]
    monkeypatch.setattr(session, "app", type("App", (), {"storage": type("S", (), {"user": storage})})())
    monkeypatch.setattr(session.time, "time", lambda: clock[0])
    monkeypatch.setattr(auth.time, "time", lambda: clock[0])
    monkeypatch.setattr(session, "get_active_user", lambda user_id: auth.CurrentUser(user_id, "x", "user"))
    storage.update(user_id=1, last_activity=clock[0])
    return clock


def test_idle_session_expires_although_timer_checks_it(fake_session):
    """A tab left open is logged out after the timeout, even though its timer calls current_user()."""
    clock = fake_session
    for _ in range(61):  # 30.5 minutes of 30-second timer checks, no user activity
        clock[0] += 30
        if session.seconds_left() <= 0 or session.current_user() is None:
            break
    assert session.current_user() is None


def test_user_activity_keeps_session_alive(fake_session):
    """Real activity (touch) keeps the session open past the timeout."""
    clock = fake_session
    for _ in range(80):  # 40 minutes, with the user active every 30 seconds
        clock[0] += 30
        session.touch()
        assert session.current_user() is not None


# ---------------------------------------------------------------------------
# C2: export never reads files named in the document
# ---------------------------------------------------------------------------
def _media_files(docx) -> list[str]:
    """Names of the images stored inside a DOCX."""
    return [n for n in zipfile.ZipFile(docx).namelist() if n.startswith("word/media/")]


def test_export_does_not_embed_local_files(tmp_path):
    """An image path pointing at a file on the server is not copied into the DOCX."""
    secret = tmp_path / "private.png"
    secret.write_bytes((export.ASSETS_DIR / "logo.png").read_bytes())
    props = export.DocumentProperties("T", "u", "Org", "", "General", 1, "English", datetime.now())
    export.render_docx("# T\n\nText.", tmp_path / "plain.docx", props)
    export.render_docx(f"# T\n\n![x]({secret.as_posix()})\n\nText.", tmp_path / "with_path.docx", props)
    assert _media_files(tmp_path / "with_path.docx") == _media_files(tmp_path / "plain.docx")  # Only the header logo.


# ---------------------------------------------------------------------------
# C4: lockout by username AND computer
# ---------------------------------------------------------------------------
def test_lockout_only_affects_the_attacking_computer():
    """Five wrong passwords from one computer lock that computer out, not the real admin's."""
    guard = auth.LoginGuard()
    for _ in range(5):
        guard.record_failure("admin", "10.0.0.66")
    assert guard.seconds_locked("admin", "10.0.0.66") > 0
    assert guard.seconds_locked("admin", "10.0.0.5") == 0


def test_password_spraying_blocks_the_computer():
    """One computer trying many usernames is blocked once it passes the per-computer limit."""
    guard = auth.LoginGuard()
    for i in range(auth.MAX_FAILURES_PER_IP):
        guard.record_failure(f"user{i}", "10.0.0.66")
    assert guard.seconds_locked("someone_new", "10.0.0.66") > 0
    assert guard.seconds_locked("someone_new", "10.0.0.5") == 0


def test_guard_memory_is_bounded(monkeypatch):
    """Thousands of random usernames cannot grow the guard without limit."""
    monkeypatch.setattr(auth, "MAX_TRACKED_KEYS", 100)
    guard = auth.LoginGuard(max_ip_failures=10_000)
    for i in range(500):
        guard.record_failure(f"random{i}", f"10.0.{i // 250}.{i % 250}")
    assert len(guard._failures) <= 101


# ---------------------------------------------------------------------------
# H2 + H7: NRIC formats and Chinese word counting
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("raw", ["S1234567D", "s1234567d", "S 1234567 D", "S1234567-D", "NRIC: S-1234567-D",
                                 "身份证S1234567D号", "Ｓ１２３４５６７Ｄ"])
def test_nric_formats_are_masked(raw):
    """Every common way of writing an NRIC is masked to S****567D."""
    assert "S****567D" in mask_nric(raw) and "1234" not in mask_nric(raw)


@pytest.mark.parametrize("text", ["PO S12345678 X", "ABS1234567D", "call 91234567", "S1234567 Dear Sir"])
def test_non_nric_text_is_left_alone(text):
    """Order numbers, longer codes and phone numbers are not masked."""
    assert mask_nric(text) == text


def test_chinese_requests_count_as_words():
    """A 30-character Chinese request counts as about 15 words, so it can be drafted straight away."""
    assert word_count("请帮我写一封请假申请，从十二月二十四日到二十六日，原因是家庭事务") >= loop.MIN_WORDS_TO_DRAFT
    assert word_count("please write a leave request") == 5


# ---------------------------------------------------------------------------
# H3: input and context limits
# ---------------------------------------------------------------------------
def test_oldest_history_is_dropped_to_fit_the_context():
    """When the history would overflow the model's memory, the oldest messages go first."""
    history = [{"role": "user", "content": f"message {i} " + "words " * 600} for i in range(10)]
    request = GenerationRequest("next", document_specs(), "Org", history=history, context_tokens=8192)
    fitted = fit_to_context(request)
    assert 0 < len(fitted.history) < 10
    assert fitted.history[-1]["content"].startswith("message 9")


def test_document_too_long_for_the_model_is_refused():
    """A document larger than the model's memory gives a clear message instead of silent truncation."""
    request = GenerationRequest("shorten it", document_specs(), "Org", current_document="word " * 30_000)
    with pytest.raises(loop.AIResponseError, match="too long"):
        fit_to_context(request)


def test_very_long_message_is_refused():
    """A message over the limit is refused with its length in the message."""
    async def first_event():
        return await anext(generate("x" * (MAX_REQUEST_CHARS + 1)))
    event = asyncio.run(first_event())
    assert isinstance(event, ErrorEvent) and "too long" in event.message


# ---------------------------------------------------------------------------
# C3 + H4: a draft is never lost when a later step fails or time runs out
# ---------------------------------------------------------------------------
class ScriptedAI(LLMProvider):
    """Stand-in AI: fixed plan, a document streamed in pieces, and a review that can fail or stall."""

    def __init__(self, document=DOCUMENT, review="ok", piece_delay=0.0, fail_stream_after=None):
        """Configure how each step behaves."""
        self.document, self.review, self.piece_delay, self.fail_stream_after = document, review, piece_delay, fail_stream_after
        self.json_calls = 0

    def health(self):
        """Not used."""

    async def stream_text(self, messages, temperature, max_tokens=None):
        """Stream the document word by word, optionally slowly or failing part way."""
        for i, word in enumerate(self.document.split(" ")):
            if self.fail_stream_after is not None and i == self.fail_stream_after:
                raise loop.AIResponseError("The AI model returned an error. Please try again.")
            await asyncio.sleep(self.piece_delay)
            yield word + " "

    async def chat_json(self, messages, schema, temperature):
        """First call is the plan; later calls are the review."""
        self.json_calls += 1
        if self.json_calls == 1:
            return GOOD_PLAN
        if self.review == "fail":
            raise loop.AIResponseError("The AI model returned an error. Please try again.")
        if self.review == "stall":
            await asyncio.sleep(3600)
        return GOOD_REVIEW


def _run(provider, time_limit=None) -> ResultEvent:
    """Run one turn and return its final result."""
    async def collect():
        request = GenerationRequest("write an office note about cleaning the pantry", document_specs(), "Org")
        events = [e async for e in run_generation(provider, request, time_limit=time_limit)]
        return events[-1]
    return asyncio.run(collect())


def test_review_failure_keeps_the_draft():
    """If the review step fails, the finished draft is returned with a note instead of an error."""
    result = _run(ScriptedAI(review="fail"))
    assert result.document.startswith("# Office Note")
    assert any("review could not run" in w.lower() for w in result.warnings)


def test_review_that_stalls_is_stopped_by_the_time_limit(monkeypatch):
    """A review that never answers is cut off by the turn's time limit; the draft is kept."""
    monkeypatch.setattr(loop, "MIN_SECONDS_FOR_REVIEW", 0)
    result = _run(ScriptedAI(review="stall"), time_limit=1)
    assert result.document.startswith("# Office Note") and result.warnings


def test_time_limit_while_writing_keeps_the_partial_text(monkeypatch):
    """If time runs out mid-draft, the text so far is kept and the user is told it may be incomplete."""
    slow = ScriptedAI(document="# Long Report\n\n" + "word " * 200, piece_delay=0.02)
    result = _run(slow, time_limit=1)
    assert result.document.startswith("# Long Report") and len(result.document) < len(slow.document)
    assert any("time limit" in w.lower() for w in result.warnings)


def test_ai_failure_mid_draft_keeps_the_partial_text():
    """If the AI fails after writing part of the draft, that part is kept with a note."""
    result = _run(ScriptedAI(fail_stream_after=8))
    assert result.document.startswith("# Office Note")
    assert any("stopped early" in w.lower() for w in result.warnings)
