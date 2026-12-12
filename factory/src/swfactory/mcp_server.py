"""The factory MCP server (layer 06): any Claude Code session can drive the line.

    factory mcp          # stdio; registered for this repo in ../.mcp.json

Tools: start_ticket, status, steer, pause, resume, report, answer, metrics, run_benchmark. Each is a thin call into
`service.Operator`, so the MCP server, the CLI and the console behave the same. The server never ticks: it writes
and wakes the one runner (`factory run` / `factory console --run`), so nothing runs twice.
"""

from __future__ import annotations

import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer

from .config import load_factory
from .service import Operator

INSTRUCTIONS = (
    "Drive the Software Factory: an agent team that takes tickets from the tracker to a reviewed pull request. "
    "Use start_ticket to start a ticket (by key, or create one with a title), status to see where tickets are, "
    "steer to send a note the next agent reads, pause/resume to stop or restart a ticket or the whole line, report "
    "for a ticket's final report, answer to reply as the ticket's creator (answers, /approve, /approve-plan) on the "
    "local tracker. The factory never merges; a person reviews every PR."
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
        """Reply on a ticket as its creator (local tracker): numbered answers, /approve or /approve-plan."""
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

    return server


def main(root: str | Path = ".") -> None:  # pragma: no cover - stdio loop
    build_server(root).run("stdio")
