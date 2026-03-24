from __future__ import annotations

import re


def detect_cliches(text: str, blacklist: list[str]) -> list[str]:
    matches: list[str] = []
    for phrase in blacklist:
        normalized = phrase.strip()
        if not normalized:
            continue
        pattern = re.compile(r"\b" + re.escape(normalized) + r"\b", re.IGNORECASE)
        if pattern.search(text):
            matches.append(normalized)
    return matches
