"""execution: have your own coding agent build an approved plan, and come back to it with what failed.

    execution brief plan.json                                 the plan as an agent should read it
    execution build plan.json --agent 'claude -p --permission-mode acceptEdits' --check 'checks run --plan plan.json'

`build` starts the agent in your checkout with the brief on standard input. Then it runs --check, and as long as that
fails it asks again, with the end of its output. An agent that changes the plan is stopped: the plan is what a person
approved, and the check reads it. What else the agent may do on your computer is between you and the agent.
The change is left there, not committed, for a person to read."""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path

from swf_records import Plan, RecordError, read

TAIL = 6000


def brief(plan: Plan, failed: str = "") -> str:
    def part(title: str, items: list[str]) -> list[str]:
        return ["", f"## {title}", *[f"- {x}" for x in items]] if items else []

    out = [f"# Build this: {plan.title}", "", plan.summary]
    out += ["", "## It is done when"]
    out += [f"{i}. Given {c.given}, when {c.when}, then {c.then}." for i, c in enumerate(plan.criteria, 1)]
    out += part("It must refuse", plan.abuse_cases) + part("Leave out", plan.out_of_scope)
    out += ["", "## Steps"]
    for s in plan.subtasks:
        serves = f" (criteria {', '.join(map(str, s.criteria))})" if s.criteria else ""
        out.append(f"- {s.id}: {s.title}{serves}" + (f"\n  files: {', '.join(s.files)}" if s.files else ""))
    if plan.flag:
        out += ["", f"It ships behind the feature flag `{plan.flag}`, which is off."]
    out += part("Known risks", plan.risks)
    out += ["", "## Rules", "- Change the files the steps name, and add tests that show each criterion."]
    out += ["- Follow the way this repo does things.", "- Do not commit, push, or change how the checks run."]
    if not plan.touches_sensitive:
        out += ["- The plan touches no sensitive file (sign-in, keys, CI). If one has to change, stop and say so."]
    if failed:
        out += ["", "## What failed the last time", "Your earlier work is still here. Fix this:", "", failed[-TAIL:]]
    return "\n".join(out) + "\n"


def cmd_brief(a) -> int:
    print(brief(read(a.plan, "plan")), end="")
    return 0


def cmd_build(a) -> int:
    plan = read(a.plan, "plan")
    if plan.status != "approved":
        raise ValueError(f"{a.plan} is a draft: a person approves it first (planning approve {a.plan} --by NAME)")
    agent, check = shlex.split(a.agent), shlex.split(a.check)
    if not agent:
        raise ValueError("name the agent to use, such as --agent 'claude -p --permission-mode acceptEdits'")
    approved, linked = a.plan.read_bytes(), a.plan.is_symlink()
    failed = ""
    for n in range(1, a.tries + 1):
        print(f"try {n}: {agent[0]}", file=sys.stderr)
        try:
            p = subprocess.run(agent, input=brief(plan, failed), text=True, cwd=a.tree, timeout=a.timeout)
        finally:
            touched = a.plan.is_symlink() != linked or not a.plan.is_file() or a.plan.read_bytes() != approved
            if touched:
                a.plan.unlink(missing_ok=True)
                a.plan.write_bytes(approved)
        if touched:
            raise ValueError(f"{agent[0]} changed {a.plan}, which a person approved: it is put back, and nothing ran")
        if p.returncode:
            raise ValueError(f"{agent[0]} stopped with exit code {p.returncode}")
        if not check:
            print("built, and nothing has checked it (--check)", file=sys.stderr)
            return 3
        c = subprocess.run(check, capture_output=True, text=True, cwd=a.tree, timeout=a.timeout)
        print(c.stdout, end="")
        if c.returncode == 0:
            return 0
        if c.returncode != 1:  # it says that it could not check, which is not something the agent can fix
            print(c.stderr, end="", file=sys.stderr)
            return 3
        failed = f"{c.stdout}\n{c.stderr}".strip()
    print(failed[-TAIL:], file=sys.stderr)
    print(f"it still fails after {a.tries} tries; the work so far is in {a.tree}", file=sys.stderr)
    return 1


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="execution", description="Builds an approved plan, with your own agent")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("brief", help="the plan as an agent should read it")
    c.add_argument("plan", type=Path)
    c.set_defaults(fn=cmd_brief)
    c = sub.add_parser("build", help="have an agent build it, and try again while the check fails")
    c.add_argument("plan", type=Path)
    c.add_argument("--agent", default=os.environ.get("EXECUTION_AGENT", ""))
    c.add_argument("--check", default="", help="exit code 0: good, 1: try again, anything else: could not check")
    c.add_argument("--tree", type=Path, default=Path("."))
    c.add_argument("--tries", type=int, default=3)
    c.add_argument("--timeout", type=float, default=3600, help="seconds for each run of the agent or the check")
    c.set_defaults(fn=cmd_build)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        return a.fn(a)
    except subprocess.TimeoutExpired as e:
        print(f"{e.cmd[0]} took longer than {e.timeout:g} seconds", file=sys.stderr)
    except (ValueError, OSError, RecordError) as e:
        print(e, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
