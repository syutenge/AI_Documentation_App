"""Finding dates in text, in the ways people in Singapore write them, so code can check the AI's dates.

Recognised: 24 December 2026, 24 Dec, December 24, 2026, 24/12/2026, 24/12, 2026-12-24,
2026年12月24日, 12月24日, 十二月二十四日, 24 Disember 2026 (Malay), and relative words such as
"today", "fri", "next week", 明天, 下周, esok and minggu depan.
"""

import re
from dataclasses import dataclass
from datetime import date, timedelta

# Month names: English (full and short) and Malay.
MONTH_NUMBERS = {
    "january": 1, "jan": 1, "januari": 1,
    "february": 2, "feb": 2, "februari": 2,
    "march": 3, "mar": 3, "mac": 3,
    "april": 4, "apr": 4,
    "may": 5, "mei": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7, "julai": 7,
    "august": 8, "aug": 8, "ogos": 8, "ogo": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10, "oktober": 10, "okt": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12, "disember": 12, "dis": 12,
}
ENGLISH_MONTHS = ["January", "February", "March", "April", "May", "June", "July",
                  "August", "September", "October", "November", "December"]
MALAY_MONTHS = ["Januari", "Februari", "Mac", "April", "Mei", "Jun", "Julai",
                "Ogos", "September", "Oktober", "November", "Disember"]
MALAY_WEEKDAYS = ["Isnin", "Selasa", "Rabu", "Khamis", "Jumaat", "Sabtu", "Ahad"]
CHINESE_WEEKDAYS = ["一", "二", "三", "四", "五", "六", "日"]


def written_date(day: date, language: str = "English", weekday: bool = True) -> str:
    """A date as the house style writes it in each language: 'Friday 18 December 2026', '2026年12月18日（星期五）',
    'Jumaat 18 Disember 2026'. Tamil documents use the English form, which Singapore offices also use."""
    if language.startswith("Chinese"):
        return f"{day.year}年{day.month}月{day.day}日" + (f"（星期{CHINESE_WEEKDAYS[day.weekday()]}）" if weekday else "")
    if language == "Bahasa Melayu":
        return (f"{MALAY_WEEKDAYS[day.weekday()]} " if weekday else "") + f"{day.day} {MALAY_MONTHS[day.month - 1]} {day.year}"
    return (f"{day:%A} " if weekday else "") + f"{day.day} {ENGLISH_MONTHS[day.month - 1]} {day.year}"


_MONTH = "(" + "|".join(sorted(MONTH_NUMBERS, key=len, reverse=True)) + r")\.?"
_DAY = r"(\d{1,2})(?:st|nd|rd|th)?"
_YEAR = r"(?:,?\s+(\d{4}))?"
_CN_NUMBER = "[0-9０-９一二两三四五六七八九十〇零]+"

DAY_MONTH_PATTERN = re.compile(rf"(?<![\w/]){_DAY}\s+(?:of\s+)?{_MONTH}{_YEAR}(?![\w/])", re.IGNORECASE)
MONTH_DAY_PATTERN = re.compile(rf"(?<![\w/]){_MONTH}\s+{_DAY}{_YEAR}(?![\w/])", re.IGNORECASE)
ISO_PATTERN = re.compile(r"(?<![\d/.-])(\d{4})-(\d{1,2})-(\d{1,2})(?!\d|[/.-]\d)")
NUMERIC_WITH_YEAR_PATTERN = re.compile(r"(?<![\d/.-])(\d{1,2})[/.-](\d{1,2})[/.-](\d{4}|\d{2})(?!\d|[/.-]\d)")
NUMERIC_SHORT_PATTERN = re.compile(r"(?<![\d/.-])(\d{1,2})/(\d{1,2})(?!\d|[/.-]\d)")  # 24/12 (slash only: "1.5" is a number)
# Ranges that name the month once: "24 to 26 Dec", "24-26 December 2026", "Dec 24 to 26", "12月24日至26日".
_TO = r"\s*(?:-|–|—|to|until|till|through|hingga|sehingga|sampai)\s*"
DAY_RANGE_PATTERN = re.compile(rf"(?<![\w/]){_DAY}{_TO}{_DAY}\s+(?:of\s+)?{_MONTH}{_YEAR}(?![\w/])", re.IGNORECASE)
MONTH_RANGE_PATTERN = re.compile(rf"(?<![\w/]){_MONTH}\s+{_DAY}{_TO}{_DAY}{_YEAR}(?![\w/])", re.IGNORECASE)
CHINESE_RANGE_PATTERN = re.compile(
    rf"(?:([0-9０-９]{{4}})\s*年\s*)?({_CN_NUMBER})\s*月\s*({_CN_NUMBER})\s*[日号號]?\s*(?:至|到|-|–|—|~|～)\s*({_CN_NUMBER})\s*[日号號]")
