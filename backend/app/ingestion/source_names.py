"""Derive a short display name from source text without changing its evidence."""

import re
import unicodedata

EMAIL_SUBJECT = re.compile(r"^(?:subject|asunto)\s*:\s*(.+)$", re.I)
TITLE = re.compile(
    r"^(?:quotation|quote|estimate|proposal|offer|cotizaci[oó]n|presupuesto|propuesta|oferta)\b[\s:#№.–-]*(.*)$",
    re.I,
)
SUPPLIER = re.compile(r"^(?:supplier|vendor|proveedor|oferente|raz[oó]n social)\s*:\s*(.+)$", re.I)


def display_name(value: str) -> str:
    printable = "".join(char for char in value if unicodedata.category(char)[0] != "C")
    return " ".join(printable.split())[:160].rstrip()


def source_title(content: str) -> str | None:
    lines = [display_name(line) for line in content[:8000].splitlines()]
    headings = [line for line in lines if line][:24]
    for pattern in (EMAIL_SUBJECT, TITLE, SUPPLIER):
        for line in headings:
            match = pattern.fullmatch(line)
            if match and match[1].strip():
                return line if pattern is TITLE else match[1].strip()
    return None


def corroborated_name(value: str, excerpts: list[str]) -> str | None:
    name = display_name(value)
    if not name or not any(char.isalpha() for char in name):
        return None
    # Return the source spelling, with whitespace and control characters normalized.
    for excerpt in excerpts:
        normalized = " ".join("".join(char for char in excerpt
                                      if char.isspace() or unicodedata.category(char)[0] != "C").split())
        match = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", normalized, re.IGNORECASE)
        if match:
            return match[0]
    return None
