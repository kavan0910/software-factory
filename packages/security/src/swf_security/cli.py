"""`security ...`: this part alone, on one machine, with no factory and no model.

    security init                     # writes security.yaml and scope.yaml: name your repos, and what may be attacked
    security scan --repo shop         # gitleaks, semgrep and trivy on its main branch
    security attack --repo shop       # builds a throwaway copy of main and attacks it
    security check --repo shop        # attacks the change in this folder, before you ask anyone to review it
    security findings --repo shop     # what is open; `export` for json, sarif or markdown
    security verify 7                 # runs a finding's stored attack again on today's main

A target is always built here from the repo's own source, in Docker, on a network with no way out. There is no option to
attack an address. Everything is in one folder (`--home`, or SECURITY_HOME, or .security here), and it holds working
attacks: keep it private."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import yaml
from pydantic import ValidationError
from swf_base.sqlite import event
from swf_records import dump
from swf_records.parts import Repo

from . import source_review, surface, tables
from .code import Clones
from .lab import Lab
from .part import Security
from .settings import Settings, Strict

FILE = "security.yaml"
START = """# What `security` looks after.
repos: {}
  # shop: https://github.com/acme/shop            # its main branch
  # web: { url: https://github.com/acme/web, branch: develop }

# block: [critical, high]     # what `security check` fails on when a change brings it in; the rest is advice
# changed_routes: true        # also attack every route a change can reach
"""
SCOPE = """# The rules: what may be attacked, and how your app is used. Attacks run only against a copy built from
# staging/Dockerfile.app (write it: it serves on port 8000 and has a HEALTHCHECK), never against a real address.
# With several repos, put one file per repo in scopes/<repo>.yaml instead.
repo: shop
app: { dir: . }                                   # the folder the Dockerfile is built with
target_pattern: "^http://app:8000$"
openapi: /openapi.json                            # where the app describes its own operations
allowed_methods: [GET, POST, PATCH, PUT, DELETE]
forbidden_paths: []
max_requests: 1200
max_rps: 20

# How to make an account. {who} is victim or attacker; {run} is new for every attack.
signup:
  path: /api/register
  token: access_token
  body: { email: "{who}-{run}@example.com", password: "pass-{run}" }

# How a person makes each kind of record. What it saves is what other operations take in their path.
actions:
  order: { method: POST, path: /api/orders, body: { note: "Order {run}" }, save: { order_id: id } }
