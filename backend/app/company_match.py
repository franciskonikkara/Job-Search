"""Fuzzy-but-conservative company name matching.

The same employer shows up under different names in each source:
  USCIS:     "Amazon Com Services Llc"
  ATS board: "Amazon"
  LinkedIn:  "Amazon Web Services (AWS)"
This module reduces names to a "core" (legal suffixes and generic words
removed) and matches on the full core first, then its first two words, then
its first word when that word is distinctive enough to stand alone.
"""
from __future__ import annotations

import re
from collections import defaultdict
from typing import Generic, Iterable, TypeVar

from .utils import normalize_name

_GENERIC = {
    "the", "com", "services", "service", "solutions", "technologies",
    "technology", "tech", "systems", "software", "labs", "lab", "global",
    "international", "intl", "america", "americas", "north", "us", "usa",
    "incorporated", "enterprises", "enterprise", "consulting", "and", "of",
    "llp", "lp", "pllc", "pc", "na", "n", "a", "s", "de",
}

# First words too common to identify a company on their own.
_NOT_DISTINCTIVE = {
    "american", "national", "united", "first", "general", "new", "south",
    "east", "west", "digital", "advanced", "capital", "data", "cyber",
    "security", "smart", "blue", "red", "green", "bank", "health", "medical",
    "university", "state", "city", "county", "great", "pacific", "atlantic",
    "applied", "integrated", "innovative", "info", "information", "net",
    "cloud", "best", "prime", "premier", "star", "sun", "world", "my", "one",
    "open", "next", "true", "royal", "center", "community", "children",
    "public", "big", "little", "all", "pro", "max", "super", "total",
}

_PARENS = re.compile(r"\([^)]*\)")


def core_tokens(name: str) -> list[str]:
    n = normalize_name(_PARENS.sub(" ", name or ""))
    return [t for t in n.split() if t not in _GENERIC]


def match_keys(name: str) -> list[str]:
    """Keys from most to least specific."""
    toks = core_tokens(name)
    if not toks:
        return []
    keys = [" ".join(toks)]
    if len(toks) > 2:
        keys.append(" ".join(toks[:2]))
    if len(toks) > 1 and len(toks[0]) >= 4 and toks[0] not in _NOT_DISTINCTIVE:
        keys.append(toks[0])
    # Keep order, drop duplicates.
    seen: set[str] = set()
    return [k for k in keys if not (k in seen or seen.add(k))]


T = TypeVar("T")


class CompanyIndex(Generic[T]):
    """Maps company names to items (sponsor rows, contacts, ...)."""

    def __init__(self) -> None:
        self._by_key: dict[str, list[T]] = defaultdict(list)

    def add(self, name: str, item: T) -> None:
        for key in match_keys(name):
            self._by_key[key].append(item)

    def add_all(self, pairs: Iterable[tuple[str, T]]) -> None:
        for name, item in pairs:
            self.add(name, item)

    def lookup(self, name: str) -> list[T]:
        """Items for the most specific key that has any."""
        for key in match_keys(name):
            hits = self._by_key.get(key)
            if hits:
                return hits
        return []
