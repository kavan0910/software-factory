"""Input guardrails: mask personal data before any text reaches a model.

Every agent call goes through `run_agent`, which passes its inputs through `mask_inputs` first, so the ticket, the
creator's answers, steering notes, artifact comments and retrieved knowledge are all covered by one choke point. The
same masker runs on uploaded documents before they are chunked, so the vector store never holds the raw values either.

A match is replaced by a stable placeholder (`[EMAIL_1]`): the same value gets the same placeholder within one call,
so the model can still reason that two sentences are about the same address without seeing it. Only counts per kind are
ever logged, never the values.

This is pattern based and deliberately conservative: structured identifiers (email, phone, SSN, card numbers with a
Luhn check, IBAN, IP addresses, dates of birth, credentials in URLs, passwords and tokens) are caught reliably. Names
and street addresses in free text are best effort (a cue such as "my name is", "Mr.", "Name:", or a street suffix is
required), because telling a person's name from a product name needs a language model, and sending the text to one to
decide is what this module exists to avoid.
"""

from __future__ import annotations

import bisect
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from .retention import SECRET_SHAPES

ALL_KINDS = (
    "email",
    "phone",
    "ssn",
    "credit_card",
    "iban",
    "ip",
    "dob",
    "url_credentials",
    "secret",
    "name",
    "address",
)

# Inputs that carry source code or tool output verbatim. Masking them would corrupt edit anchors (a Dev edit finds its
# `old` text in the file), and they are repo content, not the creator's personal data.
DEFAULT_SKIP_KEYS = (
    "files",
    "patterns",
    "diff",
    "failing_evidence",
    "suites",
    "changed_files",
    "previous_spec",
    "uses",
    "used_by",
)


def _luhn(digits: str) -> bool:
    total = 0
    for i, ch in enumerate(reversed(digits)):
        n = int(ch)
        if i % 2:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _iban_ok(raw: str) -> bool:
    s = re.sub(r"\s", "", raw).upper()
    if not 15 <= len(s) <= 34:
        return False
    moved = s[4:] + s[:4]
    num = "".join(str(int(c, 36)) for c in moved)
    return int(num) % 97 == 1


def _ip_ok(raw: str) -> bool:
    parts = [int(p) for p in raw.split(".")]
    if any(p > 255 for p in parts):
        return False
    return parts[0] not in (0, 127)  # loopback and "any" are not about a person


def _card_ok(raw: str) -> bool:
    digits = re.sub(r"[ -]", "", raw)
    return 13 <= len(digits) <= 19 and _luhn(digits)


@dataclass(frozen=True)
class Detector:
    kind: str
    rx: re.Pattern[str]
    ok: Callable[[str], bool] | None = None
    group: int = 0  # which capture group is the sensitive part (a cue word before it is kept)