secret_field: note                                # a text field of a record: the attack looks for the victim's words
"""


class RepoAt(Strict):
    url: str
    branch: str = "main"


class File(Settings):
    repos: dict[str, RepoAt | str] = {}

    def at(self) -> dict[str, Repo]:
        of = {n: RepoAt(url=r) if isinstance(r, str) else r for n, r in self.repos.items()}
        return {n: Repo(n, r.url, r.branch) for n, r in of.items()}


def open_home(home: Path) -> Security:
    file = home / FILE
    if not file.exists():
        raise ValueError(f"no {file}: run `security init`")
    try:
        said = File.model_validate(yaml.safe_load(file.read_text()) or {})
    except (yaml.YAMLError, ValidationError) as e:
        raise ValueError(f"{file}: {e}") from None
    con = tables.connect(home / "security.db")
    return Security(
        Lab(
            con=con,
            home=home,
            runs=home / "runs",
            repos=said.at,
            code=Clones(said.at, home / "work"),
            settings=said,
            note=lambda ticket, kind, at, **detail: event(con, ticket, kind, at, **detail),
        )
    )


def _init(home: Path) -> int:
    if (home / FILE).exists():
        raise ValueError(f"{home / FILE} is already there")
    (home / "staging").mkdir(parents=True, exist_ok=True)
    home.chmod(0o700)
    (home / FILE).write_text(START)
    if not (home / "scope.yaml").exists():
        (home / "scope.yaml").write_text(SCOPE)
    # The rules may go in git. What was found, and how it was proven, stays on this machine.
    (home / ".gitignore").write_text("security.db*\nruns/\nwork/\n")
    print(f"{home / FILE}: name your repos in it. {home / 'scope.yaml'}: how to use the app. Then `security scan`")
    return 0


def _print(rows: list[dict]) -> None:
    for r in rows:
        where = f"{r['file']}:{r['line']}" if r["line"] else r["file"]
        print(f"#{r['id']:<4} {r['severity']:<8} {r['status']:<8} {r['source']:<8} {where}  {r['title']}")


def _exit(gaps: list[str], bad: bool) -> int:
    """1: something is wrong. 3: nothing was, but not everything was looked at, so a CI job must not turn green."""
    for g in gaps:
        print(f"not covered: {g}", file=sys.stderr)
    return 1 if bad else 3 if gaps else 0


def cmd_scan(p: Security, a) -> int:
    key = f"scan-{int(time.time())}"
    tree = p.lab.code.throwaway(a.repo, key)
    try:
        res = p.scan(a.repo, tree)
    finally:
        p.lab.code.remove(a.repo, key)
    rows = source_review.findings(p.lab.con, a.repo)
    _print(rows)
    # There is no model here, so the review never runs: it is said, and it is not a reason to fail.
    said = [g for g in res["gaps"] if g != source_review.NO_REVIEW]
    if len(said) < len(res["gaps"]):
        print("no model read the source: only the scanners did", file=sys.stderr)
    return _exit(said, bool(source_review.failing(rows, a.fail_on)))


def cmd_attack(p: Security, a) -> int:
    res = p.attack(a.plant or [], repo=a.repo, name=time.strftime("rt-%Y%m%d-%H%M%S"), scanners=a.scanners)
    for f in res["findings"]:
        print(f"attack-{f['id']}  {f['severity']:<8} {f['title']}  ({', '.join(f['ops'])})")
    cov = surface.coverage(p.lab.con, [a.repo])
    if cov:
        print(f"{cov['answered']} of {len(cov['ops'])} operations answered")
        for o in cov["ops"]:
            if o["status"] not in surface.ANSWERED:
                print(f"  not tried: {o['op']}  {o['why']}")
    for g in res.get("gaps", []):
        print(f"not covered: {g}", file=sys.stderr)
    return 1 if res["findings"] else 0


def _changed(tree: Path, base: str) -> list[str]:
    def git(*args: str) -> list[str]:
        r = subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True)
        if r.returncode != 0:
            raise ValueError(f"git {args[0]}: {r.stderr.strip()[-300:]}")
        return [n for n in r.stdout.split("\0") if n]

    start = git("merge-base", base, "HEAD")[0].strip()
    names = git("diff", "--name-only", "-z", start) + git("ls-files", "-z", "--others", "--exclude-standard")
    return sorted(set(names))


def cmd_check(p: Security, a) -> int:
    changed = _changed(a.tree, a.base)
    if not changed:
        print(f"nothing changed since {a.base}")
        return 0
    out = p.lab.runs / "checks" / time.strftime("%Y%m%d-%H%M%S")
    got = p.check(a.ticket, a.repo, a.tree.resolve(), out, changed)
    for e in got.evidence:
        print(f"{e['check']}: {e['output_tail']}")
    s = got.summary
    if not s:
        print("this change reaches no route or page that can be attacked, so nothing was")
        return 0
    if s.get("error"):
        # The summary is fit for a public place, so it does not say why. Here it is only you.
        q = "SELECT json_extract(detail, '$.why') FROM events WHERE kind = 'security_checks' ORDER BY id DESC LIMIT 1"
        print(f"not checked: {p.lab.con.execute(q).fetchone()[0] or s['error']}", file=sys.stderr)
        return 3
    print(f"{s['passed']} attacks refused, {s['blocked_the_change']} got through, {s['advice']} worth a look")
    unlisted = s.get("routes_unlisted")
    late = s.get("changed_left_out", 0)
    n = s["changed_not_tried"] - late
    if n and not unlisted:  # worth knowing, and no reason to fail every change
        print(f"{n} routes this change can reach were not attacked: no attack fits them, or the app does not list them")
    missed = s["pages_not_tried"] + s["could_not_run"]
    gaps = [f"{missed} checks did not run"] if missed else []
    gaps += [f"{late} attacks or routes were left out: too many routes, or no time"] if late else []
    gaps += ["the copy did not say what it serves, so its routes were not attacked"] if unlisted else []
    return _exit(gaps, bool(got.evidence))


def cmd_verify(p: Security, a) -> int:
    res = p.verify(a.finding, time.strftime("rt-%Y%m%d-%H%M%S"))
    print(f"{res['outcome']}: finding {a.finding} is {res['status']}")
    return {"reproduced": 1, "blocked": 0}.get(res["outcome"], 3)


def cmd_findings(p: Security, a) -> int:
    _print(source_review.findings(p.lab.con, a.repo))
    for f in p.findings([a.repo]):
        if f.source == "attack" and f.status != "fixed":
            print(f"{f.id}  {f.severity:<8} {f.status:<8} {', '.join(f.operations)}  {f.title}")
    return 0


def cmd_export(p: Security, a) -> int:
    if a.format == "records":
        print(json.dumps([dump(f) for f in p.findings([a.repo])], indent=2))
    else:
        print(source_review.export(source_review.findings(p.lab.con, a.repo), a.format))
    return 0


def cmd_dismiss(p: Security, a) -> int:
    source_review.dismiss(p.lab, a.finding, a.reason, by="operator")
    print(f"finding {a.finding} dismissed")
    return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="security", description="Finds security flaws, and proves them on a copy")
    ap.add_argument("--home", type=Path, default=Path(os.environ.get("SECURITY_HOME", ".security")))
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="write security.yaml and scope.yaml")

    def add(name: str, fn, help: str, repo: bool = True):
        c = sub.add_parser(name, help=help)
        if repo:
            c.add_argument("--repo", help="needed when there are several")
        c.set_defaults(fn=fn, wants_repo=repo)
        return c

    c = add("scan", cmd_scan, "run the scanners on a repo's main branch")
    c.add_argument("--fail-on", choices=list(source_review.RANK), default="high")
    c = add("attack", cmd_attack, "attack a throwaway copy of a repo's main branch")
    c.add_argument("--plant", action="append", help="a drill: put this flaw in first, to see that it is found")
    c.add_argument("--scanners", action="store_true", help="also run nuclei and ZAP on the copy")
    c = add("check", cmd_check, "attack a change that is not merged yet")
    c.add_argument("--tree", type=Path, default=Path("."), help="the working copy with the change")
    c.add_argument("--base", default="origin/main")
    c.add_argument("--ticket", default="local")
    c = add("verify", cmd_verify, "run a finding's stored attack again", repo=False)
    c.add_argument("finding", type=int)
    add("findings", cmd_findings, "what is open")
    c = add("export", cmd_export, "the findings, for another tool")
    c.add_argument("--format", choices=["json", "sarif", "md", "records"], default="json")
    c = add("dismiss", cmd_dismiss, "a scanner was wrong, and why", repo=False)
    c.add_argument("finding", type=int)
    c.add_argument("--reason", required=True)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        if a.cmd == "init":
            return _init(a.home)
        p = open_home(a.home)
        if a.wants_repo:
            known = list(p.lab.repos())
            if a.repo is None and len(known) == 1:
                a.repo = known[0]
            if a.repo not in known:
                raise ValueError(f"--repo: name one of {', '.join(known) or f'the repos in {FILE} (none yet)'}")
        return a.fn(p, a)
    except KeyError as e:
        print(e.args[0], file=sys.stderr)
    except (ValueError, RuntimeError, OSError) as e:
        print(e, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
