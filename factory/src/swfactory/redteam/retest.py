"""Security Lab phases 4 and 5: the stored proofs of known flaws, re-run on a change before anyone reviews it.

Three kinds of check run on a ticket's branch:
  own       the finding this ticket fixes: every proof must come back blocked, or the change goes back to the Dev
  standing  flaws fixed earlier in the same repo: one that works again on the branch, and not on main, was brought
            back by this change; at a blocking severity that stops it, otherwise it is shown as advice
  sibling   the same attack on routes like the one this ticket fixes: a flaw is often on more than one. One the
            change opened stops it like a standing flaw; one main already had is advice, not this ticket's to fix

A proof that cannot run proves nothing. If it also cannot run on main the environment is at fault (a person looks);
if it runs on main, the change broke the ordinary use of the route, which is the Dev's to repair.

The Dev is told which operation failed, never the proof, so a fix cannot be written to the test.
"""

from __future__ import annotations

import contextlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from .. import db
from . import generate, steps
from .campaign import load_scope


@dataclass
class Check:
    finding: int
    title: str
    severity: str
    op: str
    kind: str  # own | standing | sibling
    outcome: str
    reason: str
    main: str | None = None  # the outcome on main, when it was needed to tell who is at fault
    verdict: str = "pass"  # pass | block | advice | infra


@dataclass
class Result:
    checks: list[Check] = field(default_factory=list)
    error: str = ""  # staging could not be built or started

    @property
    def infra(self) -> bool:
        return bool(self.error) or any(c.verdict == "infra" and c.kind == "own" for c in self.checks)

    def evidence(self) -> list[dict]:
        """What the Dev sees: the operation and what went wrong. Never the proof."""
        out = []
        for c in self.checks:
            if c.verdict != "block":
                continue
            if c.outcome == steps.INCONCLUSIVE:
                why = "The security check could not run on the branch, though it runs on main: ordinary use by the "
                why += "record's owner no longer works. Keep it working for the owner."
            elif c.kind == "own":
                why = "The flaw this ticket reports still works on the branch. The server must check, on this "
                why += "operation, that the caller has access to the record."
            elif c.kind == "sibling":
                why = (
                    "This change opens, on a similar operation, the flaw this ticket is about; main does not have it. "
                )
                why += "The server must check there too that the caller has access to the record."
            else:
                why = "This change brings back a flaw that was fixed before; main does not have it. Restore the check."
            out.append({"check": f"security check ({c.severity})", "output_tail": f"{c.op}: {why}"})
        return out

    def summary(self) -> dict:
        """Counts and verdicts for the report. No operations: a pull request may be public."""
        n = lambda v: sum(c.verdict == v for c in self.checks)  # noqa: E731
        return {
            "own": sum(c.kind == "own" for c in self.checks),
            "standing": sum(c.kind == "standing" for c in self.checks),
            "similar_routes": sum(c.kind == "sibling" for c in self.checks),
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


SIBLINGS = 8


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


def run(f, con, make_staging, ticket: str, repo: str, tree: Path, out: Path, now: float) -> Result:
    """Run the checks for `ticket` on the code in `tree`. `make_staging(tree, scope)` builds the throwaway target."""
    wanted = _wanted(con, ticket, repo)
    if not wanted:
        return Result()  # nothing known about this repo: no target is built
    out.mkdir(parents=True, exist_ok=True)
    res, on_main, staging = Result(), False, None
    block_at = f.spec.security.block
    try:
        scope = load_scope(f, repo)
        staging = make_staging(tree, scope)
        staging.prepare([])
        if own := own_finding(con, ticket):
            (out / "scope.json").write_text(json.dumps(scope, indent=2))
            try:
                ops = staging.recon(out)["operations"]
                alike = _siblings(ops, scope, own, {p["op"] for _, _, p in wanted})
                wanted += [(dict(own), "sibling", p) for p in alike]
            except Exception as e:  # noqa: BLE001 - the ticket's own check still decides; the gap is recorded
                db.event(con, ticket, "security_siblings_error", now, error=f"{type(e).__name__}: {e}"[:300])
        for row, kind, proof in wanted:
            r = staging.prove(out, proof)
            res.checks.append(
                Check(row["id"], row["title"], row["severity"], proof["op"], kind, r["outcome"], r["reason"])
            )
        for c, (_, _, proof) in zip(res.checks, wanted, strict=True):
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
                introduced = c.main == steps.BLOCKED
                # Unknown on main is not evidence that this change is to blame.
                c.verdict = "block" if introduced and c.severity in block_at else "advice"
            elif c.main == steps.INCONCLUSIVE:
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