CHINESE_PATTERN = re.compile(rf"(?:([0-9０-９]{{4}})\s*年\s*)?({_CN_NUMBER})\s*月\s*({_CN_NUMBER})\s*[日号號]")

_CN_DIGITS = {"〇": 0, "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}

# Relative words, per language. Weekdays are resolved to the next 14 days.
RELATIVE_DAYS_AHEAD = 14
WEEKDAY_WORDS = [  # Monday first, matching date.weekday()
    ["monday", "mon", "isnin", "星期一", "周一", "礼拜一"],
    ["tuesday", "tue", "tues", "selasa", "星期二", "周二", "礼拜二"],
    ["wednesday", "wed", "rabu", "星期三", "周三", "礼拜三"],
    ["thursday", "thu", "thur", "thurs", "khamis", "星期四", "周四", "礼拜四"],
    ["friday", "fri", "jumaat", "星期五", "周五", "礼拜五"],
    ["saturday", "sat", "sabtu", "星期六", "周六", "礼拜六"],
    ["sunday", "sun", "ahad", "星期日", "星期天", "周日", "礼拜天"],
]
TODAY_WORDS = ["today", "hari ini", "今天", "今日"]
TOMORROW_WORDS = ["tomorrow", "esok", "明天", "明日"]
YESTERDAY_WORDS = ["yesterday", "semalam", "昨天", "昨日"]
LAST_WEEK_WORDS = ["last week", "minggu lepas", "上周", "上星期", "上个星期", "上礼拜"]
NEXT_WEEK_WORDS = ["next week", "minggu depan", "下周", "下星期", "下个星期", "下礼拜"]


@dataclass(frozen=True)
class DateMention:
    """A date found in text. year is None when the text did not say (e.g. '24 Dec')."""

    text: str
    day: int
    month: int
    year: int | None

    def as_date(self, fallback_year: int) -> date | None:
        """The calendar date, using fallback_year when no year was written; None if impossible (31 February)."""
        try:
            return date(self.year or fallback_year, self.month, self.day)
        except ValueError:
            return None


def _chinese_number(text: str) -> int | None:
    """Convert 24, ２４ or 二十四 to 24; None if it is not a number."""
    ascii_digits = text.translate({ord(c): ord("0") + i for i, c in enumerate("０１２３４５６７８９")})
    if ascii_digits.isdigit():
        return int(ascii_digits)
    if "十" in text:
        tens, _, ones = text.partition("十")
        tens_value = _CN_DIGITS.get(tens, None) if tens else 1
        ones_value = _CN_DIGITS.get(ones, None) if ones else 0
        return None if tens_value is None or ones_value is None else tens_value * 10 + ones_value
    return _CN_DIGITS.get(text) if len(text) == 1 else None


def _full_year(text: str | None) -> int | None:
    """'2026' -> 2026, '26' -> 2026, None -> None."""
    if not text:
        return None
    value = int(text.translate({ord(c): ord("0") + i for i, c in enumerate("０１２３４５６７８９")}))
    return value + 2000 if value < 100 else value


def find_dates(text: str, include_short_numeric: bool = True) -> list[DateMention]:
    """Find every date written in the text, without double-counting overlapping matches.

    include_short_numeric adds forms like '24/12' (useful in requests; in documents it is skipped,
    because the house style always writes dates out in full).
    """
    found: list[tuple[int, int, DateMention]] = []

    def add(match: re.Match, day: int | None, month: int | None, year: int | None) -> None:
        """Record a match unless it overlaps one already found or is not a real day/month."""
        if day is None or month is None or not (1 <= month <= 12 and 1 <= day <= 31):
            return
        start, end = match.span()
        if any(start < e and s < end for s, e, _ in found):
            return
        found.append((start, end, DateMention(match.group(0).strip(), day, month, year)))

    def add_range(match: re.Match, first: int | None, last: int | None, month: int | None, year: int | None) -> None:
        """Record both ends of a range written with one month ('24 to 26 Dec')."""
        if None in (first, last, month) or not (1 <= month <= 12 and 1 <= first <= 31 and 1 <= last <= 31):
            return
        start, end = match.span()
        if any(start < e and s < end for s, e, _ in found):
            return
        found.append((start, start, DateMention(match.group(0).strip(), first, month, year)))
        found.append((start, end, DateMention(match.group(0).strip(), last, month, year)))

    for m in CHINESE_RANGE_PATTERN.finditer(text):
        add_range(m, _chinese_number(m.group(3)), _chinese_number(m.group(4)), _chinese_number(m.group(2)), _full_year(m.group(1)))
    for m in DAY_RANGE_PATTERN.finditer(text):
        add_range(m, int(m.group(1)), int(m.group(2)), MONTH_NUMBERS[m.group(3).lower()], _full_year(m.group(4)))
    for m in MONTH_RANGE_PATTERN.finditer(text):
        add_range(m, int(m.group(2)), int(m.group(3)), MONTH_NUMBERS[m.group(1).lower()], _full_year(m.group(4)))
    for m in CHINESE_PATTERN.finditer(text):
        add(m, _chinese_number(m.group(3)), _chinese_number(m.group(2)), _full_year(m.group(1)))
    for m in ISO_PATTERN.finditer(text):
        add(m, int(m.group(3)), int(m.group(2)), int(m.group(1)))
    for m in DAY_MONTH_PATTERN.finditer(text):
        add(m, int(m.group(1)), MONTH_NUMBERS[m.group(2).lower()], _full_year(m.group(3)))
    for m in MONTH_DAY_PATTERN.finditer(text):
        add(m, int(m.group(2)), MONTH_NUMBERS[m.group(1).lower()], _full_year(m.group(3)))
    numeric = [(NUMERIC_WITH_YEAR_PATTERN, True)] + ([(NUMERIC_SHORT_PATTERN, False)] if include_short_numeric else [])
    for pattern, has_year in numeric:
        for m in pattern.finditer(text):
            first, second = int(m.group(1)), int(m.group(2))
            # Singapore writes day/month; if that is impossible but month/day works, it was US style.
            day, month = (second, first) if first <= 12 < second else (first, second)
            add(m, day, month, _full_year(m.group(3)) if has_year else None)
    return [mention for _, _, mention in sorted(found, key=lambda item: item[0])]


def nearest_year(day: int, month: int, today: date) -> int:
    """The year that puts this day and month closest to today (so '5 Jan' in December means next January)."""
    candidates = []
    for year in (today.year - 1, today.year, today.year + 1):
        try:
            candidates.append((abs((date(year, month, day) - today).days), year))
        except ValueError:  # 29 February in a non-leap year
            continue
    return min(candidates)[1] if candidates else today.year


def _contains_word(text: str, word: str) -> bool:
    """True if the word appears in the text (whole word for Latin script; anywhere for Chinese)."""
    if word.isascii():
        return re.search(rf"\b{re.escape(word)}\b", text) is not None
    return word in text


def past_phrases(text: str, today: date) -> list[tuple[str, date]]:
    """Phrases pointing back in time ('last saturday', 'yesterday', 上周六, 'sabtu lepas') and the date each means."""
    lower = text.lower()
    found: list[tuple[str, date]] = []
    for word in YESTERDAY_WORDS:
        if _contains_word(lower, word):
            found.append((word, today - timedelta(days=1)))
    for index, names in enumerate(WEEKDAY_WORDS):
        back = (today.weekday() - index) % 7 or 7  # The most recent such day before today.
        for name in names:
            if name.isascii():
                pattern = rf"\b(?:last|this past|past)\s+{re.escape(name)}\b|\b{re.escape(name)}\s+(?:lepas|last week)\b"
            else:
                pattern = rf"上个?(?:周|星期|礼拜)?{re.escape(name[-1])}" if name.startswith(("周", "星期", "礼拜")) else ""
            for match in re.finditer(pattern, lower) if pattern else []:
                found.append((match.group(0), today - timedelta(days=back)))
    # "last Saturday and Sunday": a weekday joined on to a past one is in the past too.
    ascii_names = {name: index for index, names in enumerate(WEEKDAY_WORDS) for name in names if name.isascii()}
    for phrase, _ in list(found):
        start = lower.find(phrase)
        position = start + len(phrase) if start >= 0 else -1
        while position >= 0:
            # Allow a short stretch in the same sentence, e.g. "last saturday 9am to 1pm and sunday".
            joined = re.match(r"[^.!?\n]{0,30}?(?:,|\band\b|&|\bor\b|\bto\b|-)\s*([a-z]+)\b", lower[position:])
            if not joined or joined.group(1) not in ascii_names:
                break
            index = ascii_names[joined.group(1)]
            found.append((joined.group(1), today - timedelta(days=(today.weekday() - index) % 7 or 7)))
            position += joined.end()
    for word in LAST_WEEK_WORDS:
        if _contains_word(lower, word) and not any(word in phrase for phrase, _ in found):
            found.append((word, today - timedelta(days=7)))
    return found


SPAN_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
                "ten": 10, "fourteen": 14}
