"""Does this change break somebody who calls this repo?

Two checks, both against the commit the ticket's branch started from (so what others merged since is not blamed on it):

* Routes. The routes the branch serves are compared with those it started with. A route that is gone, or now asks for
  more or answers with less, is a finding when a call the system map knows of reaches it. The repo's own calls are read
  from the branch, since a page may be changed together with the API it uses.
* Contract. A caller may have a check of its own against this repo. Whoever asks runs it (`Contract`), at one fixed
  commit of the caller, against this repo as it was and then as the change leaves it. Only "passed before, fails now"
  is a finding: a caller's own tests usually mock the API and prove nothing here, and one that already failed is not
  this change's doing.

A break the approved plan declares goes ahead: a person read it, with its callers named. A caller outside the ticket's
project is never named, and only a person can weigh it. What could not be read is "not checked", never "no callers".

The pull request may be public and its repo in several projects, so the line for it has counts and no names.
"""

from __future__ import annotations

import sqlite3
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from swf_base.source import Source, git
from swf_records import Change as ChangeRecord
from swf_records import Check
from swf_records.parts import Agreed, Checkout, Contract, Verdict

from . import detect
from .paths import ANY, Route, shape
from .system_map import OUTSIDE, Key, Repo, Scope, Use, about

NAME = "known callers"


@dataclass
class Change:
    route: Route
    what: str  # after the route's name: "is gone", "now also needs field size"
    sure: bool = True


def served(facts: detect.Facts) -> dict[Key, Route]:
    """What a commit serves, as far as the code or an API document says; without what the repo says is wrong."""
    wrong = [detect.parse_op(x) for x in facts.declared.get("not_serves", [])]
    routes = {r.key: r for r in [*facts.documented, *facts.routes]}
    return {k: r for k, r in routes.items() if not any(m in (ANY, k[0]) and shape(p) == k[1] for m, p in wrong)}


def compare(old: detect.Facts, new: detect.Facts) -> dict[Key, Change]:
    """Code is compared with code. An API document only counts for a route the code never showed: a file somebody forgot
    to update must neither hide a removal nor invent one."""
    in_code, now_in_code = {r.key: r for r in old.routes}, {r.key: r for r in new.routes}
    now_documented = {r.key: r for r in new.documented}
    copies, now_copies = Counter(r.key for r in old.routes), Counter(r.key for r in new.routes)
    out = {}
    for key, was in served(old).items():
        now = now_in_code.get(key) or (None if key in in_code else now_documented.get(key))
        if now is None:
            out[key] = Change(was, "is gone", was.file not in new.unread_files)
        elif not was.exact and now_copies[key] < copies[key]:
            out[key] = Change(was, "may be gone", False)  # several routers could be at this address, and one left
        else:
            asks = sorted(set(now.needs) - set(was.needs))
            lost = sorted(set(was.gives or []) - set(now.gives)) if now.gives is not None else []
            said = [f"now also needs {', '.join(asks[:8])}"] if asks else []
            said += [f"no longer answers with {', '.join(lost[:8])}"] if lost else []
            if said:
                out[key] = Change(was, " and ".join(said))
    return out


def breaks_of(plan) -> list[tuple[Key, object]]:
    return [((m, shape(p)), b) for b in plan.breaks for m, p in [detect.parse_op(b.route)]]


def _names(uses: list[Use], scope: Scope) -> list[str]:
    """Callers as this project may read them, the unnamed one last."""
    names = sorted({scope.name(u.caller) for u in uses} - {OUTSIDE})
    return names + (["a caller " + OUTSIDE] if any(u.caller not in scope.names for u in uses) else [])


