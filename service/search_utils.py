"""Shared, dependency-free helpers for author-aware audio search.

Catalogue APIs spell people differently: "Allard, Harry", "Harry G. Allard"
and "Harry Allard" all name the same writer.  Compare normalised name tokens
instead of raw display strings so an author-only search is not defeated by
punctuation, accents, name order, or an extra middle initial.
"""

from __future__ import annotations

import re
import unicodedata


def normalize_words(text) -> str:
    """Case-fold, remove accents, and reduce punctuation to single spaces."""
    value = unicodedata.normalize("NFKD", str(text or ""))
    value = "".join(ch for ch in value if not unicodedata.combining(ch))
    return re.sub(r"[\W_]+", " ", value.casefold()).strip()


def normalize_search_field(value) -> str:
    """The two public search modes: title-or-author, and author only."""
    if str(value or "").strip().lower() in (
        "author", "authors", "creator", "creators",
    ):
        return "author"
    return "auto"


def contains_all_words(text, query) -> bool:
    """True when every word of *query* occurs in *text* after normalisation."""
    words = set(normalize_words(text).split())
    wanted = normalize_words(query).split()
    return bool(words and wanted) and all(word in words for word in wanted)


def author_matches(author, query) -> bool:
    """True when every word of *query* names *author*.

    Extra words in the catalogue value are fine (middle initials, co-authors,
    suffixes), but a different first name must not pass.  That keeps
    "Harry Allard" from also returning books by "Harriet Allard".
    """
    return contains_all_words(author, query)


def author_relevance(author, query) -> float:
    """0 for a non-match; high scores for exact and full-name author matches."""
    value = normalize_words(author)
    wanted = normalize_words(query)
    if not value or not wanted or not author_matches(author, query):
        return 0.0
    if value == wanted:
        return 100.0
    if f" {wanted} " in f" {value} ":
        return 92.0
    return 82.0
