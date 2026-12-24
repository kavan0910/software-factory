"""When two questions ask the same thing."""

from __future__ import annotations

import re

_STOP = frozenset(
    [
        "a",
        "an",
        "and",
        "are",
        "be",
        "by",
        "do",
        "does",
        "for",
        "from",
        "how",
        "in",
        "include",
        "included",
        "is",
        "it",
        "of",
        "on",
        "or",
        "should",
        "the",
        "their",
        "this",
        "to",
        "what",
        "when",
        "which",
        "who",
        "will",
        "with",
    ]
)


def _content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in _STOP and len(w) > 2}


def new_questions(asked: list, extra: list, overlap: float = 0.5) -> list:
    """`extra` minus any question that mostly repeats one already asked (shared content words / the smaller set)."""
    kept, seen = [], [_content_words(q.text) for q in asked]
    for q in extra:
        w = _content_words(q.text)
        if w and any(s and len(w & s) / min(len(w), len(s)) >= overlap for s in seen):
            continue
        kept.append(q)
        seen.append(w)
    return kept
