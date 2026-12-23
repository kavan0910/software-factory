"""The brevity skill, enforced in code: every comment the factory posts is built here from structured data, with
hard limits. Question comments are built from the question text (and shuffled options) only, so a sealed
prediction can never reach the tracker, and leading wording is detected.
"""

from __future__ import annotations

import random
import re
from difflib import SequenceMatcher

from .schemas import Plan, Spec

MAX_QUESTION_CHARS = 200
MAX_SPEC_LINES = 15
MAX_PLAN_SUBTASKS = 12

# Wording that steers the creator toward an answer (R5.1). A leading question is still posted (after the agent has
# had one chance to reword it), but it is excluded from the prediction hit rate.
LEADING = [
    r"\bright\s*\?\s*$",
    r"\bcorrect\s*\?\s*$",
    r"\bisn'?t it\b",
    r"\bdon'?t you\b",
    r"\bwouldn'?t\b",
    r"\bI (assume|guess|think|suppose)\b",
    r"\bpresumably\b",
    r"\bsurely\b",
    r"\bshould (we|I) just\b",
    r"\b(recommended|by default|the default)\b",
    r"\bokay if\b",
    r"\bfine if\b",
    r"\bjust to confirm\b",
]
_STOP = set(
    [
        "a",
        "an",
        "the",
        "of",
        "to",
        "and",
        "or",
        "in",
        "on",
        "for",
        "with",
        "by",
        "is",
        "are",
        "be",
        "should",
        "will",
        "would",
        "can",
        "it",
        "this",
        "that",
        "what",
        "which",
        "who",
        "when",
        "where",
        "how",
        "do",
        "does",
        "any",
        "all",
        "only",
        "per",
        "each",
        "as",
        "at",
        "from",
    ]
)


def is_leading(question: str) -> bool:
    return any(re.search(p, question, re.I) for p in LEADING)


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9']+", text.lower()) if w not in _STOP]


def leaks_prediction(question: str, predicted: str) -> bool:
    """True when the question text gives away the sealed predicted answer."""
    p, q = _words(predicted), set(_words(question))
    if not p:
        return False
    if len(p) == 1:
        return p[0] in q and len(p[0]) > 3
    return sum(w in q for w in p) / len(p) >= 0.6


def answer_matches(predicted: str, actual: str) -> bool:
    """Phase 1 comparison of a sealed prediction with the creator's reply (a Haiku judge replaces it in Phase 3)."""
    p, a = _words(predicted), set(_words(actual))
    if not p or not a:
        return False
    overlap = sum(w in a for w in p) / len(p)
    return overlap >= 0.6 or SequenceMatcher(None, " ".join(p), " ".join(sorted(a))).ratio() >= 0.75


def shuffled(options: list[str], seed: str) -> list[str]:
    """Options in a stable but meaningless order, with any ranking hint stripped."""
    clean = [re.sub(r"\s*\((recommended|default|preferred)\)\s*", "", o, flags=re.I).strip() for o in options]
    rnd = random.Random(seed)
    rnd.shuffle(clean)
    return clean


def questions_comment(questions: list[tuple[str, list[str]]], round_no: int) -> str:
    head = (
        'A few questions before we build this. Reply with the numbers, e.g. "1. …".'
        if round_no == 1
        else "Thanks. A follow-up before the spec:"
    )
    lines = [head]
    for i, (text, options) in enumerate(questions, 1):
        text = text.strip()
        if len(text) > MAX_QUESTION_CHARS:
            text = text[: MAX_QUESTION_CHARS - 1].rstrip() + "…"
        lines.append(f"{i}. {text}")
        if options:
            lines.append("   Options: " + " / ".join(options))
    return "\n".join(lines)


def render_spec(spec: Spec) -> list[str]:
    lines = [f"Spec: {spec.summary}", "Acceptance criteria:"]
    lines += [f"{i}. Given {c.given}, when {c.when}, then {c.then}." for i, c in enumerate(spec.criteria, 1)]
    if spec.abuse_cases:
        lines.append("Must be refused:")
        lines += [f"- {a}" for a in spec.abuse_cases]
    if spec.assumptions:
        lines.append("Assumptions (correct any that are wrong):")
        lines += [f"- {a}" for a in spec.assumptions]
    if spec.out_of_scope:
        lines.append("Out of scope: " + "; ".join(spec.out_of_scope))
    return lines


