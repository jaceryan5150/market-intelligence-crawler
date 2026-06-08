"""
Data normalization — phone, address, name dedup.

Ensures "(555) 123-4567" and "555.123.4567" resolve to the same key.
"""

from __future__ import annotations

import re


def normalize_phone(phone: str | None) -> str | None:
    """Strip to digits only. Returns None if < 10 digits."""
    if not phone:
        return None
    digits = re.sub(r"\D", "", phone)
    # Strip leading 1 for US numbers
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    return digits if len(digits) >= 10 else None


def normalize_name(name: str) -> str:
    """Lowercase, strip common suffixes for fuzzy matching."""
    n = name.lower().strip()
    # Remove common business suffixes
    for suffix in [" llc", " inc", " corp", " co", " ltd", " company", " enterprises"]:
        if n.endswith(suffix):
            n = n[: -len(suffix)].strip()
    # Remove punctuation
    n = re.sub(r"[^\w\s]", "", n)
    # Collapse whitespace
    n = re.sub(r"\s+", " ", n).strip()
    return n


def normalize_address(address: str | None) -> str | None:
    """Standardize address for dedup comparison."""
    if not address:
        return None
    a = address.lower().strip()
    # Standard abbreviations
    replacements = {
        " street": " st",
        " avenue": " ave",
        " boulevard": " blvd",
        " drive": " dr",
        " road": " rd",
        " lane": " ln",
        " court": " ct",
        " place": " pl",
        " suite ": " ste ",
        " unit ": " # ",
    }
    for full, abbr in replacements.items():
        a = a.replace(full, abbr)
    return a


def fuzzy_name_match(name1: str, name2: str) -> float:
    """Jaro-Winkler similarity between two normalized names. Returns 0-1."""
    s1 = normalize_name(name1)
    s2 = normalize_name(name2)
    if s1 == s2:
        return 1.0
    return _jaro_winkler(s1, s2)


def _jaro_winkler(s1: str, s2: str, p: float = 0.1) -> float:
    """Jaro-Winkler distance. Higher = more similar."""
    if not s1 or not s2:
        return 0.0

    max_dist = max(len(s1), len(s2)) // 2 - 1
    if max_dist < 0:
        max_dist = 0

    s1_matches = [False] * len(s1)
    s2_matches = [False] * len(s2)
    matches = 0
    transpositions = 0

    for i in range(len(s1)):
        start = max(0, i - max_dist)
        end = min(i + max_dist + 1, len(s2))
        for j in range(start, end):
            if s2_matches[j] or s1[i] != s2[j]:
                continue
            s1_matches[i] = True
            s2_matches[j] = True
            matches += 1
            break

    if matches == 0:
        return 0.0

    k = 0
    for i in range(len(s1)):
        if not s1_matches[i]:
            continue
        while not s2_matches[k]:
            k += 1
        if s1[i] != s2[k]:
            transpositions += 1
        k += 1

    jaro = (matches / len(s1) + matches / len(s2) + (matches - transpositions / 2) / matches) / 3

    # Winkler modification — boost for common prefix
    prefix = 0
    for i in range(min(4, len(s1), len(s2))):
        if s1[i] == s2[i]:
            prefix += 1
        else:
            break

    return jaro + prefix * p * (1 - jaro)
