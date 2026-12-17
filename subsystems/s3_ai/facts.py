"""Facts in the user's notes, compared with a draft in both directions.

Two general checks replace a growing list of special cases (invented totals, percentages, time frames, dropped
contacts, dropped deadlines):

- ungrounded_numbers: every number in a draft must come from the user's notes or from a date code worked out.
  Totals the model added up, targets it invented ("cut workload by 75%"), periods ("within six months"), made-up
  counts and times are all caught by the same rule.
- missing_facts: every number, time, date, code, email and phone number in the notes of a new document must
  appear in the draft. Details the model dropped ("minutes taken by", a contact number, a decision deadline)
  are caught by the same rule.

Both work on normalised facts, so '15k', 'SGD 15,000' and '15000.00' are one fact, '2.30pm' and '2:30 PM' are
one time, and '2 working days' matches 'two working days'.
"""

import re
from dataclasses import dataclass
from datetime import date

from subsystems.s3_ai.dates import (CHINESE_PATTERN, CHINESE_RANGE_PATTERN, DAY_MONTH_PATTERN, DAY_RANGE_PATTERN,
                                    ISO_PATTERN, MONTH_DAY_PATTERN, MONTH_RANGE_PATTERN, NUMERIC_WITH_YEAR_PATTERN,
                                    coming_phrases, find_dates, nearest_year, past_phrases, span_phrases)

# Number words a draft may use for a figure the notes wrote in digits. "one" is left out: "one of the staff".
NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
                "hundred": 100}