_SPAN_LENGTH = r"(\d{1,3}|" + "|".join(SPAN_NUMBERS) + r")[\s-]*(?:calendar\s+)?(days?|weeks?)\b"
_SPAN_START = (r"(today|tomorrow|\d{1,2}(?:st|nd|rd|th)?\s+[A-Za-z]{3,9}\.?(?:,?\s+\d{4})?|[A-Za-z]{3,9}\.?\s+\d{1,2}"
               r"(?:st|nd|rd|th)?(?:,?\s+\d{4})?|\d{1,2}/\d{1,2}(?:/\d{2,4})?)")
_SPAN_FROM = r"(?:starting(?:\s+from)?|from|beginning|commencing|w\.?e\.?f\.?|with effect from)"
# "2 days starting today", "3 days' MC from 4 Jan", "1 week of leave from tomorrow".
# Up to three words may sit between the length and the start ("3 days annual leave from 5 jan").
SPAN_LENGTH_FIRST = re.compile(rf"\b{_SPAN_LENGTH}(?:['\u2019])?(?:\s+(?!from\b|starting\b|within\b)[a-z']+){{0,3}}?\s*,?\s*"
                               rf"{_SPAN_FROM}\s+{_SPAN_START}", re.IGNORECASE)
# "from 4 Jan for 3 days", "starting today for 2 days".
SPAN_START_FIRST = re.compile(rf"\b{_SPAN_FROM}\s+{_SPAN_START}\s*,?\s+for\s+{_SPAN_LENGTH}", re.IGNORECASE)


