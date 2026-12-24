"""What one agent is told of the system map: the part near its work, and never more than it has room for."""

from __future__ import annotations

import re

from .detect import line_of_text
from .system_map import Scope

_DULL = re.compile(
    r"(?i)\.(png|jpe?g|gif|svg|ico|webp|woff2?|ttf|pdf|mp4|zip|lock|snap|map)$|(^|/)(package-lock\.json|go\.sum)$"
)
_WORD = re.compile(r"[A-Z]?[a-z]{2,}|[A-Z]{2,}|\d+")


def _words(text: str) -> set[str]:
    return {w.lower().rstrip("s") for w in _WORD.findall(text)} - {"the", "and", "for", "that", "with", "add", "should"}


def _fit(items: list[str], chars: int) -> list[str]:
    out = []
    for x in items:
        chars -= len(x) + 4  # its quotes, comma and space
        if chars < 0:
            break
        out.append(x)
    return out


def map_input(scope: Scope, repo: str, about: str, max_chars: int, files: list[str] | None) -> dict | None:
    """What one agent is told of the system: this repo first, the parts nearest the ticket's words first, and never more
    than `max_chars`. The rest is counted, so a short list is not taken for a whole one."""
    here = next((r for r in scope.repos if r.name == repo and r.sha), None)
    if here is None:
        return None
    want = _words(about)
    near = lambda s: (-len(want & _words(s)), s.count("/"), s)  # noqa: E731
    uses = scope.uses()
    called: dict[str, list[str]] = {}
    for u in uses:
        if u["provider"] == repo:
            called.setdefault(u["op"], []).append(u["caller"] if u["caller"] != repo else "this repo")
    routes = []
    for r in sorted(here.routes.values(), key=lambda r: near(r.op)):
        by = ", ".join(sorted(set(called.get(r.op, []))))
        routes.append(line_of_text(f"{r.op} in {r.file}{f', called by {by}' if by else ''}", 300))
    calls = [
        line_of_text(f"{u['op']} of {u['provider']}, from {u['file']}", 300)
        for u in uses
        if u["caller"] == repo and u["provider"] != repo
    ]
    others = [
        {"repo": r.name, "kind": r.about.get("kind", ""), "purpose": line_of_text(r.about.get("purpose"), 200)}
        for r in scope.repos
        if r.name != repo
    ]
    share = max_chars // 6
    a = here.about
    out: dict = {
        "repo": repo,
        "read_at_commit": here.sha[:12],
        "kind": a.get("kind", ""),
        "purpose": line_of_text(a.get("purpose"), 400),
        "owner": a.get("owner", ""),
        "depends_on": scope.depends_on(here)[:20],
        "routes": _fit(routes, share * 2),
        "calls_to_other_repos": _fit(sorted(calls, key=near), share),
        "other_repos": others[:12],
        "not_known": _fit(scope.not_known(), share // 2),
    }
    out = {k: v for k, v in out.items() if v}
    if left := len(routes) - len(out.get("routes", [])):
        out["routes_left_out"] = left
    if files is not None:
        named = [line_of_text(f, 200) for f in sorted(files, key=lambda f: (bool(_DULL.search(f)), *near(f)))]
        out["files"] = _fit(named, max_chars - len(str(out)))
        if left := len(named) - len(out["files"]):
            out["files_left_out"] = left
    return out
