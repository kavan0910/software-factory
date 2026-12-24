"""planning: questions, a spec and a plan from a request, with the agent you already use.

    planning ask   request.md --agent 'claude -p'                        what to settle before anybody builds
    planning plan  request.md --agent 'claude -p' --answers answers.md   the plan, as a record: plan.json
    planning check plan.json                                             what is wrong with a plan. No model
    planning approve plan.json --by ann                                  you read it, and it may be built

request.md: the first line is the title. A plan is written as a draft, and only `approve` changes that."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from pydantic import ValidationError
from swf_records import RecordError, read, write
from swf_records.parts import NoAnswer, Request

from .agent import Command
from .part import Planner
from .review import problems

MAX_FILES = 600


def _request(path: Path, repo: str) -> Request:
    title, _, rest = path.read_text(encoding="utf-8").strip().partition("\n")
    title = title.lstrip("# ").strip()
    if not title:
        raise ValueError(f"{path}: the first line is the title, and it is empty")
    key = re.sub(r"[^A-Za-z0-9]+", "-", path.stem).strip("-").upper() or "REQUEST"
    ticket = {"key": key, "title": title, "description": rest.strip(), "type": "", "repo": repo, "creator": ""}
    return Request(ticket)


def _files(tree: Path) -> list[str]:
    p = subprocess.run(["git", "ls-files"], cwd=tree, capture_output=True, text=True)
    return p.stdout.splitlines()[:MAX_FILES] if p.returncode == 0 else []


def cmd_ask(a) -> int:
    got = Planner().clarify(Command(a.agent), _request(a.request, a.tree.resolve().name), 1, [], [])
    for i, q in enumerate([*got.questions, *got.technical], 1):
        print(f"{i}. {q.text}" + (f"  ({' / '.join(q.options)})" if q.options else ""))
    if got.about:
        print(f"\n{got.about.work_type}, size {got.about.size}" + (": too big for one change" * got.about.oversized))
    return 0


def cmd_plan(a) -> int:
    ask, work = Command(a.agent, {"files": _files(a.tree)}), _request(a.request, a.tree.resolve().name)
    answers = [{"question": "", "answer": a.answers.read_text(encoding="utf-8")}] if a.answers else []
    agreed = Planner().spec(ask, work, answers, [], "", None)
    plan = Planner().plan(ask, work, agreed, [], "", None)
    write(a.out, plan)
    print(f"{a.out}: {len(plan.criteria)} criteria, {len(plan.subtasks)} steps, size {plan.size}")
    return _tell(problems(plan))


def cmd_check(a) -> int:
    return _tell(problems(read(a.plan, "plan")))


def cmd_approve(a) -> int:
    plan = read(a.plan, "plan")
    if wrong := problems(plan):
        return _tell(wrong)
    now = {"status": "approved", "approved_by": a.by, "approved_at": time.time()}
    write(a.plan, plan.model_copy(update=now))
    print(f"{a.plan}: approved by {a.by}")
    return 0


def _tell(wrong: list[str]) -> int:
    for w in wrong:
        print(w, file=sys.stderr)
    return 1 if wrong else 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="planning", description="Questions, a spec and a plan from a request")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn, help_ in (("ask", cmd_ask, "what to settle first"), ("plan", cmd_plan, "write the plan")):
        c = sub.add_parser(name, help=help_)
        c.add_argument("request", type=Path)
        c.add_argument("--agent", default=os.environ.get("PLANNING_AGENT", ""), help="the command to ask")
        c.add_argument("--tree", type=Path, default=Path("."), help="the repo it is about")
        c.set_defaults(fn=fn)
        if name == "plan":
            c.add_argument("--answers", type=Path, help="what was answered, in any form")
            c.add_argument("-o", "--out", type=Path, default=Path("plan.json"))
    c = sub.add_parser("check", help="what is wrong with a plan")
    c.add_argument("plan", type=Path)
    c.set_defaults(fn=cmd_check)
    c = sub.add_parser("approve", help="you have read it, and it may be built")
    c.add_argument("plan", type=Path)
    c.add_argument("--by", required=True, help="who approves it")
    c.set_defaults(fn=cmd_approve)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        return a.fn(a)
    except ValidationError as e:
        print("; ".join(f"{'.'.join(map(str, p['loc']))}: {p['msg']}" for p in e.errors()[:5]), file=sys.stderr)
    except (ValueError, OSError, RecordError, NoAnswer) as e:
        print(e, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
