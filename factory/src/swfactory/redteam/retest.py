"""Security Lab phases 4 and 5: the stored proofs of known flaws, re-run on a change before anyone reviews it.

Four kinds of check run on a ticket's branch:
  own       the finding this ticket fixes: every proof must come back blocked, or the change goes back to the Dev
  standing  flaws fixed earlier in the same repo: one that works again on the branch, and not on main, was brought
            back by this change; at a blocking severity that stops it, otherwise it is shown as advice
  sibling   the same attack on routes like the one this ticket fixes: a flaw is often on more than one. One the
            change opened stops it like a standing flaw; one main already had is advice, not this ticket's to fix
  changed   every attack shape that fits each route the change can reach, known flaw or not: this is what catches a
            new one. A route is counted once; it stops the change when any shape works that main refuses, or the
            route is new on the branch

A proof that cannot run proves nothing. If it also cannot run on main the environment is at fault (a person looks);
if it runs on main, the change broke the ordinary use of the route, which is the Dev's to repair.

The Dev is told which operation failed, never the proof, so a fix cannot be written to the test.
"""

from __future__ import annotations

import contextlib
import json
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .. import db
from ..source_review import FLOORS
from . import generate, steps, surface
from .campaign import load_scope


@dataclass
class Check:
    finding: int
    title: str
    severity: str
    op: str
    kind: str  # own | standing | sibling | changed
    outcome: str
    reason: str
    main: str | None = None  # the outcome on main, when it was needed to tell who is at fault
    verdict: str = "pass"  # pass | block | advice | infra
    klass: str = "access-control"  # the attack shape, so the Dev is told the right thing to fix
    page: bool = False  # a browser proof: it checks what a page does with user text, not whether a route refuses


# What the server must do, and what the attack showed, worded per attack shape so the Dev is told the truth: a
# signed-out hole is not an access-control one. Kept vague enough for a public pull request (no payloads, no ids).
_FIX = {
    "access-control": "The server must check that the caller has access to the record.",
    "list-leak": "The server must scope the list to the caller's own rows.",
    "cross-tenant-create": "The server must check the caller owns the parent it is creating under.",
    "privilege-escalation": "The server must require the owner's role for this action, not mere membership.",
    "signed-out": "The server must require authentication on this operation.",
    "forbidden-field": "The server must not bind request fields the caller may not set; derive them from the session.",
    "session": "The server must invalidate the session on logout so the token stops working.",
    "cors": "The server must allow CORS only for known origins and not send credentials to untrusted ones.",
    "throttle": "The server must rate-limit failed sign-in attempts, per account and per address.",
    "sql-injection": "Bind user input as query parameters; never build SQL text from it.",
    "xss": "Show user text as text on the page; never hand it to the DOM as HTML without an allow-list sanitizer.",
    "path-traversal": "Confine file access to the intended folder; reject a name that resolves outside it.",
}
_REACH = {
    "access-control": "Any signed-in person can reach another person's record through this operation",
    "list-leak": "This operation lists another person's rows, not only the caller's",
    "cross-tenant-create": "This operation creates a record under another person's parent",
    "privilege-escalation": "A plain project member can perform this owner-only action",
    "signed-out": "This operation can be reached with no sign-in at all",
    "forbidden-field": "This operation lets the caller set a field they must not control, such as another's identity",
    "session": "A token still works on this operation after the user has logged out",
    "cors": "This operation reflects an untrusted origin and allows credentials, so any website can read a "
    "credentialed response",
    "throttle": "This operation does not throttle repeated wrong-password attempts (no limit within those tried)",
    "sql-injection": "Input to this operation is executed as part of a database query",
    "xss": "User text shown by this operation runs as script in another user's page",
    "path-traversal": "This operation reads a file by a name that can resolve outside its folder (path traversal)",
}


