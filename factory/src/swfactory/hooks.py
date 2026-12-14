"""Hooks and policy (R6.7): deterministic commands declared in factory.yaml, at factory level (`hooks:`) and repo level
(`repos.<name>.hooks:`), that fire on blueprint transitions and on tool calls.

Agents have no shell and no file tools: every write an agent makes reaches the repo as an edit the orchestrator
applies, so a `tool: edit` hook sees every agent tool call. A transition hook runs before the state changes.

A hook passes with exit 0. A failing blocking hook stops the transition (the ticket waits where it is, the pending
move is kept, and a person fixes the cause, then retries) or rejects the edit (which goes back to the Dev as failing
evidence). Every run is recorded in `hook_runs`, pass or fail. Moves into a global state (escalated, blocked,
over-budget, handed-off) are safety exits: hooks never block them.

The command gets its context as environment variables (FACTORY_TICKET, FACTORY_HOOK, FACTORY_EVENT, FACTORY_FROM,
FACTORY_TO, FACTORY_WHEN, FACTORY_TOOL, FACTORY_PATH) and as a JSON file named by $FACTORY_HOOK_CONTEXT.
"""

from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import db
from .config import Factory, HookSpec
from .workspace import WorkspaceError, git_env_for


@dataclass
class HookResult:
    hook: str
    scope: str
    ok: bool
    blocking: bool
    exit_code: int | None
    output: str
    seconds: float

    @property
    def blocks(self) -> bool:
        return self.blocking and not self.ok


@dataclass
class HookOutcome:
    results: list[HookResult] = field(default_factory=list)

    @property
    def blocked(self) -> list[HookResult]:
        return [r for r in self.results if r.blocks]

    def reason(self) -> str:
        return "; ".join(
            f"{r.hook}: {r.output.strip().splitlines()[-1] if r.output.strip() else 'failed'}" for r in self.blocked
        )


def declared(f: Factory, repo: str | None) -> list[tuple[str, HookSpec]]:
    out = [("factory", h) for h in f.spec.hooks]
    if repo and repo in f.spec.repos:
        out += [(f"repo:{repo}", h) for h in f.spec.repos[repo].hooks]
    return out


def _paths_match(globs: list[str], files: list[str]) -> bool:
    return not globs or any(fnmatch.fnmatch(p, g) for p in files for g in globs)


def for_transition(f: Factory, repo: str | None, src: str, dst: str, when: str | None, changed: list[str] | None):
    """Hooks for this move. changed=None skips the paths filter (to learn whether the changed files are needed)."""
    for scope, h in declared(f, repo):
        on = h.trigger
        if not on.transition:
            continue
        if (on.from_ and on.from_ != src) or (on.to and on.to != dst) or (on.when and on.when != when):
            continue
        if changed is None or _paths_match(h.paths, changed):
            yield scope, h


def for_tool(f: Factory, repo: str | None, tool: str, path: str):
    for scope, h in declared(f, repo):
        if h.trigger.tool == tool and _paths_match(h.paths, [path]):
            yield scope, h


def run_hook(
    f: Factory, scope: str, h: HookSpec, context: dict, cwd: Path | None, env_extra: dict[str, str]
) -> HookResult:
    with tempfile.NamedTemporaryFile("w", suffix=".json", prefix="hook-", delete=False) as fh:
        json.dump(context, fh, default=str)
        ctx_path = fh.name
    run_dir = cwd if cwd and cwd.exists() else f.root
    try:  # a hook that runs git inside a worktree must use the factory's git dir, never the worktree's .git (SEC-1)
        pinned = git_env_for(run_dir)
    except WorkspaceError as e:
        Path(ctx_path).unlink(missing_ok=True)
        return HookResult(h.name, scope, False, h.blocking, None, str(e), 0.0)
    env = {**os.environ, **env_extra, **pinned, "FACTORY_HOOK": h.name, "FACTORY_HOOK_CONTEXT": ctx_path}
    cmd = h.run.replace("{factory}", str(f.root))
    started = time.monotonic()
    try:
        p = subprocess.run(
            cmd,
            shell=True,
            cwd=str(run_dir),
            env=env,
            capture_output=True,
            text=True,
            timeout=h.timeout_s,
        )
        code, output, ok = p.returncode, (p.stdout + p.stderr)[-2000:], p.returncode == 0
    except subprocess.TimeoutExpired:
        code, output, ok = None, f"timed out after {h.timeout_s}s", False
    finally:
        Path(ctx_path).unlink(missing_ok=True)
    return HookResult(h.name, scope, ok, h.blocking, code, output, round(time.monotonic() - started, 3))


def record(con, ticket: str, event: str, detail: dict, r: HookResult, at: float) -> None:
    con.execute(
        "INSERT INTO hook_runs (ticket, hook, scope, event, detail_json, ok, blocking, exit_code, output, seconds, at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            ticket,
            r.hook,
            r.scope,
            event,
            json.dumps(detail),
            int(r.ok),
            int(r.blocking),
            r.exit_code,
            r.output,
            r.seconds,
            at,
        ),
    )
    db.event(con, ticket, "hook_run", at, hook=r.hook, ok=r.ok, blocking=r.blocking, **detail)


def runs(con, ticket: str | None = None, limit: int = 200) -> list[dict]:
    q = "SELECT * FROM hook_runs" + (" WHERE ticket = ?" if ticket else "") + " ORDER BY id DESC LIMIT ?"
    rows = con.execute(q, ((ticket, limit) if ticket else (limit,))).fetchall()
    return [
        {
            **{k: r[k] for k in r.keys() if k != "detail_json"},  # noqa: SIM118 (sqlite3.Row iterates values)
            "detail": json.loads(r["detail_json"]),
            "ok": bool(r["ok"]),
            "blocking": bool(r["blocking"]),
        }
        for r in rows
    ]


def _flags(con, key: str) -> dict:
    row = con.execute("SELECT flags_json FROM tickets WHERE key = ?", (key,)).fetchone()
    if row is None:
        raise KeyError(f"no ticket {key} in the factory yet")
    return json.loads(row["flags_json"] or "{}")


def _save(con, key: str, flags: dict, at: float) -> None:
    con.execute("UPDATE tickets SET flags_json = ?, updated_at = ? WHERE key = ?", (json.dumps(flags), at, key))


def request_retry(con, key: str, by: str, at: float) -> dict:
    """A person fixed the cause: the blocked move runs its hooks again on the next tick (the handler does not)."""
    flags = _flags(con, key)
    block = flags.get("hook_block")
    if not block:
        return {"ok": False, "error": "nothing to retry: no hook is holding this ticket"}
    flags["hook_retry"] = True
    _save(con, key, flags, at)
    db.event(con, key, "hook_retry", at, by=by)
    return {"ok": True, "retry": f"{block['from']} -> {block['to']}", "hooks": block["hooks"]}


def add_tpm_note(con, key: str, note: str, by: str, at: float) -> dict:
    """Record a TPM note (rollout, backfill, rollback) and retry a blocked move, if there is one."""
    note = note.strip()
    if not note:
        return {"ok": False, "error": "empty note"}
    flags = _flags(con, key)
    flags.update(tpm_note=note, tpm_note_by=by)
    if flags.get("hook_block"):
        flags["hook_retry"] = True
    _save(con, key, flags, at)
    db.event(con, key, "tpm_note", at, by=by, chars=len(note))
    return {"ok": True, "retrying": bool(flags.get("hook_block"))}