def declared_breaks(con: sqlite3.Connection, project: str | None, plan) -> tuple[list[str], dict[str, list[str]]]:
    """(what the person approving must be told, {route: the callers they were told of})."""
    if not plan.breaks:
        return [], {}
    scope = Scope(con, project, plan.repo)
    uses = scope.map.uses_of(plan.repo)
    here = scope.map.repos.get(plan.repo)
    out, told = [], {}
    for (method, path), b in breaks_of(plan):
        keys = [k for k in (here.routes if here else {}) if k[1] == path and (k[0] == method or ANY in (method, k[0]))]
        who = _names([u for u in uses if u.route in keys], scope)
        op = detect.line_of_text(b.route, 200)
        text = f"This plan breaks {op} on purpose. {detect.line_of_text(b.why, 400).rstrip('.')}."
        if not keys:
            text += " The factory does not know this route, so it cannot say who calls it."
        elif who:
            text += f" It is called by {', '.join(who)}."
        else:
            text += " No caller is known."
        out.append(text + " Is breaking it now all right?")
        for k in keys:
            told[" ".join(k)] = who
    return out, told


def check(
    con: sqlite3.Connection,
    change: ChangeRecord,
    project: str | None,
    at: Checkout,
    agreed: Agreed,
    contract: Contract,
    stores: Path,
) -> Verdict | None:
    git(at.path, "add", "-A")
    tree = git(at.path, "write-tree").decode().strip()  # the change is not committed yet
    old, new = detect.scan(Source(at.path, at.base)), detect.scan(Source(at.path, tree))
    scope = Scope(con, project, change.repo)
    routes, others = served(old), [n for n in scope.names if n != change.repo]
    needed = any(n in scope.map.repos and scope.map.depends(n, change.repo) for n in others)  # a library has no routes
    if not routes and not needed and not (others and (old.gaps or old.declared.get("serves"))):
        return None  # it serves nobody
    me = Repo(change.repo, at.base, "", None, about(old), routes, new.calls, set())
    scope.map.repos[change.repo] = me
    uses = scope.map.uses_of(change.repo)
    told = agreed.breaks

    evidence, holds, broken, excused = [], [], [], []
    for key, c in compare(old, new).items():
        hit = [u for u in uses if u.route == key]
        if not hit:
            continue
        who, op = _names(hit, scope), c.route.op
        inside = [u for u in hit if u.caller in scope.names]
        approved = told.get(" ".join(key))
        if approved is not None:
            new_ones = [w for w in who if w not in approved]
            excused.append(key)
            if new_ones:
                holds.append(
                    f"The approved plan breaks {op} on purpose, but {', '.join(new_ones)} was not known to call it when"
                    " the plan was approved. Go on anyway?"
                )
            continue
        if not c.sure:
            holds.append(f"{op} {'is not found' if c.what == 'is gone' else c.what}: part of the code could not be"
                         f" read, so nobody can say for sure. It is called by {', '.join(who)}.")  # fmt: skip
            continue
        broken.append(op)
        if inside:
            by = lambda u: "this repo" if u.caller == change.repo else u.caller  # noqa: E731
            places = [f"{by(u)} ({u.call.file}:{u.call.line})" for u in inside]
            evidence.append(
                {
                    "check": NAME,
                    "output_tail": f"{op} {c.what}, and it is still called by {', '.join(dict.fromkeys(places[:8]))}."
                    " Keep the route working for the callers it has, and add the new form beside it. A break on"
                    " purpose has to be in the plan a person approved.",
                }
            )
        if len(inside) < len(hit):
            holds.append(f"{op} {c.what}, and a caller {OUTSIDE} uses it. Go on only if its people know.")

    gaps = _gaps(scope, old, new, others)
    ran = [] if evidence else _contracts(change, scope, uses, tree, contract, stores)
    for r in ran:
        if r["result"] != "fail":
            continue
        meant = [k for k in excused if any(u.caller == r["caller"] and u.route == k for u in uses)]
        if meant:
            ops = ", ".join(routes[k].op for k in meant)
            holds.append(
                f"The contract check of {r['caller']} fails with this change. The approved plan breaks {ops} on"
                " purpose: is this failure what you expected?"
            )
        else:
            evidence.append(
                {
                    "check": f"contract of {r['caller']}",
                    "cmd": r["cmd"],
                    "output_tail": f"It passes with this repo as it was, and fails with this change:\n{r['tail']}",
                }
            )
    elsewhere = sum(scope.map.repos[n].about.get("unread_calls_total", 0) for n in others if n in scope.map.repos)
    said = _line(uses, broken, excused, holds, gaps, new, ran, elsewhere)
    failed = evidence or any(r["result"] == "fail" for r in ran)
    unsure = gaps or any(r["result"] == "not run" for r in ran)
    status = "fail" if failed else "warn" if holds else "unavailable" if unsure else "pass"
    data = {
        "routes": len(routes),
        "callers": _names(uses, scope),
        "broken": broken,
        "declared": [routes[k].op for k in excused],
        "contracts": [{k: r[k] for k in ("caller", "result")} for r in ran],
        "not_known": gaps,
    }
    return Verdict(Check(name=NAME, status=status, detail=said), evidence, " ".join(dict.fromkeys(holds)), data)


