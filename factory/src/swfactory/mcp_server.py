"""The factory MCP server (layer 06): any Claude Code session can drive the line.

    factory mcp          # stdio; registered for this repo in ../.mcp.json

Tools: start_ticket, status, steer, pause, resume, report, answer, metrics, run_benchmark, security, scan_security and
more. Each is a thin call into `service.Operator` (or the module the console uses), so the MCP server, the CLI and the
console behave the same. The server never ticks: it writes and wakes the one runner (`factory run` / `factory console
--run`), so nothing runs twice.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from . import brevity, security_part
from .config import load_factory
from .service import Operator

INSTRUCTIONS = (
    "Drive the Software Factory: an agent team that takes tickets from the tracker to a reviewed pull request. "
    "Use start_ticket to start a ticket (by key, or create one with a title), status to see where tickets are, "
    "steer to send a note the next agent reads, pause/resume to stop or restart a ticket or the whole line, report "
    "for a ticket's final report, answer to reply to a ticket's questions on the local tracker, security "
    "to read open flaws and what the last scan did not "
    "cover, scan_security to ask for a new scan. Dismissing a flaw stays with a person. Approvals (/approve, "
    "/approve-plan, /approve-mission) and /trust must come from a person in the tracker or the console, never from "
    "this server. The factory never merges; a person reviews every PR."
)


def build_server(root: str | Path = ".") -> MCPServer:
    f = load_factory(root)
    ops = Operator(f)
    server = MCPServer(name="software-factory", instructions=INSTRUCTIONS, version=f.spec.version)

    def out(x) -> str:
        return json.dumps(x, indent=2, default=str)

    @server.tool()
    def start_ticket(
        key: str = "", title: str = "", description: str = "", reporter: str = "creator", issue_type: str = "Story"
    ) -> str:
        """Start a ticket: give `key` (e.g. FACT-12) to assign an existing ticket to the Factory Bot, or a `title`
        (and description, reporter) to create one and start it. The runner picks it up within seconds."""
        return out(
            ops.start_ticket(
                key=key or None,
                title=title or None,
                description=description,
                reporter=reporter,
                issue_type=issue_type,
                source="mcp",
            )
        )

    @server.tool()
    def status(key: str = "") -> str:
        """Where tickets are. With `key`: its state, who it waits on, cost, PR, recent transitions and the last
        comment the factory posted. Without: every ticket, the line and the runner."""
        try:
            return out(ops.status(key or None))
        except KeyError as e:
            return out({"ok": False, "error": str(e)})

    @server.tool()
    def steer(key: str, note: str) -> str:
        """Send a note to a ticket's agents; it is injected at the next agent turn (never posted to the tracker)."""
        try:
            return out(ops.steer(key, note, by="mcp"))
        except KeyError as e:
            return out({"ok": False, "error": str(e)})

    @server.tool()
    def pause(key: str = "") -> str:
        """Pause one ticket, or the whole line when no key is given."""
        try:
            return out(ops.pause(key or None))
        except KeyError as e:
            return out({"ok": False, "error": str(e)})

    @server.tool()
    def resume(key: str = "") -> str:
        """Resume one ticket, or the whole line when no key is given."""
        try:
            return out(ops.resume(key or None))
        except KeyError as e:
            return out({"ok": False, "error": str(e)})

    @server.tool()
    def report(key: str) -> str:
        """A ticket's final report (the Lead's Markdown), or its status and scores when it has none yet."""
        try:
            return out(ops.report(key))
        except KeyError as e:
            return out({"ok": False, "error": str(e)})

    @server.tool()
    def answer(key: str, text: str) -> str:
        """Reply on a ticket's questions as its creator (local tracker). Approvals are refused here (SEC-3): a session
        reading untrusted text must not be able to approve a spec, plan or mission on a person's behalf."""
        cmd = brevity.command(text) or ""
        if cmd.startswith(("approve", "trust")):
            return out({"ok": False, "error": f"/{cmd} must come from a person in the tracker or the console"})
        try:
            return out(ops.answer(key, text))
        except KeyError as e:
            return out({"ok": False, "error": str(e)})

    @server.tool()
    def metrics() -> str:
        """Factory metrics: cost per merged PR, revert rate, cycle times, scorer pass rates, lessons."""
        return out(ops.metrics())

    @server.tool()
    def run_benchmark(suite: str) -> str:
        """Replay a benchmark suite (benchmarks/suites/<suite>.yaml) and return quality and cost per variant."""
        try:
            return out(ops.run_benchmark(suite))
        except (FileNotFoundError, ValueError) as e:
            return out({"ok": False, "error": str(e)})

    @server.tool()
    def recipes() -> str:
        """Automation recipes (the chore lane): each recipe, its schedule, enabled or retired, and its last runs."""
        return out(ops.recipes())

    @server.tool()
    def comment_artifact(key: str, kind: str, version: int, comment: str, type: str = "change", line: int = 0) -> str:
        """Comment on a ticket's artifact (kind: spec, plan, report, postmortem; type: question, change, blocker),
        optionally on a line. It reaches the owning agent at its next turn; a change or blocker on a spec or plan
        that waits for approval revises it."""
        try:
            return out(ops.comment_artifact(key, kind, version, line or None, type, comment, by="mcp"))
        except (KeyError, ValueError) as e:
            return out({"ok": False, "error": str(e)})

    @server.tool()
    def releases() -> str:
        """Releases on staging (canary results, rolled back or released) and incidents (open, mitigated, resolved,
        with MTTR, the failing requests and the hot-fix ticket)."""
        return out({"releases": ops.releases(), "incidents": ops.incidents()})

    @server.tool()
    def security() -> str:
        """Security: each repo's last source scan (with what it did not cover), open flaws, and the scoreboard. Read
        only: dismissing a flaw or making it a ticket is a person's decision, in the console or the CLI."""
        try:
            p = security_part.builtin(ops.f, ops.con)
        except security_part.SecurityOff as e:
            return out({"ok": False, "error": str(e)})
        from swf_security import view

        v = view.view(p.lab, time.time())
        return out({k: v[k] for k in ("scanning", "repos", "attacks", "source", "scoreboard")})

    @server.tool()
    def scan_security() -> str:
        """Ask the runner to scan every repo with gitleaks, semgrep and trivy. No model is called."""
        try:
            p = security_part.builtin(ops.f, ops.con)
        except security_part.SecurityOff as e:
            return out({"ok": False, "error": str(e)})
        from swf_security import view

        started = view.request_scan(p.lab, by="mcp")
        return out({"ok": True, "already_asked": not started})

    @server.tool()
    def charters() -> str:
        """Charter managers (R6.1): each standing goal, its objectives (met or not), heartbeat, paused or active,
        progress history and the tickets it filed."""
        return out(ops.charters())

    @server.tool()
    def mission(key: str) -> str:
        """A mission (R6.2): its milestones (open, failing, closed, in order) and child tickets with their states."""
        try:
            return out(ops.mission(key))
        except KeyError as e:
            return out({"ok": False, "error": str(e)})

    @server.tool()
    def hooks(key: str = "") -> str:
        """Hooks (R6.7): the declared policy hooks, recent runs (pass and fail) and any ticket a hook is holding.
        With `key`: only that ticket's runs."""
        try:
            return out(ops.hooks(key or None))
        except KeyError as e:
            return out({"ok": False, "error": str(e)})

    @server.tool()
    def retry_hooks(key: str, tpm_note: str = "") -> str:
        """Retry the move a hook blocked, after fixing the cause. Give `tpm_note` (rollout, backfill, rollback) when
        the block was a migration without one; it is recorded and the move is retried."""
        try:
            return out(ops.tpm_note(key, tpm_note, by="mcp") if tpm_note.strip() else ops.retry_hooks(key, by="mcp"))
        except KeyError as e:
            return out({"ok": False, "error": str(e)})

    return server


def main(root: str | Path = ".") -> None:  # pragma: no cover - stdio loop
    build_server(root).run("stdio")