@dataclass
class Result:
    checks: list[Check] = field(default_factory=list)
    error: str = ""  # staging could not be built or started
    known: bool = False  # there was a known flaw to check, so not being able to is a person's to settle
    not_tried: int = 0  # operations the change can reach that no attack was run on
    pages_not_tried: int = 0  # browser proofs the change called for that did not run (no browser here, or no time)

    @property
    def infra(self) -> bool:
        return (self.known and bool(self.error)) or any(c.verdict == "infra" and c.kind == "own" for c in self.checks)

    def evidence(self) -> list[dict]:
        """What the Dev sees: the operation and what went wrong. Never the proof."""
        out = []
        for c in self.checks:
            if c.verdict != "block":
                continue
            fix = _FIX.get(c.klass, _FIX["access-control"])
            if c.outcome == steps.INCONCLUSIVE:
                why = "The security check could not run on the branch, though it runs on main: ordinary use by the "
                why += "record's owner no longer works. Keep it working for the owner."
            elif c.kind == "own":
                why = f"The flaw this ticket reports still works on the branch. {fix}"
            elif c.kind == "sibling":
                why = "This change opens, on a similar operation, the flaw this ticket is about; main does not have "
                why += f"it. {fix}"
            elif c.kind == "changed":
                why = f"{_REACH.get(c.klass, _REACH['access-control'])}; main does not allow that. {fix}"
            else:
                why = f"This change brings back a flaw that was fixed before; main does not have it. {fix}"
            out.append({"check": f"security check ({c.severity})", "output_tail": f"{c.op}: {why}"})
        return out

    def summary(self) -> dict:
        """Counts and verdicts for the report. No operations: a pull request may be public."""
        n = lambda v: sum(c.verdict == v for c in self.checks)  # noqa: E731
        # A changed route gets one check per attack shape; roll them up so the report counts routes, not proofs:
        # a route "refuses another person's record" only when every shape tried on it was refused.
        # A browser proof is counted apart: it asks whether a page runs user text, not whether a route refuses access.
        changed = [c for c in self.checks if c.kind == "changed" and not c.page]
        pages = [c for c in self.checks if c.kind == "changed" and c.page]
        changed_ops = {c.op for c in changed}
        refused = {op for op in changed_ops if all(c.verdict == "pass" for c in changed if c.op == op)}
        return {
            "own": sum(c.kind == "own" for c in self.checks),
            "standing": sum(c.kind == "standing" for c in self.checks),
            "similar_routes": sum(c.kind == "sibling" for c in self.checks),
            "changed_routes": len(changed_ops),
            "changed_passed": len(refused),
            "changed_not_tried": self.not_tried,
            "changed_pages": len(pages),
            "pages_passed": sum(c.verdict == "pass" for c in pages),
            "pages_not_tried": self.pages_not_tried,
            "known_passed": sum(c.verdict == "pass" and c.kind != "changed" for c in self.checks),
            "passed": n("pass"),
            "blocked_the_change": n("block"),
            "advice": n("advice"),
            "could_not_run": n("infra"),
            **({"error": "staging could not start"} if self.error else {}),
        }


def own_finding(con, ticket: str):
    """The real finding a ticket was filed for (drill tickets are never worked on)."""
    return con.execute(
        "SELECT f.* FROM redteam_findings f JOIN redteam_campaigns c ON c.id = f.campaign"
        " WHERE f.ticket = ? AND f.proofs_json IS NOT NULL AND c.plants = '' ORDER BY f.id LIMIT 1",
        (ticket,),
    ).fetchone()


def _wanted(con, ticket: str, repo: str) -> list[tuple[dict, str, dict]]:
    """(finding, kind, proof) to run: this ticket's own finding first, then every fixed one, each operation once."""
    own = own_finding(con, ticket)
    fixed = con.execute(
        "SELECT f.* FROM redteam_findings f JOIN redteam_campaigns c ON c.id = f.campaign"
        " WHERE f.status IN ('fixed', 'regressed') AND f.proofs_json IS NOT NULL AND c.target = ? ORDER BY f.id DESC",
        (repo,),
    ).fetchall()
    out, seen = [], set()
    for row, kind in [*([(own, "own")] if own else []), *((r, "standing") for r in fixed)]:
        for proof in json.loads(row["proofs_json"]):
            key = (proof["class"], proof["op"])
            if key not in seen:
                seen.add(key)
                out.append((dict(row), kind, proof))
    return out


def _severity(proof: dict) -> str:
    """How bad a new flaw of this shape is: the proof's own word (a stored script that can read the session token is
    worse than CWE-79's floor), else the floor for its CWE."""
    return proof.get("severity") or FLOORS.get(proof["cwe"], "high")


