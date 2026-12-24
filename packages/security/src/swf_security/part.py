"""All of this package as one object: what a factory asks for (swf_records.parts.Security)."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from swf_records import Finding, Proof
from swf_records.parts import Attacked

from . import campaign, retest, source_review, view
from .lab import Lab

# How this part's words for where a finding stands map to the record's.
STATUS = {"unverified": "unsure", "gone": "fixed", "rejected": "dismissed"}


class Security:
    def __init__(self, lab: Lab, staging: Callable[[Path | None, dict, str], campaign.Staging] | None = None):
        """`staging(tree, scope, name)` makes the throwaway copy to attack. `tree` None: of main."""
        self.lab = lab
        self.staging = staging or self._docker

    def _docker(self, tree: Path | None, scope: dict, name: str) -> campaign.Staging:
        return campaign.DockerStaging(self.lab, name, scope, tree=tree)

    def check(self, ticket: str, repo: str, tree: Path, out: Path, changed: list[str]) -> Attacked:
        if not self.lab.settings.enabled:
            return Attacked()
        now = self.lab.clock()
        name = f"{ticket.lower()}-{out.name.replace('verify-', 'v')}-{int(now)}"
        make = lambda tree, scope: self.staging(tree, scope, name)  # noqa: E731
        r = retest.run(self.lab, make, ticket, repo, tree, out, now, changed)
        told = r.checks or r.error or r.not_tried
        return Attacked(r.evidence(), r.summary() if told else {}, r.infra)

    def close(self, ticket: str, repo: str) -> str:
        row = retest.own_finding(self.lab.con, ticket) if self.lab.settings.enabled else None
        if row is None:
            return "none"
        if row["status"] == "fixed":
            return "fixed"
        now = self.lab.clock()
        try:
            scope = campaign.load_scope(self.lab, repo)
            res = campaign.verify_fixed(
                self.lab, self.staging(None, scope, f"{ticket.lower()}-main-{int(now)}"), row["id"]
            )
        except Exception as e:  # noqa: BLE001 - recorded; the finding stays open and is tried again
            self.lab.note(ticket, "security_close_error", now, error=f"{type(e).__name__}: {e}"[:500])
            return "unsure"
        if res["status"] == "fixed":
            return "fixed"
        return "reproduced" if res["outcome"] == "reproduced" else "unsure"

    def merged(self, ticket: str, repo: str, files: list[str], routes: int) -> None:
        view.after_merge(self.lab, ticket, repo, files, routes, self.lab.clock())

    def goal(self, repo: str, severity: str) -> dict:
        return view.goal(self.lab.con, repo, severity)

    def filed(self, signal: str, ticket: str) -> None:
        view.filed_by_goal(self.lab.con, signal, ticket)

    def tick(self) -> None:
        view.tick(self.lab)

    def findings(self, repos: list[str]) -> list[Finding]:
        """Flaws shown by an attack, then the ones read in the code."""
        con, marks, out = self.lab.con, ",".join("?" * len(repos)) or "NULL", []
        for r in con.execute(
            "SELECT f.*, c.target FROM redteam_findings f JOIN redteam_campaigns c ON c.id = f.campaign"
            f" WHERE f.status != 'duplicate' AND c.plants = '' AND c.target IN ({marks}) ORDER BY f.id",
            repos,
        ):
            works = None if r["still_works"] is None else bool(r["still_works"])
            out.append(
                Finding(
                    id=f"attack-{r['id']}",
                    repo=r["target"],
                    source="attack",
                    severity=r["severity"],
                    cwe=r["cwe"],
                    title=r["title"],
                    why=r["impact"],
                    operations=json.loads(r["ops_json"]).get("ops", []),
                    proven=bool(r["verified"]),
                    proof=Proof(kind="replay", where=r["chain_dir"], still_works=works, checked_at=r["checked_at"]),
                    status=STATUS.get(r["status"], r["status"]),
                    ticket=r["ticket"] or "",
                    found_at=r["found_at"],
                    fixed_at=r["fixed_at"],
                )
            )
        for r in con.execute(f"SELECT * FROM source_findings WHERE repo IN ({marks}) ORDER BY id", repos):
            out.append(
                Finding(
                    id=f"source-{r['id']}",
                    **{k: r[k] for k in ("repo", "source", "severity", "cwe", "title", "why", "fix", "file", "line")},
                    status=STATUS.get(r["status"], r["status"]),
                    ticket=r["ticket"] or "",
                    found_at=r["found_at"],
                )
            )
        return out

    # ---- looking after it

    def attack(self, plants: list[str], *, repo: str | None = None, name: str, **how) -> dict:
        """A whole campaign on a throwaway copy of main."""
        staging = self.staging(None, campaign.load_scope(self.lab, repo), name)
        return campaign.run_campaign(self.lab, staging, plants, campaign=name, repo=repo, **how)

    def verify(self, finding: int, name: str) -> dict:
        """Run a finding's stored attack again, on a throwaway copy of its repo's main."""
        repo = view.repo_of(self.lab.con, "attack", finding)
        if repo is None:
            raise KeyError(f"no finding {finding}")
        return campaign.verify_fixed(self.lab, self.staging(None, campaign.load_scope(self.lab, repo), name), finding)

    def scan(self, repo: str, tree: Path, **how) -> dict:
        return source_review.scan(self.lab, repo, tree, **how)