EMAIL_PATTERN = re.compile(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b")
PHONE_PATTERN = re.compile(r"(?<![\w])(?:\+\d{1,3}[\s-]?)?\d{4}[\s-]?\d{4}(?![\w])")
TIME_PATTERN = re.compile(
    r"(?<![\d:.])(?P<h1>\d{1,2})(?:[:.](?P<m1>\d{2}))?\s?(?:[ap]\.?\s?m\b\.?|(?:pagi|tengah hari|petang|malam)\b)"  # 2.30pm, 10 pagi
    r"|(?:上午|下午|中午|晚上|早上)?(?P<h2>\d{1,2})\s?[点點時时](?:(?P<m2>\d{1,2})分|(?P<half>半))?"  # 下午3点, 10点半
    r"|(?<![\d:.])(?P<h3>[01]?\d|2[0-3]):(?P<m3>[0-5]\d)(?![\d:])",  # 14:30, 下午2:30
    re.IGNORECASE)
CODE_PATTERN = re.compile(r"(?<![\w*-])(?=[\w*-]*\d)(?=[\w*-]*[A-Za-z])[A-Za-z0-9][\w*]*(?:-[\w*]+)*(?![\w*-])")
NUMBER_PATTERN = re.compile(r"(?<![\w.,])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(\s?[kK](?![A-Za-z]))?(?![\w])"
                            r"|\b(" + "|".join(NUMBER_WORDS) + r")\b", re.IGNORECASE)
PLACEHOLDER = re.compile(r"\[TO BE CONFIRMED[^\]]*\]", re.IGNORECASE)
# List and clause numbering: "1.", "2)", "(3)", "Step 4:", "1.3", "Clause 2.1".
LIST_MARKER = re.compile(r"^\s*(?:#+\s*)?(?:[-*]\s*)?(?:\*\*)?(?:\(?\d{1,2}(?:\.\d{1,2})*[.)]?|(?:step|clause|section)\s+\d{1,2}"
                         r"(?:\.\d{1,2})*[:.]?)(?=[\s*])|\b(?:clause|section)\s+\d{1,2}(?:\.\d{1,2})*", re.IGNORECASE | re.MULTILINE)
TABLE_INDEX_CELL = re.compile(r"^\s*\|\s*(\d{1,2})\s*\|", re.MULTILINE)
INLINE_LIST_MARKER = re.compile(r"(?<![0-9A-Za-z.\-/])\d{1,2}\s?[)）](?![0-9A-Za-z])|[(（]\d{1,2}[)）]")  # "。2）明年", "(3)"
DATE_PATTERNS = (CHINESE_RANGE_PATTERN, DAY_RANGE_PATTERN, MONTH_RANGE_PATTERN, CHINESE_PATTERN, ISO_PATTERN,
                 DAY_MONTH_PATTERN, MONTH_DAY_PATTERN, NUMERIC_WITH_YEAR_PATTERN)
MIN_YEAR, MAX_YEAR = 1990, 2100
FOLLOWING_WORD = re.compile(r"\s?%|\s(?:[A-Za-z][\w-]*|[\u4e00-\u9fff]{1,2})")
# Small words that say nothing about a number; "6433 jika" ("6433 if") was copied into a placeholder.
LINKING_WORDS = {"a", "an", "and", "or", "if", "to", "at", "by", "for", "the", "of", "in", "on", "is", "was", "with",
                 "jika", "dan", "atau", "di", "ke", "untuk", "pada", "yang", "dengan"}
# Names the notes capitalise: a title and a name ("Ms Wendy Teo"), or a company ("CleanCo Services Pte Ltd").
PERSON_PATTERN = re.compile(r"\b(?:Mr|Ms|Mrs|Mdm|Miss|Dr|Prof)\.?\s+(?P<name>[A-Z][\w'-]+(?:\s+[A-Z][\w'-]+){0,2})")
COMPANY_PATTERN = re.compile(r"\b(?P<name>[A-Z][\w&'-]*(?:\s+[A-Z][\w&'-]*){0,4}?)\s+(?:Pte\.?\s+Ltd|Sdn\.?\s+Bhd|LLP|Ltd)\b")


@dataclass(frozen=True)
class Fact:
    """One fact found in text: its kind, a normalised value to compare, and the text as written."""

    kind: str  # "number", "time", "code", "email", "phone" or "date"
    value: str
    text: str


def _spans(pattern: re.Pattern, text: str) -> list[tuple[int, int]]:
    """Start and end of every match."""
    return [m.span() for m in pattern.finditer(text)]


def _inside(span: tuple[int, int], taken: list[tuple[int, int]]) -> bool:
    """True if span overlaps any of the taken spans."""
    return any(span[0] < end and start < span[1] for start, end in taken)


def _number_value(match: re.Match) -> str:
    """'18,450.00' -> '18450', '8.5k' -> '8500', 'two' -> '2'."""
    if match.group(4):
        return str(NUMBER_WORDS[match.group(4).lower()])
    value = float(match.group(1).replace(",", "") + (match.group(2) or ""))
    if match.group(3):
        value *= 1000
    return f"{value:g}" if value != int(value) else str(int(value))


def _time_value(match: re.Match) -> str:
    """'2.30pm', '14:30', '下午2:30' and 'jam 2.30 petang' -> '2:30'; '10am', '10 pagi' and '上午10点' -> '10:00'.

    Morning and afternoon are not told apart: Chinese and Malay drafts write them as words (下午, petang).
    """
    hour = match.group("h1") or match.group("h2") or match.group("h3")
    minute = match.group("m1") or match.group("m2") or match.group("m3") or ("30" if match.group("half") else "00")
    return f"{int(hour) % 12 or 12}:{int(minute):02d}"


def extract_facts(text: str, today: date, resolve_day_words: bool = True) -> list[Fact]:
    """Every checkable fact in a text: dates (also 'by fri', 'yesterday'), times, emails, phone numbers,
    codes such as '5A', 'GR-LT-0423' or a masked NRIC, and the remaining numbers.

    Numbers that are part of a date, time, phone number, code, placeholder, list marker or table row index are not
    counted again as plain numbers, and a year on its own is not a figure.
    """
    facts: list[Fact] = []
    taken = _spans(PLACEHOLDER, text) + _spans(LIST_MARKER, text) + _spans(INLINE_LIST_MARKER, text)
    taken += [m.span(1) for m in TABLE_INDEX_CELL.finditer(text)]
    for pattern in DATE_PATTERNS:
        taken += _spans(pattern, text)
    for mention in find_dates(text):
        resolved = mention.as_date(mention.year or nearest_year(mention.day, mention.month, today))
        if resolved:
            facts.append(Fact("date", resolved.isoformat(), mention.text))
    if resolve_day_words:
        for phrase, day in coming_phrases(text, today) + past_phrases(text, today):
            facts.append(Fact("date", day.isoformat(), phrase))
        for phrase, first, last in span_phrases(text, today):  # A period must show its first and last day.
            facts += [Fact("date", first.isoformat(), phrase), Fact("date", last.isoformat(), phrase)]
    for kind, pattern in (("email", EMAIL_PATTERN), ("phone", PHONE_PATTERN), ("time", TIME_PATTERN)):
        for match in pattern.finditer(text):
            if _inside(match.span(), taken):
                continue
            taken.append(match.span())
            if kind == "email":
                value = match.group(0).lower()
            elif kind == "phone":
                value = re.sub(r"\D", "", match.group(0))[-8:]
            else:
                value = _time_value(match)
            facts.append(Fact(kind, value, match.group(0).strip()))
    for match in CODE_PATTERN.finditer(text):
        # Not codes: "3rd", "15k", "10am", "2hrs", and a number joined to its unit ("2-hour", "30-day").
        if _inside(match.span(), taken) or re.fullmatch(r"\d+(?:st|nd|rd|th|k|K|am|pm|hrs?|mins?|-[a-z]+)", match.group(0)):
            continue
        taken.append(match.span())
        code = match.group(0).strip("*")
        facts.append(Fact("code", code.lower(), code))
    for match in NUMBER_PATTERN.finditer(text):
        if _inside(match.span(), taken):
            continue
        value = _number_value(match)
        if not match.group(4) and match.group(2) is None and MIN_YEAR <= int(float(value)) <= MAX_YEAR and not match.group(3):
            continue  # A year on its own ("in 2027").
        following = FOLLOWING_WORD.match(text, match.end())  # "3" alone means little in a message; "3 users" does.
        word = following.group(0) if following and following.group(0).strip().lower() not in LINKING_WORDS else ""
        facts.append(Fact("number", value, (match.group(0) + word).strip()))
    return facts


def _values(facts: list[Fact]) -> set[tuple[str, str]]:
    """The (kind, value) pairs of a list of facts, for comparing two texts."""
    pairs = {(f.kind, f.value) for f in facts}
    # A time written '10am' in the notes may appear as a plain '10' in a range ('10 to 12pm'), and a phone
    # number's digits as a plain number; numbers inside these count as given too.
    for fact in facts:
        if fact.kind in ("time", "phone", "code"):
            pairs |= {("number", str(int(n))) for n in re.findall(r"\d+", fact.value)}
        if fact.kind == "time":
            pairs.add(("number", fact.value.split(":")[0]))
        if fact.kind == "number" and re.fullmatch(r"\d{1,3}(?:\.\d{3})+", fact.text.split()[0]):
            pairs.add(("number", fact.text.split()[0].replace(".", "")))  # "SGD 2.600" written for 2,600.
    return pairs


def ungrounded_numbers(document: str, sources: list[str], today: date, extra_allowed: str = "") -> list[str]:
    """Numbers, times, codes and contacts in the document that the user never gave, as written in the document.

    extra_allowed is text whose numbers are fine too (the organisation's name, the template's own wording).
    Dates are left to the date check, which knows about relative words and years.
    """
    given = _values(extract_facts(" ".join(sources) + "\n" + extra_allowed, today))
    flagged: list[str] = []
    for fact in extract_facts(document, today, resolve_day_words=False):
        if fact.kind == "date" or fact.text in flagged:
            continue
        readings = {(fact.kind, fact.value)}
        if fact.kind == "number":  # A number may also be '2.600' written for 2,600.
            readings |= {pair for pair in _values([fact]) if pair[0] == "number"}
        if not readings & given:
            flagged.append(fact.text)
    return flagged


def missing_facts(document: str, notes: str, today: date, ignore: list[str] | None = None,
                  language: str = "English") -> list[str]:
    """Facts in the notes that the draft leaves out, as written in the notes.

    ignore lists text in the notes that should not be copied (an instruction to an AI pasted inside them).
    A date counts as present in any format; a number also counts if the draft has the same digits in a code,
    time or phone number ('ext 6421' kept as '6421'). In English documents, names the notes capitalise with a
    title ('Ms Wendy Teo') or as a company ('CleanCo Services Pte Ltd') must appear too; other languages may
    rightly translate titles, so names are not checked there.
    """
    for text in ignore or []:
        notes = notes.replace(text, " ")
    present = _values(extract_facts(document, today, resolve_day_words=False))
    if re.search(r"\b(?:one|a single)\b", document, re.IGNORECASE):  # "one resignation" for "1 resignation".
        present.add(("number", "1"))
    missing: list[str] = []
    for fact in extract_facts(notes, today):
        if (fact.kind, fact.value) not in present and fact.text not in missing:
            missing.append(fact.text)
    if language == "English":
        lower = " ".join(document.lower().split())
        for pattern in (PERSON_PATTERN, COMPANY_PATTERN):
            for match in pattern.finditer(notes):
                name = " ".join(match.group("name").split())
                if name.lower() not in lower and match.group(0).strip() not in missing:
                    missing.append(match.group(0).strip())
    return missing


CONTEXT_CHARS = 50


def in_context(fact_text: str, notes: str) -> str:
    """A missing fact with the words around it in the notes, so the fix knows where it belongs:
    "9.40am (from: 'seen today at 9.40am at the clinic')"."""
    position = notes.find(fact_text)
    if position < 0:
        return fact_text
    start = max(notes.rfind("\n", 0, position) + 1, position - CONTEXT_CHARS)
    end_line = notes.find("\n", position)
    end = min(end_line if end_line >= 0 else len(notes), position + len(fact_text) + CONTEXT_CHARS)
    snippet = " ".join(notes[start:end].split())
    return f"{fact_text} (from: '{snippet}')" if snippet != fact_text else fact_text
