"""Pull requests (layer 06), behind an adapter so GitLab or Bitbucket can follow. Only the orchestrator calls it,
after the agents have finished, so the GitHub credential never enters a sandbox.
"""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class PullRequest:
    number: int
    url: str


@dataclass
class PrStatus:
    state: str  # OPEN | MERGED | CLOSED
    review_decision: str  # APPROVED | CHANGES_REQUESTED | REVIEW_REQUIRED | ""
    review_comments: list[str] = field(default_factory=list)


class GitHost(Protocol):
    def open_pr(self, repo_url: str, branch: str, base: str, title: str, body: str, draft: bool) -> PullRequest: ...

    def status(self, repo_url: str, number: int) -> PrStatus: ...

    def pr_shas(self, repo_url: str, number: int) -> dict:
        """{base_sha, head_sha, merge_sha} of a PR (benchmark cases replay from base_sha)."""
        ...

    def comment(self, repo_url: str, number: int, body: str) -> None: ...

    def thread(self, repo_url: str, number: int) -> list[dict]:
        """The PR's conversation and review-line comments: [{id, author, body, path, line, diff_hunk}]."""
        ...

    def can_write(self, repo_url: str, login: str) -> bool:
        """Whether this GitHub user has write, maintain or admin access to the repo."""
        ...

    def find_revert(self, repo_url: str, number: int, marker: str) -> dict | None:
        """A merged PR that reverts this one (GitHub's revert button titles it 'Revert "<title>"')."""
        ...


def _repo(repo_url: str) -> str:
    return repo_url.rstrip("/").removesuffix(".git").split("github.com/")[-1]


class GhCli:
    def _gh(self, *args: str) -> str:
        p = subprocess.run(["gh", *args], capture_output=True, text=True, timeout=120)
        if p.returncode != 0:
            raise RuntimeError(f"gh {' '.join(args[:3])} failed: {p.stderr.strip()[-1500:]}")
        return p.stdout

    def open_pr(self, repo_url: str, branch: str, base: str, title: str, body: str, draft: bool) -> PullRequest:
        repo = _repo(repo_url)
        existing = json.loads(
            self._gh("pr", "list", "--repo", repo, "--head", branch, "--state", "open", "--json", "number,url")
        )
        if existing:
            n = existing[0]["number"]
            self._gh("pr", "edit", str(n), "--repo", repo, "--title", title, "--body", body)
            return PullRequest(n, existing[0]["url"])
        args = ["pr", "create", "--repo", repo, "--head", branch, "--base", base, "--title", title, "--body", body]
        url = self._gh(*args, *(["--draft"] if draft else [])).strip().splitlines()[-1]
        return PullRequest(int(url.rstrip("/").split("/")[-1]), url)

    def status(self, repo_url: str, number: int) -> PrStatus:
        d = json.loads(
            self._gh("pr", "view", str(number), "--repo", _repo(repo_url), "--json", "state,reviewDecision,reviews")
        )
        comments = [r.get("body", "") for r in d.get("reviews", []) if r.get("state") == "CHANGES_REQUESTED"]
        return PrStatus(d["state"], d.get("reviewDecision") or "", [c for c in comments if c])

    def pr_shas(self, repo_url: str, number: int) -> dict:
        d = json.loads(
            self._gh(
                "pr", "view", str(number), "--repo", _repo(repo_url), "--json", "baseRefOid,headRefOid,mergeCommit"
            )
        )
        return {
            "base_sha": d["baseRefOid"],
            "head_sha": d["headRefOid"],
            "merge_sha": (d.get("mergeCommit") or {}).get("oid"),
        }

    def comment(self, repo_url: str, number: int, body: str) -> None:
        self._gh("pr", "comment", str(number), "--repo", _repo(repo_url), "--body", body)

    def can_write(self, repo_url: str, login: str) -> bool:
        try:
            d = json.loads(self._gh("api", f"repos/{_repo(repo_url)}/collaborators/{login}/permission"))
        except RuntimeError:  # not a collaborator (404) or unknown user
            return False
        return d.get("permission") in ("admin", "maintain", "write")

    def thread(self, repo_url: str, number: int) -> list[dict]:
        repo = _repo(repo_url)
        out = []
        for kind in ("issues", "pulls"):  # conversation comments, then comments on review lines
            for c in json.loads(self._gh("api", f"repos/{repo}/{kind}/{number}/comments?per_page=100")):
                out.append(
                    {
                        "id": f"{kind}-{c['id']}",
                        "author": (c.get("user") or {}).get("login", ""),
                        "body": c.get("body") or "",
                        "path": c.get("path"),
                        "line": c.get("line"),
                        "diff_hunk": c.get("diff_hunk"),
                    }
                )
        return out

    def find_revert(self, repo_url: str, number: int, marker: str) -> dict | None:
        items = json.loads(
            self._gh(
                "pr",
                "list",
                "--repo",
                _repo(repo_url),
                "--state",
                "merged",
                "--search",
                f'Revert in:title "{marker}"',
                "--json",
                "number,title,url,mergedAt",
                "--limit",
                "10",
            )
        )
        return next((i for i in items if i["title"].startswith("Revert") and marker in i["title"]), None)


