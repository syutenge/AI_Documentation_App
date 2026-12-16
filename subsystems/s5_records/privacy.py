"""Privacy helpers: mask Singapore NRIC/FIN numbers before text is sent to the AI or stored."""

import re

# Singapore NRIC/FIN: prefix letter S, T, F, G or M, seven digits, checksum letter (e.g. S1234567D).
NRIC_PATTERN = re.compile(r"\b([STFGM])(\d{4})(\d{3})([A-Z])\b", re.IGNORECASE)


def mask_nric(text: str) -> str:
    """Replace every NRIC/FIN with a masked form that keeps only the last 3 digits and letter (S****567D)."""
    return NRIC_PATTERN.sub(lambda m: f"{m.group(1).upper()}****{m.group(3)}{m.group(4).upper()}", text)
