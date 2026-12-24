"""The code side of checking a change: install, run the repo's suites, run e2e, and compare perf on the branch with
main. Agents then interpret these results (QA per criterion, Security on the diff); only failing evidence goes back
to Dev on a rework loop.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field

from swf_records.profile import RepoProfile

from .runner import ExecResult, Runner

PERF_TOLERANCE = 0.10  # fail anything more than 10% worse than main...
PERF_MIN_MS = 25.0  # ...and more than 25 ms worse: below that, one short Locust run per side is noise


@dataclass
class SuiteRun:
    name: str
    result: ExecResult


@dataclass
class PerfResult:
    branch_p95_ms: float | None
    main_p95_ms: float | None
    ok: bool
    note: str = ""
    infra: bool = False  # main itself couldn't be measured: an environment problem, not the Dev's change


@dataclass
class VerifyOutcome:
    suites: list[SuiteRun] = field(default_factory=list)
    e2e: ExecResult | None = None
    perf: PerfResult | None = None

    def failing_evidence(self) -> list[dict]:
        ev = [
            {"check": s.name, "cmd": s.result.cmd, "output_tail": s.result.tail()}
            for s in self.suites
            if not s.result.ok
        ]
        if self.e2e is not None and not self.e2e.ok:
            ev.append({"check": "e2e", "cmd": self.e2e.cmd, "output_tail": self.e2e.tail()})
        if self.perf is not None and not self.perf.ok and not self.perf.infra:
            ev.append({"check": "perf", "output_tail": self.perf.note})
        return ev


def install(runner: Runner, ticket: str, profile: RepoProfile, timeout_s: float) -> list[SuiteRun]:
    return [SuiteRun(f"install:{k}", runner.run(ticket, cmd, timeout_s)) for k, cmd in profile.commands.install.items()]


def run_suites(runner: Runner, ticket: str, profile: RepoProfile, timeout_s: float) -> list[SuiteRun]:
    runs = [SuiteRun(f"test:{k}", runner.run(ticket, cmd, timeout_s)) for k, cmd in profile.commands.test.items()]
    if profile.commands.lint:
        runs.append(SuiteRun("lint", runner.run(ticket, profile.commands.lint, timeout_s)))
    return runs


def p95_from_locust(csv_text: str) -> float | None:
    for row in csv.DictReader(io.StringIO(csv_text)):
        if row.get("Name") == "Aggregated":
            try:
                return float(row["95%"])
            except (KeyError, ValueError):
                return None
    return None


def compare_perf(
    branch: float | None, main: float | None, tolerance: float = PERF_TOLERANCE, min_ms: float = PERF_MIN_MS
) -> PerfResult:
    if branch is None or main is None:
        return PerfResult(branch, main, ok=False, note="perf numbers missing (see the perf run output)")
    if main <= 0:
        return PerfResult(branch, main, ok=True, note="baseline p95 is 0 ms")
    change = (branch - main) / main
    ok = change <= tolerance or branch - main <= min_ms
    note = (
        f"p95 {branch:g} ms on the branch vs {main:g} ms on main ({change:+.0%}; limit +{tolerance:.0%} and "
        f"+{min_ms:g} ms)"
    )
    return PerfResult(branch, main, ok, note)