_NAME = r"[A-Z][a-z]+(?:[-'][A-Z][a-z]+)?"
DETECTORS: tuple[Detector, ...] = (
    Detector("url_credentials", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@]+:[^\s/@]+@[^\s/]+", re.I)),
    Detector(
        "secret", re.compile(r"(?i)\b(?:password|passwd|pwd|secret|api[_-]?key|token)\b\s*[:=]\s*(\S{4,})"), None, 1
    ),
    *[Detector("secret", rx) for rx in SECRET_SHAPES],
    Detector("email", re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}\b")),
    Detector("ssn", re.compile(r"(?<![\d-])(?!000|666|9\d\d)\d{3}-(?!00)\d{2}-(?!0000)\d{4}(?![\d-])")),
    Detector("iban", re.compile(r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b"), _iban_ok),
    Detector("credit_card", re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])"), _card_ok),
    Detector(
        "dob",
        re.compile(
            r"(?i)\b(?:dob|date of birth|born(?: on)?|birth ?date)\b\s*[:\-]?\s*"
            r"(\d{1,4}[/.-]\d{1,2}[/.-]\d{1,4}|[A-Za-z]{3,9}\.? \d{1,2},? \d{4}|\d{1,2} [A-Za-z]{3,9}\.? \d{4})"
        ),
        None,
        1,
    ),
    Detector(
        "phone",
        re.compile(
            r"(?<![\w.:/-])(?<!\d[ .-])(?:\+\d{1,3}[ .-]?)?(?:\(\d{2,4}\)[ .-]?|\d{2,4}[ .-])\d{3,4}[ .-]\d{3,4}"
            r"(?![\w-]|[ .-]\d)"
            r"|(?<![\w.:/-])\+\d{10,14}(?!\w)"
        ),
    ),
    Detector("ip", re.compile(r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"), _ip_ok),
    Detector(
        "name",
        re.compile(rf"(?i:\bmy name is |\bname\s*:\s*|\b(?:Mr|Mrs|Ms|Miss|Dr|Prof)\.? )({_NAME}(?: {_NAME}){{0,2}})"),
        lambda s: bool(re.match(_NAME, s)),
        1,
    ),
    Detector(
        "address",
        re.compile(
            r"\b\d{1,5} (?:[A-Z][a-z]+ ){1,3}"
            r"(?:Street|St|Road|Rd|Avenue|Ave|Boulevard|Blvd|Lane|Ln|Drive|Dr|Court|Ct|Way)\b\.?"
            r"(?:,? (?:Apt|Suite|Unit|#) ?\w+)?"
        ),
    ),
)


@dataclass
class Report:
    counts: dict[str, int] = field(default_factory=dict)

    @property
    def total(self) -> int:
        return sum(self.counts.values())

    def add(self, kind: str, n: int = 1) -> None:
        self.counts[kind] = self.counts.get(kind, 0) + n

    def merge(self, other: Report) -> None:
        for k, n in other.counts.items():
            self.add(k, n)


class Masker:
    """Masks text with stable placeholders. One instance = one placeholder numbering (one agent call, one document)."""

    def __init__(self, kinds: Iterable[str] = ALL_KINDS, allow: Iterable[str] = ()):
        wanted = set(kinds)
        unknown = wanted - set(ALL_KINDS)
        if unknown:
            raise ValueError(f"unknown guardrail kinds: {sorted(unknown)}")
        self.detectors = [d for d in DETECTORS if d.kind in wanted]
        self.allow = [re.compile(a) for a in allow]
        self._tokens: dict[tuple[str, str], str] = {}
        self._next: dict[str, int] = {}
        self.report = Report()

    def _token(self, kind: str, value: str) -> str:
        key = (kind, value.strip().lower())
        if key not in self._tokens:
            self._next[kind] = self._next.get(kind, 0) + 1
            self._tokens[key] = f"[{kind.upper()}_{self._next[kind]}]"
        return self._tokens[key]

    def find(self, text: str) -> list[tuple[int, int, str]]:
        """Non-overlapping (start, end, kind) spans; an earlier detector in DETECTORS wins an overlap."""
        spans: list[tuple[int, int, str]] = []  # kept sorted and apart, so only the two neighbours can overlap
        for d in self.detectors:
            for m in d.rx.finditer(text):
                if d.group and m.group(d.group) is None:
                    continue
                start, end = m.span(d.group)
                value = text[start:end]
                if d.ok and not d.ok(value):
                    continue
                if any(a.fullmatch(value) for a in self.allow):
                    continue
                i = bisect.bisect_left(spans, (start,))
                if (i and spans[i - 1][1] > start) or (i < len(spans) and spans[i][0] < end):
                    continue
                spans.insert(i, (start, end, d.kind))
        return spans

    def mask(self, text: str) -> str:
        if not text:
            return text
        out, last = [], 0
        for start, end, kind in self.find(text):
            out.append(text[last:start])
            out.append(self._token(kind, text[start:end]))
            self.report.add(kind)
            last = end
        out.append(text[last:])
        return "".join(out)

    def mask_obj(self, obj, skip_keys: Iterable[str] = ()):
        """The same structure with every string value masked (dict keys are left alone)."""
        skip = set(skip_keys)
        if isinstance(obj, str):
            return self.mask(obj)
        if isinstance(obj, dict):
            return {k: (v if k in skip else self.mask_obj(v, skip)) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.mask_obj(v, skip) for v in obj]
        if isinstance(obj, tuple):
            return tuple(self.mask_obj(v, skip) for v in obj)
        return obj


def mask_inputs(inputs: dict, spec) -> tuple[dict, Report]:
    """The guardrail for an agent call. `spec` is config.GuardrailSpec. Returns the (possibly unchanged) inputs."""
    if not spec.enabled:
        return inputs, Report()
    m = Masker(spec.kinds, spec.allow)
    return m.mask_obj(inputs, set(DEFAULT_SKIP_KEYS) | set(spec.skip_keys)), m.report
