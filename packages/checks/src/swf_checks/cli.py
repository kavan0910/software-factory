"""checks: does this change do what its plan said, by the repo's own tests?

    checks run --tree . --base main                               the tests and the linter the repo declares
    checks run --tree . --plan plan.json -o change.json           and whether it stayed inside the plan, as a record

The commands come from .factory/profile.yaml as the base commit has it, so a change can't swap them. It can still edit
what they run, such as the tests: read those. They run on this computer, with your rights. No model reads anything, so
nobody has said that the criteria are met.

Exit code 1: something failed. 3: nothing did, but something could not be checked, so do not read it as a pass."""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import yaml
from pydantic import ValidationError
from swf_records import Change, Check, Plan, RecordError, read, write
from swf_records.profile import is_sensitive, parse_profile

from .runner import LocalRunner
from .suites import SuiteRun, install, run_suites

KEY = "change"


def _git(tree: Path, *args: str) -> str:
    p = subprocess.run(["git", *args], cwd=tree, capture_output=True, text=True)
    if p.returncode:
        raise ValueError(f"git {' '.join(args[:2])} failed: {p.stderr.strip()[-300:]}")
    return p.stdout


def _changed(tree: Path, base: str) -> list[str]:
    names = _git(tree, "diff", "--name-only", "--no-renames", "-z", base, "--").split("\0")
    names += _git(tree, "ls-files", "-z", "--others", "--exclude-standard").split("\0")
    return sorted({n for n in names if n})


def against_plan(changed: list[str], globs: list[str], plan: Plan | None) -> list[Check]:
    """What can be said without running anything."""
    out = [Check(name="changed files", status="pass" if changed else "fail", detail=f"{len(changed)} files")]
    touched = [f for f in changed if is_sensitive(f, globs)]
    if touched:
        ok = plan is not None and plan.status == "approved" and plan.touches_sensitive
        why = "the approved plan said so" if ok else "no approved plan says that it may"
        said = f"{', '.join(touched)}: {why}"
        out.append(Check(name="sensitive files", status="pass" if ok else "fail", detail=said))
    if plan is not None:
        planned = {f for s in plan.subtasks for f in s.files}
        extra = [f for f in changed if f not in planned]
        out.append(
            Check(name="kept to the plan", status="warn" if extra else "pass", detail=", ".join(extra)[:500])
        )
        if plan.status != "approved":
            out.append(Check(name="plan", status="warn", detail="nobody has approved it"))
        if plan.criteria:
            said = f"{len(plan.criteria)} not judged: nobody read the code"
            out.append(Check(name="criteria", status="warn", detail=said))
    return out


def _as_check(s: SuiteRun) -> Check:
    return Check(name=s.name, status="pass" if s.result.ok else "fail", detail=f"{s.result.duration_s:g} s")


def cmd_run(a) -> int:
    tree = a.tree.resolve()
    base = _git(tree, "merge-base", a.base, "HEAD").strip()
    profile = parse_profile(_git(tree, "show", f"{base}:{a.profile}"))
    plan = read(a.plan, "plan") if a.plan else None
    ours = {p.resolve() for p in (a.plan, a.out) if p}  # they may lie in the folder, and are not the change
    changed = [f for f in _changed(tree, base) if (tree / f).resolve() not in ours]
    checks = against_plan(changed, profile.sensitive_paths, plan)
    runner = LocalRunner()
    runner.prepare(KEY, tree)
    ran = install(runner, KEY, profile, a.timeout) if a.install else []
    if all(s.result.ok for s in ran):
        ran += run_suites(runner, KEY, profile, a.timeout)
    checks += [_as_check(s) for s in ran]
    if not any(s.name.startswith("test:") for s in ran):
        why = "the install failed" if ran else f"{a.profile} declares none"
        checks.append(Check(name="tests", status="unavailable", detail=why))
    for c in checks:
        print(f"{c.status:<11} {c.name}" + (f"  ({c.detail})" if c.detail else ""))
    for s in ran:
        if not s.result.ok:
            print(f"\n{s.name}: {s.result.cmd}\n{s.result.tail()}", file=sys.stderr)
    failed = any(c.status == "fail" for c in checks)
    missing = any(c.status == "unavailable" for c in checks)
    # A commit only when it is the whole change: what is not committed yet has none.
    loose = [f for f in _changed(tree, "HEAD") if (tree / f).resolve() not in ours]
    draft = plan is not None and plan.status != "approved"
    if a.out:
        said = {"ticket": plan.ticket, "summary": plan.title} if plan else {}
        write(
            a.out,
            Change(
                **said,
                repo=plan.repo if plan else tree.name,
                branch=_git(tree, "rev-parse", "--abbrev-ref", "HEAD").strip(),
                base=a.base,
                base_commit=base,
                commit="" if loose else _git(tree, "rev-parse", "HEAD").strip(),
                files=changed,
                checks=checks,
                ready=not failed and not missing and not draft,
            ),
        )
    return 1 if failed else 3 if missing else 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="checks", description="Runs a repo's own checks on a change")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("run", help="check the change in this folder")
    c.add_argument("--tree", type=Path, default=Path("."))
    c.add_argument("--base", default="main", help="what the change is compared with")
    c.add_argument("--plan", type=Path, help="the plan record it was built from")
    c.add_argument("--profile", default=".factory/profile.yaml")
    c.add_argument("--install", action="store_true", help="run the repo's install commands first")
    c.add_argument("--timeout", type=float, default=900, help="seconds for each command")
    c.add_argument("-o", "--out", type=Path, help="write a change record")
    c.set_defaults(fn=cmd_run)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        return a.fn(a)
    except ValidationError as e:
        print("; ".join(f"{'.'.join(map(str, p['loc']))}: {p['msg']}" for p in e.errors()[:5]), file=sys.stderr)
    except (ValueError, OSError, RecordError, yaml.YAMLError) as e:
        print(e, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
