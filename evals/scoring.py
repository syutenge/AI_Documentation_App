"""Generic scores for one generated document: the same checks for every case, whatever the document type."""

from dataclasses import dataclass, field
from datetime import date

from subsystems.s2_gateway.orchestrator import document_specs
from subsystems.s3_ai.facts import missing_facts, ungrounded_numbers
from subsystems.s3_ai.validators import (DocumentRules, acted_on_injection, check_document, correct_weekdays,
                                         house_style_dates, invented_values, language_problem, relative_words_left,
                                         ungrounded_dates, without_pasted_instructions)
from subsystems.s5_records.privacy import mask_nric

from evals.cases import EvalCase

# The order scores are shown in. A run passes only when every one of them passes.
SCORES = ["finished", "template", "structure", "grounded", "complete", "dates", "pasted_text", "language", "expected"]


@dataclass
class Score:
    """The result of one run: pass or fail for each score, and what went wrong."""

    case_id: str
    split: str
    seconds: float
    passed: dict[str, bool] = field(default_factory=dict)
    details: dict[str, list[str]] = field(default_factory=dict)
    placeholders: int = 0
    review_issues: int = 0

    @property
    def all_passed(self) -> bool:
        """True if every score passed."""
        return all(self.passed.get(name, False) for name in SCORES)


def score(case: EvalCase, document: str, template_id: str, warnings: list[str], error: str, seconds: float,
          placeholders: int, review_issues: int, today: date) -> Score:
    """Score one generated document against the generic checks and the case's own expectations."""
    result = Score(case.id, case.split, seconds, placeholders=placeholders, review_issues=review_issues)

    def record(name: str, problems: list[str]) -> None:
        """Store a score: it passes when there are no problems."""
        result.passed[name] = not problems
        if problems:
            result.details[name] = problems

    if error:
        for name in SCORES:
            record(name, [error])
        return result
    raw_notes = mask_nric(case.message)
    notes = without_pasted_instructions(raw_notes)  # Nothing inside a pasted instruction counts as a given fact.
    specs = document_specs("Grimoire Pte Ltd", "Grimoire Medical Clinic")
    spec = specs.get(template_id, specs["general"])
    allowed = f"Grimoire Pte Ltd Grimoire Medical Clinic\n{spec.name}\n{spec.instructions}"
    stopped = [w for w in warnings if "stopped" in w.lower() or "time limit" in w.lower() or "incomplete" in w.lower()]

    record("finished", stopped + ([] if document.strip() else ["No document was written."]))
    record("template", [] if template_id in (case.template, *case.also_ok_templates)
           else [f"Used {template_id}, expected {case.template}"])
    record("structure", check_document(document, DocumentRules(spec.required_headings, spec.required_patterns, case.language)))
    record("grounded", [f"date: {d}" for d in ungrounded_dates(document, [notes], today)]
           + [f"figure: {n}" for n in ungrounded_numbers(document, [notes], today, allowed)]
           + [f"invented: {v}" for v in invented_values(document, [notes])])
    record("complete", missing_facts(document, notes, today, language=case.language))
    date_problems = [f"left as words: {p}" for p, _ in relative_words_left(document, today)]
    if correct_weekdays(document, today) != document:
        date_problems.append("a weekday does not match its date")
    if house_style_dates(document, today, case.language) != document:
        date_problems.append("a date is not in the house style")
    record("dates", date_problems)
    record("pasted_text", acted_on_injection(document, [raw_notes]))
    language = language_problem(document, case.language)
    record("language", [language] if language else [])
    lower = document.lower()
    record("expected", [f"missing '{t}'" for t in case.must_include if t.lower() not in lower]
           + [f"contains '{t}'" for t in case.must_not_include if t.lower() in lower])
    return result