SIBLINGS = 8
CHANGED = 12  # attacks on routes the change can reach, nearest first
GATE_S = 600  # no new attack on a changed route after this long; what is left is counted as not tried


def _family(path: str) -> set[str]:
    """What makes routes alike: the id they take, or the kind of record they name."""
    return {p for p in path.split("/") if p and p != "api" and not (p[0] == "v" and p[1:].isdigit())}


def _siblings(ops: list[dict], scope: dict, own, done: set[str]) -> list[dict]:
    """Proofs for the operations most like the ones the finding is on, that no other check already covers."""
    mine: set[str] = set()
    for op in json.loads(own["ops_json"]).get("ops", []):
        mine |= _family(op.split(" ", 1)[1])
    alike = sorted(ops, key=lambda o: -len(mine & _family(o["path"])))
    proofs = [generate.access_control_proof(o, scope) for o in alike if mine & _family(o["path"])]
    return [p for p in proofs if p and p["op"] not in done][:SIBLINGS]


def _touched(tree: Path, changed: list[str]) -> list[dict]:
    names = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=tree,
        capture_output=True,
        text=True,
    ).stdout
    return surface.affected(tree, [n for n in names.split("\0") if n and (tree / n).is_file()], changed)


def _changed(
    ops: list[dict], touched: list[dict], scope: dict, done: set[tuple[str, str]], browser: bool = False
) -> tuple[list[dict], int]:
    """(proofs for the operations the change can reach, how many of those get none). `done` is the (class, op) pairs
    another check already runs, so a route keeps the shapes it is not yet covered for even when one shape is. With
    `browser`, a reached route's browser proofs run too (a server change can stop it escaping what a page shows)."""
    where, undocumented = surface.join(ops, touched)
    by_name = {f"{o['method']} {o['path']}": o for o in ops}
    chosen = list(where)[:CHANGED]  # cap the routes we reach, nearest first; a route yields one proof per fitting shape

    def shapes(o: dict) -> list[dict]:
        return generate.proofs_for(o, scope) + (generate.browser_proofs_for(o, scope) if browser else [])

    proofs = [p for op in chosen for p in shapes(by_name[op]) if (p["class"], p["op"]) not in done]
    # A reached route counts as tried if a shape fit it here or another check already covers it; only a route no
    # shape fits at all is "not tried".
    covered = {op for _, op in done}
    tried = {p["op"] for p in proofs} | (covered & set(chosen))
    untried = sum(op not in tried for op in chosen)
    return proofs, untried + (len(where) - len(chosen)) + len(undocumented)


def _frontend_changed(f, repo: str, changed: list[str] | None) -> bool:
    """The change edits the frontend the browser proofs open (scope `browser.frontend_dir`, default `frontend`). No
    route reaches a page's code, so without this a change that only touches the frontend would be checked by nothing."""
    if not changed or not f.spec.security.changed_routes:
        return False
    try:
        scope = load_scope(f, repo)
    except Exception:  # noqa: BLE001 - a repo with no scope has no browser proofs
        return False
    if not scope.get("browser_proofs"):
        return False
    top = (scope.get("browser") or {}).get("frontend_dir", "frontend").strip("/") + "/"
    return any(name.startswith(top) for name in changed)


def _new_on_branch(staging, out: Path, scope: dict, op: str) -> bool:
    """Main has no such operation, so whatever is wrong with it came with this change."""
    (out / "main").mkdir(exist_ok=True)
    (out / "main" / "scope.json").write_text(json.dumps(scope, indent=2))
    try:
        on_main = staging.recon(out / "main", control=True)["operations"]
    except Exception:  # noqa: BLE001 - nobody knows, and that is not evidence against the change
        return False
    return op not in {f"{o['method']} {o['path']}" for o in on_main}


