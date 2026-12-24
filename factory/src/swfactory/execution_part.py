"""Which execution part this factory uses, and what it may see of a ticket's checkout.

`subsystems.execution` in factory.yaml: `builtin` (packages/execution), `off`, or `package.module:function` for another
one that does what swf_records.parts.Building says. It keeps no database.

The part writes the change and no more. The rules for edits, the hidden scenarios, every check and the verdict are the
line's (build.py), so none of them depends on who built. With `off` a person builds, or their own agent, in the ticket's
worktree: the ticket is handed off, and comes back with `factory resume KEY --handoff`."""

from __future__ import annotations

from pathlib import Path

from swf_records.parts import Building

from . import parts
from .workspace import Workspace, WorkspaceError, _git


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


def hand_over(line, t) -> None:
    """Nobody here writes code: a person does, or an agent of theirs."""
    path = line._handoff(t, "this factory, which does not write code itself")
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