def span_phrases(text: str, today: date) -> list[tuple[str, date, date]]:
    """Periods given as a length and a start ('2 days starting today'), with their first and last day (inclusive).

    Code counts the days, because the model gets it wrong ('2 days starting 17 December' became 17 to 19 December).
    Working days are not counted here: public holidays and weekends need a person.
    """
    found: list[tuple[str, date, date]] = []
    matches = [(m, m.group(1), m.group(2), m.group(3)) for m in SPAN_LENGTH_FIRST.finditer(text)]
    matches += [(m, m.group(2), m.group(3), m.group(1)) for m in SPAN_START_FIRST.finditer(text)]
    for match, length, unit, start_text in matches:
        if re.search(r"\bwithin\s*$", text[:match.start()], re.IGNORECASE):
            continue  # "within 5 days from today" is a deadline, not a period of leave.
        start_word = start_text.lower()
        if start_word in ("today", "tomorrow"):
            start = today + timedelta(days=0 if start_word == "today" else 1)
        else:
            mentions = find_dates(start_text)
            if not mentions:
                continue
            start = mentions[0].as_date(mentions[0].year or nearest_year(mentions[0].day, mentions[0].month, today))
            if start is None:
                continue
        count = int(length) if length.isdigit() else SPAN_NUMBERS[length.lower()]
        days = count * (7 if unit.lower().startswith("week") else 1)
        if 1 <= days <= 366:
            found.append((match.group(0).strip(), start, start + timedelta(days=days - 1)))
    return found