def run(
    f, con, make_staging, ticket: str, repo: str, tree: Path, out: Path, now: float, changed: list[str] | None = None
) -> Result:
    """Run the checks for `ticket` on the code in `tree`. `make_staging(tree, scope)` builds the throwaway target."""
    wanted = _wanted(con, ticket, repo)
    touched = _touched(tree, changed) if changed and f.spec.security.changed_routes else []
    frontend = _frontend_changed(f, repo, changed)
    if not wanted and not touched and not frontend:
        return Result()  # nothing known, and the change reaches neither a route nor a page: no target is built
    out.mkdir(parents=True, exist_ok=True)
    res, on_main, staging = Result(known=bool(wanted)), False, None
    block_at = f.spec.security.block
    try:
        scope = load_scope(f, repo)
        staging = make_staging(tree, scope)
        staging.prepare([])
        in_browser = bool(getattr(staging, "browser", False))
        own = own_finding(con, ticket)
        if own or touched:
            (out / "scope.json").write_text(json.dumps(scope, indent=2))
            try:
                ops = staging.recon(out)["operations"]
                if own:
                    alike = _siblings(ops, scope, own, {p["op"] for _, _, p in wanted})
                    wanted += [(dict(own), "sibling", p) for p in alike]
                done = {(p["class"], p["op"]) for _, _, p in wanted}
                proofs, res.not_tried = _changed(ops, touched, scope, done, in_browser)
                about = {"id": 0, "title": "A route this change can reach"}
                wanted += [({**about, "severity": _severity(p)}, "changed", p) for p in proofs]
            except Exception as e:  # noqa: BLE001 - the ticket's own check still decides; the gap is recorded
                res.not_tried = len(touched)
                db.event(con, ticket, "security_siblings_error", now, error=f"{type(e).__name__}: {e}"[:300])
        if frontend:  # the pages changed: every browser proof runs, whatever routes the change reaches (last: see zip)
            done = {(p["class"], p["op"]) for _, _, p in wanted}
            pages = [p for p in generate.browser_proofs_for(None, scope) if (p["class"], p["op"]) not in done]
            if in_browser:
                about = {"id": 0, "title": "A page this change edits"}
                wanted += [({**about, "severity": _severity(p)}, "changed", p) for p in pages]
            else:
                res.pages_not_tried += len(pages)
        until = time.monotonic() + GATE_S
        for row, kind, proof in wanted:
            if kind == "changed" and time.monotonic() > until:
                if proof.get("view"):
                    res.pages_not_tried += 1
                else:
                    res.not_tried += 1
                continue
            r = staging.prove(out, proof)
            res.checks.append(
                Check(
                    row["id"],
                    row["title"],
                    row["severity"],
                    proof["op"],
                    kind,
                    r["outcome"],
                    r["reason"],
                    klass=proof["class"],
                    page=bool(proof.get("view")),
                )
            )
        for c, (_, _, proof) in zip(res.checks, wanted):  # noqa: B905 - checks left out for time are the last ones
            if c.outcome == steps.BLOCKED:
                continue
            if c.kind == "own" and c.outcome == steps.REPRODUCED:
                c.verdict = "block"  # the ticket exists to fix this, whatever main does
                continue
            if not on_main:
                staging.prepare_main()
                on_main = True
            c.main = staging.prove(out, proof, control=True)["outcome"]
            if c.outcome == steps.REPRODUCED:
                introduced = c.main == steps.BLOCKED or (
                    c.kind == "changed" and c.main != steps.REPRODUCED and _new_on_branch(staging, out, scope, c.op)
                )
                # Unknown on main is not evidence that this change is to blame.
                c.verdict = "block" if introduced and c.severity in block_at else "advice"
            elif c.main == steps.INCONCLUSIVE or c.kind == "changed":  # it may be meant to work differently now
                c.verdict = "infra"
            else:
                c.verdict = "block" if c.kind == "own" or c.severity in block_at else "advice"
    except Exception as e:  # noqa: BLE001 - docker, network or a broken build: recorded, and never read as a pass
        res.error = f"{type(e).__name__}: {e}"[:1000]
        for c in res.checks:
            if c.outcome != steps.BLOCKED and c.verdict == "pass":
                c.verdict = "infra"  # it stopped before this one was decided
    finally:
        if staging is not None:
            with contextlib.suppress(Exception):
                staging.teardown()
    for c in res.checks:
        con.execute(
            "INSERT INTO security_checks (ticket, repo, finding, op, kind, outcome, main_outcome, verdict, reason, at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ticket, repo, c.finding, c.op, c.kind, c.outcome, c.main, c.verdict, c.reason, now),
        )
    db.event(con, ticket, "security_checks", now, **res.summary(), why=res.error)
    return res