class FakeGitHost:
    """In-memory GitHost for tests and dry runs."""

    def __init__(self):
        self.prs: dict[int, dict] = {}
        self.reverts: dict[int, dict] = {}  # PR number -> the PR that reverted it

    def open_pr(self, repo_url: str, branch: str, base: str, title: str, body: str, draft: bool) -> PullRequest:
        for n, pr in self.prs.items():
            if pr["branch"] == branch and pr["state"] == "OPEN":
                pr.update(title=title, body=body)
                return PullRequest(n, pr["url"])
        n = len(self.prs) + 1
        self.prs[n] = {
            "branch": branch,
            "base": base,
            "title": title,
            "body": body,
            "draft": draft,
            "state": "OPEN",
            "review": "REVIEW_REQUIRED",
            "comments": [],
            "url": f"{repo_url.rstrip('/')}/pull/{n}",
        }
        return PullRequest(n, self.prs[n]["url"])

    def status(self, repo_url: str, number: int) -> PrStatus:
        pr = self.prs[number]
        return PrStatus(pr["state"], pr["review"], list(pr["comments"]))

    def find_revert(self, repo_url: str, number: int, marker: str) -> dict | None:
        return self.reverts.get(number)

    def pr_shas(self, repo_url: str, number: int) -> dict:
        pr = self.prs[number]
        return {k: pr.get(k) for k in ("base_sha", "head_sha", "merge_sha")}

    def comment(self, repo_url: str, number: int, body: str) -> None:
        self.prs[number].setdefault("posted", []).append(body)

    def thread(self, repo_url: str, number: int) -> list[dict]:
        return list(self.prs[number].get("thread", []))

    writers: set[str] = {"alice", "reviewer"}

    def can_write(self, repo_url: str, login: str) -> bool:
        return login in self.writers


class FileGitHost(FakeGitHost):
    """FakeGitHost persisted to a JSON file, so the runner, console and CLI of one instance share its PRs (the demo
    instance). Merging is done by `factory demo merge`, which really merges the branch into the local origin."""

    def __init__(self, path):
        super().__init__()
        from pathlib import Path

        self.path = Path(path)
        self.writers = {"alice", "reviewer", "demo"}

    def _load(self) -> None:
        if self.path.exists():
            d = json.loads(self.path.read_text())
            self.prs = {int(k): v for k, v in d.get("prs", {}).items()}

    def _save(self) -> None:
        self.path.write_text(json.dumps({"prs": self.prs}, indent=2))

    def open_pr(self, *a, **kw):
        self._load()
        pr = super().open_pr(*a, **kw)
        self._save()
        return pr

    def status(self, repo_url: str, number: int):
        self._load()
        return super().status(repo_url, number)

    def thread(self, repo_url: str, number: int) -> list[dict]:
        self._load()
        return super().thread(repo_url, number)

    def comment(self, repo_url: str, number: int, body: str) -> None:
        self._load()
        super().comment(repo_url, number, body)
        self._save()

    def pr_shas(self, repo_url: str, number: int) -> dict:
        self._load()
        return super().pr_shas(repo_url, number)

    def find_revert(self, repo_url: str, number: int, marker: str):
        self._load()
        return super().find_revert(repo_url, number, marker)


def make_githost(f):
    if f.spec.githost.kind == "local":
        return FileGitHost(f.path(f.spec.paths.state_db).parent / "githost.json")
    return GhCli()