def relative_dates(text: str, today: date) -> set[date]:
    """Dates the text refers to with words such as 'today', 'tomorrow', 'next week', 'fri', 'last sat', 明天 or esok."""
    lower = text.lower()
    found: set[date] = set()
    if any(_contains_word(lower, w) for w in TODAY_WORDS):
        found.add(today)
    if any(_contains_word(lower, w) for w in TOMORROW_WORDS):
        found.add(today + timedelta(days=1))
    if any(_contains_word(lower, w) for w in NEXT_WEEK_WORDS):
        found.add(today + timedelta(days=7))
    past = past_phrases(lower, today)
    found.update(day for _, day in past)
    for _, first, last in span_phrases(text, today):
        found.update({first, last})
    # A weekday on its own means one of the coming two weeks; "last Saturday" is in the past and does not count.
    remaining = lower
    for phrase, _ in past:
        remaining = re.sub(rf"(?<![a-z]){re.escape(phrase)}(?![a-z])", " ", remaining, count=1)
    for offset in range(1, RELATIVE_DAYS_AHEAD + 1):
        day = today + timedelta(days=offset)
        if any(_contains_word(remaining, w) for w in WEEKDAY_WORDS[day.weekday()]):
            found.add(day)
    return found


# Words before a weekday that point to the coming one ("by fri", "next wed"). A weekday on its own is left to the
# calendar, because in notes it often means a day just past ("downtime on sun morning").
COMING_WEEKDAY_CUES = ["by", "next", "this", "this coming", "coming", "on or before", "before", "until", "till", "due",
                       "depan", "ini", "下", "这", "这个", "本"]


def coming_phrases(text: str, today: date) -> list[tuple[str, date]]:
    """Phrases pointing to a coming day, with their dates: 'tomorrow', 'by fri', 'next wed', 'next week', 明天.

    'next <weekday>' means the coming one (said on a Thursday, 'next wed' is six days away), as Singapore offices
    usually mean it. 'next week' on its own means the same weekday a week from today ('same time next week').
    """
    lower = text.lower()
    found: list[tuple[str, date]] = []
    for offset in range(1, 8):
        day = today + timedelta(days=offset)
        for word in WEEKDAY_WORDS[day.weekday()]:
            gap = "" if any("\u4e00" <= ch <= "\u9fff" for ch in word) else r"\s+"
            cues = "|".join(re.escape(c) for c in sorted(COMING_WEEKDAY_CUES, key=len, reverse=True))
            match = re.search(rf"(?<![a-z])(?:{cues}){gap}{re.escape(word)}(?![a-z])", lower)
            if match:
                found.append((match.group(0), day))
                lower = lower.replace(match.group(0), " ", 1)  # So 下周三 is not also read as 下周 ("next week").
                break
    for words, offset in ((TODAY_WORDS, 0), (TOMORROW_WORDS, 1), (NEXT_WEEK_WORDS, 7)):
        found.extend((word, today + timedelta(days=offset)) for word in words if _contains_word(lower, word))
    return found


def written_out(mention: DateMention, today: date, language: str = "English") -> str:
    """Write a date the house-style way, e.g. '24 December 2026' or '2026年12月24日', resolving a missing year."""
    year = mention.year or nearest_year(mention.day, mention.month, today)
    try:
        return written_date(date(year, mention.month, mention.day), language, weekday=False)
    except ValueError:  # 31 February: leave the wording to the date check.
        return f"{mention.day} {ENGLISH_MONTHS[mention.month - 1]} {year}"
