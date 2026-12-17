"""Where `sentry` charter objectives read issues.

- LocalSentry: a stand-in table in the state DB (there is no Sentry project for the pilot yet). Issues are raised
  with `factory sentry add` (Phase 10's staging canary will raise them too). It mirrors Sentry's "resolved in
  commit": when the ticket filed for an issue merges, the issue is marked resolved by that ticket.
- SentryApi: Sentry's REST API (GET /api/0/projects/{org}/{project}/issues/?query=...), token from the Keychain.
  Built against Sentry's documented API and tested only with a mocked transport, like the Jira adapter.
"""

from __future__ import annotations

import re

from .config import Factory


def _matches(query: str, title: str, culprit: str) -> bool:
    words = [w for w in query.split() if not w.startswith("is:")]
    hay = f"{title} {culprit}".lower()
    return all(w.lower() in hay for w in words)


class LocalSentry:
    kind = "local"

    def __init__(self, con, project: str, clock):
        self.con, self.project, self.clock = con, project, clock

    def add(self, title: str, culprit: str = "", level: str = "error", count: int = 1) -> int:
        now = self.clock()
        row = self.con.execute(
            "SELECT id FROM sentry_issues WHERE project = ? AND title = ? AND culprit = ? AND status = 'unresolved'",
            (self.project, title, culprit),
        ).fetchone()
        if row:  # the same error again: one issue, more events (Sentry groups by fingerprint)
            self.con.execute(
                "UPDATE sentry_issues SET count = count + ?, last_seen = ? WHERE id = ?", (count, now, row["id"])
            )
            return row["id"]
        cur = self.con.execute(
            "INSERT INTO sentry_issues (project, title, culprit, level, count, first_seen, last_seen)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (self.project, title, culprit, level, count, now, now),
        )
        return cur.lastrowid

    def issues(self, query: str = "is:unresolved") -> list[dict]:
        status = "resolved" if "is:resolved" in query else "unresolved"
        rows = self.con.execute(
            "SELECT * FROM sentry_issues WHERE project = ? AND status = ? ORDER BY id", (self.project, status)
        ).fetchall()
        return [
            {
                "id": str(r["id"]),
                "title": r["title"],
                "culprit": r["culprit"],
                "count": r["count"],
                "level": r["level"],
                "first_seen": r["first_seen"],
                "resolved_by": r["resolved_by"],
            }
            for r in rows
            if _matches(query, r["title"], r["culprit"])
        ]

    def resolve(self, issue_id: str, by: str) -> bool:
        cur = self.con.execute(
            "UPDATE sentry_issues SET status = 'resolved', resolved_at = ?, resolved_by = ? WHERE id = ?"
            " AND status = 'unresolved'",
            (self.clock(), by, int(issue_id)),
        )
        return cur.rowcount > 0


class SentryApi:
    kind = "api"

    def __init__(self, url: str, org: str, project: str, token: str, transport=None):
        import httpx

        self.org, self.project = org, project
        self.client = httpx.Client(
            base_url=url.rstrip("/"), headers={"Authorization": f"Bearer {token}"}, timeout=20, transport=transport
        )

    @classmethod
    def from_keychain(cls, url: str, org: str, project: str, service: str) -> SentryApi:
        import keyring

        token = keyring.get_password(service, org)
        if not token:
            raise RuntimeError(f"No Sentry token in Keychain (service {service!r}, account {org!r})")
        return cls(url, org, project, token)

    def issues(self, query: str = "is:unresolved") -> list[dict]:
        r = self.client.get(f"/api/0/projects/{self.org}/{self.project}/issues/", params={"query": query})
        r.raise_for_status()
        return [
            {
                "id": str(i["id"]),
                "title": i.get("title", ""),
                "culprit": i.get("culprit", ""),
                "count": int(i.get("count") or 0),
                "level": i.get("level", "error"),
                "first_seen": i.get("firstSeen"),
            }
            for i in r.json()
        ]

    def resolve(self, issue_id: str, by: str) -> bool:
        return False  # real Sentry resolves an issue itself (resolved in a release / commit), not the factory


def make_sentry(f: Factory, con, clock):
    from .integrations import apply_overrides

    apply_overrides(f)  # settings an admin saved in the console win over factory.yaml
    s = f.spec.sentry
    if s.kind == "api":
        return SentryApi.from_keychain(s.url, s.org, s.project, s.token_keychain)
    return LocalSentry(con, s.project, clock)


def signal_id(signal: str) -> str | None:
    m = re.fullmatch(r"sentry:(\d+)", signal or "")
    return m.group(1) if m else None
