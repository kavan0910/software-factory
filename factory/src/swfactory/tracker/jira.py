"""JiraTracker: Jira Cloud over REST API v3 with httpx, behind the same interface as LocalTracker.

Not yet exercised against a live site (none exists for the POC yet); covered by unit tests against a mocked
transport. The API token is read from the macOS Keychain (service tracker.jira.token_keychain, account = the bot
email), never from files or the environment.
"""

from __future__ import annotations

import time
from datetime import datetime

import httpx

from .base import Comment, Issue


def _ts(iso: str) -> float:
    return datetime.strptime(iso.replace("Z", "+0000"), "%Y-%m-%dT%H:%M:%S.%f%z").timestamp()


def _adf_text(node) -> str:
    """Flatten Atlassian Document Format to plain text (comments and descriptions)."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    kind = node.get("type")
    if kind == "text":
        return node.get("text", "")
    if kind == "mention":
        return "@" + node.get("attrs", {}).get("text", "").lstrip("@")
    if kind == "hardBreak":
        return "\n"
    inner = "".join(_adf_text(c) for c in node.get("content", []))
    return inner + ("\n" if kind in ("paragraph", "heading", "listItem", "codeBlock") else "")


def _adf(body: str, mention_id: str | None) -> dict:
    paragraphs = []
    for i, para in enumerate(body.split("\n")):
        content = []
        if i == 0 and mention_id:
            content += [{"type": "mention", "attrs": {"id": mention_id}}, {"type": "text", "text": " "}]
        if para:
            content.append({"type": "text", "text": para})
        paragraphs.append({"type": "paragraph", "content": content})
    return {"type": "doc", "version": 1, "content": paragraphs}


FIELDS = ["summary", "description", "reporter", "assignee", "status", "issuetype", "project", "updated"]


class JiraTracker:
    def __init__(self, site: str, email: str, token: str, bot: str, transport: httpx.BaseTransport | None = None):
        self.bot = bot
        self.client = httpx.Client(
            base_url=site.rstrip("/") + "/rest/api/3",
            auth=(email, token),
            headers={"Accept": "application/json"},
            timeout=30,
            transport=transport,
        )
        self._bot_id: str | None = None
        self._account_ids: dict[str, str] = {}

    @classmethod
    def from_keychain(cls, site: str, email: str, service: str, bot: str) -> JiraTracker:
        import keyring

        token = keyring.get_password(service, email)
        if not token:
            raise RuntimeError(f"No Jira token in Keychain (service {service!r}, account {email!r})")
        return cls(site, email, token, bot)

    def _req(self, method: str, path: str, **kw) -> dict:
        for attempt in range(4):
            r = self.client.request(method, path, **kw)
            if r.status_code == 429 and attempt < 3:  # rate limited: honour Retry-After
                time.sleep(float(r.headers.get("Retry-After", 2)))
                continue
            r.raise_for_status()
            return r.json() if r.content else {}
        raise RuntimeError("unreachable")

    def bot_account_id(self) -> str:
        if self._bot_id is None:
            self._bot_id = self._req("GET", "/myself")["accountId"]
        return self._bot_id

    def search_assigned(self, projects: list[str], issue_types: list[str]) -> list[Issue]:
        quote = lambda xs: ", ".join(f'"{x}"' for x in xs)  # noqa: E731
        jql = (
            f"assignee = {self.bot_account_id()} AND project in ({quote(projects)})"
            f" AND issuetype in ({quote(issue_types)}) ORDER BY updated ASC"
        )
        out, token = [], None
        while True:
            body = {
                "jql": jql,
                "maxResults": 50,
                "fields": FIELDS,
            }
            if token:
                body["nextPageToken"] = token
            page = self._req("POST", "/search/jql", json=body)
            out += [self._issue(i) for i in page.get("issues", [])]
            token = page.get("nextPageToken")
            if not token:
                return out

    def linked_bugs(self, key: str, since: float) -> list[Issue]:
        """Bug tickets created since the merge that mention this ticket (the 14-day monitor)."""
        day = time.strftime("%Y-%m-%d", time.gmtime(since))
        jql = f'issuetype = Bug AND text ~ "\\"{key}\\"" AND created >= "{day}" AND key != {key}'
        page = self._req(
            "POST",
            "/search/jql",
            json={
                "jql": jql,
                "maxResults": 50,
                "fields": FIELDS,
            },
        )
        return [self._issue(i) for i in page.get("issues", [])]

    PRIORITY = {"critical": "Highest", "high": "High", "medium": "Medium", "low": "Low"}

    def create(
        self,
        project: str,
        title: str,
        description: str,
        reporter: str,
        issue_type: str = "Bug",
        assignee: str | None = None,
        priority: str = "",
    ) -> Issue:
        """File an issue as the Factory Bot (the red team's auto-filed bugs). Reporter is the bot's own account."""
        fields = {
            "project": {"key": project},
            "issuetype": {"name": issue_type},
            "summary": title[:250],
            "description": _adf(description, None),
            "labels": ["software-factory", reporter.replace(" ", "-")],
        }
        if priority:
            fields["priority"] = {"name": self.PRIORITY.get(priority.lower(), priority)}
        if assignee:
            fields["assignee"] = {"accountId": self.bot_account_id() if assignee == self.bot else assignee}
        created = self._req("POST", "/issue", json={"fields": fields})
        return self.get_issue(created["key"])

    def get_issue(self, key: str) -> Issue:
        return self._issue(self._req("GET", f"/issue/{key}"))

    def pictures(self, key: str, max_bytes: int, most: int) -> list[tuple[str, bytes]]:
        """The issue's picture attachments (design.py checks their bytes). `redirect=false`: Jira sends the file itself,
        so the token never follows a redirect to another host."""
        found = self._req("GET", f"/issue/{key}", params={"fields": "attachment"})["fields"].get("attachment") or []
        out = []
        for a in found:
            if a.get("mimeType", "").startswith("image/") and a.get("size", 0) <= max_bytes and len(out) < most:
                r = self.client.get(f"/attachment/content/{int(a['id'])}", params={"redirect": "false"})
                r.raise_for_status()
                out.append((f"attachment {a.get('filename', '')}"[:100], r.content))
        return out

    def comments(self, key: str, after_id: str | None = None) -> list[Comment]:
        out, start = [], 0
        while True:
            page = self._req(
                "GET", f"/issue/{key}/comment", params={"startAt": start, "maxResults": 100, "orderBy": "created"}
            )
            for c in page.get("comments", []):
                if after_id is None or int(c["id"]) > int(after_id):
                    out.append(
                        Comment(
                            c["id"],
                            key,
                            c["author"].get("accountId", ""),
                            _adf_text(c["body"]).strip(),
                            _ts(c["created"]),
                        )
                    )
            start += len(page.get("comments", []))
            if start >= page.get("total", 0) or not page.get("comments"):
                return out

    def add_comment(self, key: str, body: str, mention: str | None = None) -> Comment:
        c = self._req("POST", f"/issue/{key}/comment", json={"body": _adf(body, mention)})
        return Comment(c["id"], key, self.bot, body, _ts(c["created"]), (mention,) if mention else ())

    def set_status(self, key: str, status: str) -> None:
        options = self._req("GET", f"/issue/{key}/transitions")["transitions"]
        match = next((t for t in options if t["to"]["name"].lower() == status.lower()), None)
        if match is None:
            available = ", ".join(t["to"]["name"] for t in options)
            raise ValueError(f"{key}: no transition to status {status!r} (available: {available})")
        self._req("POST", f"/issue/{key}/transitions", json={"transition": {"id": match["id"]}})

    @staticmethod
    def _issue(i: dict) -> Issue:
        f = i["fields"]
        return Issue(
            key=i["key"],
            project=f["project"]["key"],
            issue_type=f["issuetype"]["name"],
            title=f.get("summary") or "",
            description=_adf_text(f.get("description")).strip(),
            reporter=(f.get("reporter") or {}).get("accountId", ""),
            assignee=(f.get("assignee") or {}).get("accountId"),
            status=f["status"]["name"],
            updated=_ts(f["updated"]),
        )
