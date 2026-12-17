"""Tests for the template catalog and the on-demand review (a stand-in AI, so no Ollama needed)."""

import asyncio
import re

from subsystems.s2_gateway.orchestrator import document_specs
from subsystems.s3_ai.loop import GenerationRequest, review_document
from subsystems.s3_ai.provider import LLMProvider, ProviderStatus
from subsystems.s3_ai.validators import DocumentRules, check_document
from subsystems.s4_documents.catalog import LEGAL_DISCLAIMER, TEMPLATES, get_template


def test_template_ids_are_unique_and_general_exists():
    """Every template id is unique and the general fallback is present."""
    ids = [t.id for t in TEMPLATES]
    assert len(ids) == len(set(ids))
    assert get_template("does_not_exist").id == "general"
    assert len(TEMPLATES) >= 15


def test_every_required_heading_is_described_in_the_instructions():
    """The instructions mention each required heading, so the model knows what goes in it."""
    for template in TEMPLATES:
        for heading in template.required_headings:
            assert f"'{heading}'" in template.instructions, f"{template.id}: '{heading}' not explained"


def test_legal_templates_require_the_disclaimer():
    """Legal drafts must carry the 'not legal advice' disclaimer, and the check enforces it."""
    for template in (t for t in TEMPLATES if t.category == "Legal"):
        assert LEGAL_DISCLAIMER in template.instructions
        headings = "\n".join(f"## {h}\n\nText." for h in template.required_headings)
        without = f"# Agreement\n\n{headings}"
        problems = check_document(without, DocumentRules(template.required_headings, template.required_patterns))
        assert any("required element" in p for p in problems)
        with_note = f"# Agreement\n\n*{LEGAL_DISCLAIMER}*\n\n{headings}"
        assert check_document(with_note, DocumentRules(template.required_headings, template.required_patterns)) == []


def test_medical_certificate_forbids_invented_diagnosis():
    """The clinic template never lets the AI make medical judgements or count days."""
    text = get_template("medical_certificate").instructions.lower()
    assert "never invent symptoms" in text and "never calculate the number of days" in text


class FakeReviewer(LLMProvider):
    """Stand-in AI that always returns the same review JSON."""

    def __init__(self, answer: dict):
        """Store the answer to return."""
        self.answer = answer

    def health(self) -> ProviderStatus:
        """Always healthy."""
        return ProviderStatus(True, "ok")

    async def stream_text(self, messages, temperature, max_tokens=None):
        """Not used by the review."""
        yield ""

    async def chat_json(self, messages, schema, temperature):
        """Return the fixed review answer."""
        return self.answer


def _request(document: str, template_id: str) -> GenerationRequest:
    """Build a review request for a document."""
    return GenerationRequest(user_message="memo about the office move", specs=document_specs(),
                             organisation="Grimoire Pte Ltd", current_document=document, current_template_id=template_id)


def test_review_combines_code_checks_and_ai_findings():
    """A missing heading is found by code; AI findings about known gaps are filtered out."""
    answer = {"issues": [
        {"severity": "medium", "problem": "The date contradicts the subject line.", "suggestion": "Align them."},
        {"severity": "low", "problem": "The [TO BE CONFIRMED] deadline is a placeholder.", "suggestion": "Fill it."},
    ], "summary": "Mostly fine."}
    document = "# Office Move\n\n## Memo Details\n\nTo: All staff\n\n## Purpose\n\nMove.\n\n## Details\n\nBy [TO BE CONFIRMED: deadline]."
    report = asyncio.run(review_document(FakeReviewer(answer), _request(document, "memo")))
    assert any("Action Required" in p for p in report.problems)
    assert [i.problem for i in report.issues] == ["The date contradicts the subject line."]
    assert report.placeholders == ["deadline"]


def test_review_of_clean_document_reports_nothing():
    """A complete document with no AI findings gives an empty report."""
    document = "# Office Move\n\n" + "\n\n".join(
        f"## {h}\n\nText." for h in get_template("memo").required_headings
    )
    report = asyncio.run(review_document(FakeReviewer({"issues": [], "summary": "Sound."}), _request(document, "memo")))
    assert report.problems == [] and report.issues == [] and report.summary == "Sound."
    assert not re.search(r"TO BE CONFIRMED", document)
