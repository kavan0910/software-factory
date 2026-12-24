"""Which execution part this factory uses, and what it may see of a ticket's checkout.

`subsystems.execution` in factory.yaml: `builtin` (packages/execution), `off`, or `package.module:function` for another
one that does what swf_records.parts.Building says. It keeps no database.

The part writes the change and no more. The rules for edits, the hidden scenarios, every check and the verdict are the
line's (build.py), so none of them depends on who built. With `off` a person builds, or their own agent, in the ticket's
worktree: the ticket is handed off, and comes back with `factory resume KEY --handoff`, through the same rules."""

from __future__ import annotations

from pathlib import Path

from swf_records.parts import Building

from . import parts
from .profile import load_profile_at
from .schemas import Edit, Plan
from .workspace import Workspace, WorkspaceError, _git, is_sensitive


def part(f) -> Building | None:
    return parts.get("execution", f, Building)


class Reading:
    """The checkout as whoever builds may see it (swf_records.parts.Look). `seen`: the files it read whole, which it
    may then write whole."""

    def __init__(self, tree: Path, hidden: list[str]):
        self.tree, self.hidden, self.seen = tree, [h.casefold().rstrip("/") + "/" for h in [".git", *hidden]], set()

    def _ours(self, rel: str) -> bool:
        return not any((rel.casefold() + "/").startswith(h) for h in self.hidden)

    def files(self) -> list[str]:
        out = _git(self.tree, "ls-files", "-z", "--cached", "--others", "--exclude-standard").split("\0")
        return sorted({f for f in out if f and self._ours(f) and (self.tree / f).is_file()})

    def read(self, path: str) -> str | None:
        try:
            rel = Workspace.normalize(path)
        except WorkspaceError:
            return None
        p, root = self.tree / rel, self.tree.resolve()
        # The tree is written by the sandbox: a link in it may point at anything on this computer.
        if not self._ours(rel) or not p.is_file() or p.resolve() != root / rel:
            return None
        self.seen.add(rel.casefold())
        return p.read_text(errors="replace")


def _touched(tree: Path, base: str) -> list[str]:
    """Every file this ticket changed, with both names of one that was renamed."""
    _git(tree, "add", "-A")
    return [f for f in _git(tree, "diff", "--cached", "--no-renames", "--name-only", "-z", base).split("\0") if f]


def unapproved(tree: Path, base: str, plan: Plan, profile) -> list[str]:
    """The sensitive files in this ticket's change that nobody has approved."""
    if plan.touches_sensitive:
        return []
    return [f for f in _touched(tree, base) if is_sensitive(f, profile.sensitive_paths)]


def look_over(line, t, tree: Path, changed: list[str]) -> list[str]:
    """What a person hands back goes through the rules an agent's edits do. Raises for what they have to undo, and
    returns the sensitive files that need a new plan."""
    from .build import _reserved

    if not changed:
        head = (t.flags.get("handoff") or {}).get("head")
        if head and _git(tree, "rev-parse", "HEAD").strip() != head:
            raise ValueError(f"the change was committed: `git reset --soft {head[:12]}` keeps the files, then resume")
        return []
    if not t.plan_json:
        raise ValueError(f"{t.key} has no plan yet, so there is nothing to check the change against")
    base = t.flags["profile_base"]  # the reviewed profile, never the one in the worktree
    profile, _ = load_profile_at(tree, base, line.repo_spec(t).profile)
    touched = _touched(tree, base)
    for f in touched:
        for d, what in _reserved(t, profile).items():
            if (f.casefold() + "/").startswith(d.casefold() + "/"):
                raise ValueError(f"{f} is under {d}/, which is reserved for {what}: undo it, then resume")
    edits = []
    for f in touched:
        p = tree / f
        there = p.is_file() and not p.is_symlink()
        text = p.read_text(errors="replace") if there else None
        edits.append(Edit(path=f, action="write" if there else "delete", content=text))
    try:
        line.edit_hooks(t, tree, edits, "a person")
    except WorkspaceError as e:
        raise ValueError(f"{e}: change it, then resume") from None
    return unapproved(tree, base, Plan.model_validate_json(t.plan_json), profile)


def hand_over(line, t) -> None:
    """Nobody here writes code: a person does, or an agent of theirs."""
    path = line._handoff(t, "this factory, which does not write code itself")
    t = line.ticket(t.key)
    line.set_flags(t, handoff={**t.flags["handoff"], "head": _git(path, "rev-parse", "HEAD").strip()})
    n = line.con.execute("SELECT MAX(id) FROM transitions WHERE ticket = ?", (t.key,)).fetchone()[0]
    line.post(
        t,
        f"to-build:{n}",
        "Ready to be built. An operator builds it in the ticket's worktree, by hand or with their own agent, and hands "
        f"it back with `factory resume {t.key} --handoff`. It is then checked like any other change.",
        mention=False,
    )
    if line.notify:
        line.notify(f"Factory: {t.key} is ready to be built", f"{t.title}: {path}", ticket=t.key)