def _gaps(scope: Scope, old: detect.Facts, new: detect.Facts, others: list[str]) -> list[str]:
    """Why "nothing breaks" would be too much to say. No repo names: this is for the pull request too."""
    unread = sum(1 for n in others if n not in scope.map.repos or not scope.map.repos[n].sha)
    langs = sorted({x for n in others if n in scope.map.repos for x in scope.map.repos[n].cannot_call})
    known = [r for n in others if (r := scope.map.repos.get(n)) and r.sha]
    stale, part = sum(1 for r in known if r.error), sum(1 for r in known if r.about.get("notes"))
    out = [f"{unread} other {'repo' if unread == 1 else 'repos'} of this project not read yet"] if unread else []
    out += [f"{stale} other {'repo' if stale == 1 else 'repos'} could not be read again lately"] if stale else []
    out += [f"{part} other {'repo was' if part == 1 else 'repos were'} read only in part"] if part else []
    out += [f"routes served with {', '.join(old.gaps)} are not read"] if old.gaps else []
    out += [f"callers written in {', '.join(langs)} are not read"] if langs else []
    out += [f"{len(new.unread_files)} code files could not be read"] if new.unread_files else []
    out += ["routes the repo only declares are not checked"] if old.declared.get("serves") else []
    return out


def _line(uses, broken, excused, holds, gaps, new, ran, elsewhere) -> str:
    n = len({(u.caller, u.call.file, u.call.line) for u in uses})
    parts = []
    if broken:
        parts.append(f"{len(broken)} {'route' if len(broken) == 1 else 'routes'} with known callers would break")
    else:
        parts.append(f"no break found for the {n} known {'call' if n == 1 else 'calls'} to its routes")
    if excused:
        parts.append(f"{len(excused)} broken on purpose, as the approved plan says")
    if holds:
        parts.append("a person has to decide")
    if new.unread_calls:
        parts.append(f"calls in this repo with an address only known when it runs: {len(new.unread_calls)}")
    if elsewhere:
        parts.append(f"calls in other repos with an address only known when it runs: {elsewhere}")
    count = Counter(r["result"] for r in ran)
    words = {"pass": "passed", "fail": "failed", "broken before": "already failed before", "not run": "could not run"}
    if bare := count["no command"]:
        whom = "caller" if bare == 1 else "callers"
        parts.append(f"contract not checked for {bare} {whom} without a contract command")
    parts += [f"{count[k]} contract {'check' if count[k] == 1 else 'checks'} {w}" for k, w in words.items() if count[k]]
    return "; ".join([*parts, *gaps])


# ------------------------------------------------------------------------------------------------ contract checks


def _contracts(change, scope: Scope, uses: list[Use], tree: str, contract: Contract, stores: Path) -> list[dict]:
    """The contract check of every caller in this project, for whoever asked to run."""
    callers = [n for n in scope.names if n != change.repo and n in scope.map.repos and scope.map.repos[n].sha]
    callers = [n for n in callers if any(u.caller == n for u in uses) or scope.map.depends(n, change.repo)]
    out = []
    for name in callers if change.files else []:
        sha = scope.map.repos[name].sha
        read = lambda path, name=name, sha=sha: Source(stores / name, sha).read([path]).get(path, "")  # noqa: E731
        got = contract(name, sha, read, tree)
        if got:  # nothing: the caller is not one whoever asked works on
            out.append({"caller": name, **got})
    return out
