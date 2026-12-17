"""Privacy helpers: mask Singapore NRIC/FIN numbers before text is sent to the AI, stored or logged."""

import logging
import re

# Singapore NRIC/FIN: prefix letter S, T, F, G or M, seven digits, checksum letter (e.g. S1234567D).
# Also accepted: spaces or hyphens between the parts (S 1234567 D, S-1234567-D) and full-width
# characters typed with a Chinese keyboard (Ｓ１２３４５６７Ｄ). Lookarounds are used instead of \b
# because Chinese characters count as word characters (身份证S1234567D号 has no word boundary).
_LETTER = "[STFGMＳＴＦＧＭ]"
_DIGIT = "[0-9０-９]"
_CHECK = "[A-ZＡ-Ｚ]"
_SEP = r"[ \-－]?"
NRIC_PATTERN = re.compile(
    rf"(?<![A-Za-z0-9Ａ-Ｚａ-ｚ０-９])({_LETTER}){_SEP}({_DIGIT}{{4}})({_DIGIT}{{3}}){_SEP}({_CHECK})(?![A-Za-z0-9Ａ-Ｚａ-ｚ０-９])",
    re.IGNORECASE,
)
_FULL_WIDTH = str.maketrans({chr(c): chr(c - 0xFEE0) for c in range(0xFF10, 0xFF5B)})  # Ａ->A, ０->0


def _masked(match: re.Match) -> str:
    """Keep only the prefix, the last three digits and the check letter, in plain ASCII."""
    prefix, _, last3, check = (g.translate(_FULL_WIDTH) for g in match.groups())
    return f"{prefix.upper()}****{last3}{check.upper()}"


def mask_nric(text: str) -> str:
    """Replace every NRIC/FIN with a masked form that keeps only the last 3 digits and letter (S****567D)."""
    return NRIC_PATTERN.sub(_masked, text) if text else text


def install_log_masking() -> None:
    """Mask NRIC/FIN numbers in every log record the app creates (errors can quote the user's text)."""
    original_factory = logging.getLogRecordFactory()
    if getattr(original_factory, "masks_nric", False):
        return  # Already installed.

    def masking_factory(*args, **kwargs) -> logging.LogRecord:
        """Create the record as usual, then replace its message with a masked copy if needed."""
        record = original_factory(*args, **kwargs)
        try:
            message = record.getMessage()
        except Exception:  # A badly formatted log call: leave it for logging to report.
            return record
        masked = mask_nric(message)
        if masked != message:
            record.msg, record.args = masked, None
        return record

    masking_factory.masks_nric = True
    logging.setLogRecordFactory(masking_factory)