def fit_spec(spec: Spec) -> tuple[Spec, bool]:
    """Trim a spec to MAX_SPEC_LINES (out of scope first, then assumptions, abuse cases after the
    first, then trailing criteria)."""
    s, trimmed = spec.model_copy(deep=True), False
    while len(render_spec(s)) > MAX_SPEC_LINES:
        trimmed = True
        if s.out_of_scope:
            s.out_of_scope = []
        elif s.assumptions:
            s.assumptions = s.assumptions[:-1]
        elif len(s.abuse_cases) > 1:
            s.abuse_cases = s.abuse_cases[:-1]
        elif len(s.criteria) > 1:
            s.criteria = s.criteria[:-1]
        else:
            break
    return s, trimmed


def spec_comment(spec: Spec) -> str:
    return "\n".join(render_spec(spec)) + "\n\nReply /approve to start, or reply with what to change."


def plan_comment(
    plan: Plan,
    level: str,
    auto_after_h: float | None = None,
    holds: list[str] | None = None,
    forecast: list[str] | None = None,
) -> str:
    lines = [f"Plan ({plan.size}, {len(plan.subtasks)} steps):"]
    lines += [f"{i}. [{s.owner}] {s.title}" for i, s in enumerate(plan.subtasks[:MAX_PLAN_SUBTASKS], 1)]
    if plan.pattern_breaks:
        lines.append("Pattern breaks: " + "; ".join(f"{b.pattern} ({b.expected_gain})" for b in plan.pattern_breaks))
    if plan.flag:
        lines.append(f"Ships behind the feature flag {plan.flag}, off until it is rolled out.")
    if forecast:
        lines += ["", *forecast]
    if holds:  # a person decides, so none of the "starts by itself" endings below may be said
        lines += ["\nNeeds your decision:", *[f"- {h}" for h in holds]]
        lines.append("Reply /approve-plan to accept it as it is, or reply with what to change.")
    elif level == "L2":
        lines.append("\nFor information: work starts now. The pull request is still reviewed by a person.")
    elif auto_after_h is not None:
        lines.append(
            f"\nWork starts in {auto_after_h:g}h unless you reply with changes. Reply /approve-plan to start now."
        )
    else:
        lines.append("\nReply /approve-plan to start, or reply with what to change.")
    return "\n".join(lines)


def reminder_comment(state: str) -> str:
    what = {
        "awaiting-creator": "the questions above",
        "awaiting-approval": "the spec above",
        "awaiting-plan-approval": "the plan above",
    }.get(state, "the comment above")
    return f"Reminder: this ticket is waiting on {what}."


def parse_numbered(reply: str, count: int) -> dict[int, str]:
    """Answers keyed by question number. An unnumbered reply to a single question answers it."""
    found: dict[int, str] = {}
    current = None
    for line in reply.splitlines():
        m = re.match(r"\s*(?:Q\s*)?(\d{1,2})\s*[.):\-]\s*(.*)", line, re.I)
        if m and 1 <= int(m.group(1)) <= count:
            current = int(m.group(1))
            found[current] = m.group(2).strip()
        elif current and line.strip():
            found[current] = (found[current] + " " + line.strip()).strip()
    if not found and count == 1 and reply.strip():
        found[1] = reply.strip()
    return {k: v for k, v in found.items() if v}


COMMANDS = re.compile(
    r"^\s*/(approve-plan|approve-mission|approve|trust\s+L[012]|ask-me|no-questions|tpm-note)\b", re.I | re.M
)


def strip_commands(text: str) -> str:
    """The reply without its slash-command lines: what is left is an answer or feedback."""
    return "\n".join(ln for ln in text.splitlines() if not COMMANDS.match(ln)).strip()


def command(text: str) -> str | None:
    """The slash command in a reply, normalised (e.g. 'approve', 'approve-plan', 'trust L1'), or None."""
    m = COMMANDS.search(text)
    return re.sub(r"\s+", " ", m.group(1).lower()).replace("trust l", "trust L") if m else None
