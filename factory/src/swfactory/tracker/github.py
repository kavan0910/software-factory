"""GitHubTracker: GitHub Issues over the REST API with httpx, behind the same interface as LocalTracker and JiraTracker.

Each configured repo has a tracker prefix, so issue #12 of owner/payments-api is PAY-12 everywhere else (projects,
branches, the console). An open issue becomes a ticket when it carries the start label (`factory`) or is assigned to
the configured login.

Anyone can open or comment on an issue of a public repo, so this layer decides who counts:
  - The label or the assignment must have been made by someone with write access. GitHub asks for triage rights to
    label, but an issue template can put a label on any stranger's issue and an Action can label from the text, so
    the issue's events are read to see who really did it.
  - Only the issue's author and people with write access are heard. Other people's comments are dropped here, so they
    never answer a question, change a spec, wake a blocked ticket or reach an agent.
  - The factory's own comments start with an invisible marker. One counts as the factory's only if the signed-in
    account wrote it AND it carries the marker: nobody else can forge one, and an owner who lends the factory their
    own login can still reply as a person.

GitHub has no statuses: one `factory: <status>` label at a time stands in for them. "Won't Do" also closes the issue
as not planned. "Done" does not close it: the pull request says "Closes owner/repo#12", so the merge does.

The token comes from the keychain (service tracker.github.token_keychain, account `token`), else from `gh auth token`.
It is read when first needed, kept in memory only, and never part of an error message.
"""

from __future__ import annotations

import re
import subprocess
import time
from datetime import UTC, datetime
from urllib.parse import quote

import httpx

from .base import Comment, Issue, TrackerUnavailable

API = "https://api.github.com"
HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "User-Agent": "software-factory",
}
BOT = "Software Factory"  # the author shown on the factory's comments; the space means no GitHub login can be this
MARKER = "<!-- software-factory:comment -->"
STATUS_PREFIX = "factory: "
WRITERS = ("admin", "maintain", "write")
PER_PAGE = 100
WRITER_TTL_S = 300  # how long a "can write" answer is kept, so taking access away works within minutes
READER_TTL_S = 900  # longer for "cannot": a crowd of strangers must not use up the rate limit
MAX_WAIT_S = 3600
MAX_CACHED = 500

_KEY = re.compile(r"([A-Z][A-Z0-9]{1,9})-([1-9]\d*)")
# A fenced block is kept as written; elsewhere an HTML comment is text GitHub hides from whoever labelled the issue.
_HIDDEN = re.compile(r"(^```[^\n]*\n.*?^```[ \t]*$)|<!--.*?(?:-->|\Z)", re.S | re.M)
_MENTION = re.compile(r"(?<![\w`./])@(?=[A-Za-z0-9])")


class GitHubError(RuntimeError):
    """GitHub refused a request, and waiting will not change that."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _ts(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def _clean(text: str | None) -> str:
    """Issue text as a person sees it on the page: no hidden HTML comments, plain line endings."""
    return _HIDDEN.sub(lambda m: m.group(1) or "", (text or "").replace("\r\n", "\n")).strip()


def _login(user: dict | None) -> str:
    return (user or {}).get("login") or "ghost"  # a deleted account has no user


def gh_auth_token() -> str:
    """The token of the gh CLI's own sign-in."""
    try:
        p = subprocess.run(
            ["gh", "auth", "token", "--hostname", "github.com"], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        raise TrackerUnavailable("no GitHub token is stored and the gh CLI is not available") from None
    if p.returncode != 0 or not p.stdout.strip():
        raise TrackerUnavailable("no GitHub token is stored and gh is not signed in: run `gh auth login`")
    return p.stdout.strip()


def stored_or_gh_token(service: str) -> str:
    import keyring

    try:
        token = keyring.get_password(service, "token")
    except Exception as e:  # never fall back here: the factory would start posting as somebody else
        raise TrackerUnavailable(f"the keychain could not be read ({type(e).__name__})") from None
    return token or gh_auth_token()


class GitHubTracker:
    def __init__(
        self,
        repos: dict[str, str],
        token,
        label: str = "factory",
        login: str = "",
        transport: httpx.BaseTransport | None = None,
        clock=time.time,
    ):
        """`token` is a function, called on the first request, so a console can start before anyone is signed in."""
        self.bot = BOT
        self.repos, self.label, self.assign_to, self.clock = dict(repos), label, login, clock
        self.client = httpx.Client(base_url=API, headers=HEADERS, timeout=30, transport=transport)
        self.skipped: dict[str, str] = {}  # key or prefix -> why the last search left it out
        self._read_token, self._token, self._me = token, None, None
        self._wait_until = 0.0
        self._pages: dict[str, tuple[str, object]] = {}  # URL -> (ETag, body); an unchanged page costs no rate limit
        self._writers: dict[tuple[str, str], tuple[bool, float]] = {}
        self._started: dict[str, str] = {}  # key -> the issue's updated_at when its start was last found in order
        self._authors: dict[str, int | None] = {}
        self._comment_times: dict[str, str] = {}
        self._labels: set[tuple[str, str]] = set()

    @classmethod
    def from_keychain(cls, repos: dict[str, str], service: str, label: str, login: str) -> GitHubTracker:
        return cls(repos, lambda: stored_or_gh_token(service), label, login)

    # ---- requests ----

    def _send(self, method: str, path: str, headers: dict | None = None, **kw) -> httpx.Response:
        now = self.clock()
        if now < self._wait_until:
            at = time.strftime("%H:%M:%S", time.localtime(self._wait_until))
            raise TrackerUnavailable(f"GitHub's rate limit is used up: nothing is sent before {at}")
        if self._token is None:
            self._token = self._read_token()
        try:
            r = self.client.request(
                method, path, headers={**(headers or {}), "Authorization": f"Bearer {self._token}"}, **kw
            )
        except httpx.TransportError as e:
            raise TrackerUnavailable(f"could not reach GitHub ({type(e).__name__})") from None
        if r.is_success or r.status_code == 304:
            return r
        try:
            said = str(r.json().get("message", ""))[:200]
        except (ValueError, AttributeError):
            said = ""
        what = f"GitHub answered {r.status_code} to {method} {path}: {said}"
        if r.status_code in (403, 429):
            wait = self._rate_wait(r, said)
            if wait:
                self._wait_until = now + wait
            raise TrackerUnavailable(what)
        if r.status_code == 401:  # read the token and the login again next time: someone may have signed in
            self._token = self._me = None
            raise TrackerUnavailable(what)
        if r.status_code >= 500:
            raise TrackerUnavailable(what)
        if r.is_redirect:  # not followed: the old name may belong to someone else tomorrow
            raise GitHubError(r.status_code, f"{path} has moved: update the repo's name in the settings")
        raise GitHubError(r.status_code, what)

    def _rate_wait(self, r: httpx.Response, said: str) -> float:
        """Seconds to stay quiet after a 403 or 429, or 0 when it is a missing permission and not a limit."""

        def number(name: str) -> float | None:
            try:
                return float(r.headers[name])
            except (KeyError, ValueError):
                return None

        after, reset = number("retry-after"), number("x-ratelimit-reset")
        if after is not None:
            wait = after
        elif number("x-ratelimit-remaining") == 0 and reset is not None:
            wait = reset - self.clock()
        elif r.status_code == 429 or "rate limit" in said.lower():
            wait = 60
        else:
            return 0
        return min(max(wait, 1), MAX_WAIT_S)

    def _get(self, path: str, **params):
        """A conditional GET: GitHub answers 304, free of the rate limit, while nothing has changed."""
        url = str(httpx.URL(path, params=params))
        known = self._pages.get(url)
        r = self._send("GET", path, params=params, headers={"If-None-Match": known[0]} if known else None)
        if r.status_code == 304 and known:
            return known[1]
        body = r.json()
        if r.headers.get("etag"):
            if len(self._pages) >= MAX_CACHED:
                self._pages.clear()
            self._pages[url] = (r.headers["etag"], body)
        return body

    def _all(self, path: str, **params) -> list[dict]:
        out, page = [], 1
        while True:
            got = self._get(path, **params, per_page=PER_PAGE, page=page)
            out += got
            if len(got) < PER_PAGE:
                return out
            page += 1

    def _where(self, key: str) -> tuple[str, int]:
        m = _KEY.fullmatch(key)
        if not m or m.group(1) not in self.repos:
            raise KeyError(f"{key} does not belong to any repo set up for GitHub Issues")
        return self.repos[m.group(1)], int(m.group(2))

    # ---- people ----

    def login(self) -> str:
        """The account the factory is signed in with."""
        if self._me is None:
            self._me = self._get("/user")["login"]
        return self._me

    def can_write(self, repo: str, login: str) -> bool:
        k = (repo, login.lower())
        ok, until = self._writers.get(k, (False, 0.0))
        if self.clock() < until:
            return ok
        try:
            d = self._get(f"/repos/{repo}/collaborators/{quote(login, safe='')}/permission")
            ok = d.get("permission") in WRITERS
        except GitHubError as e:
            if e.status != 404:  # 404: an app, a deleted account, or not a collaborator
                raise
            ok = False
        self._writers[k] = (ok, self.clock() + (WRITER_TTL_S if ok else READER_TTL_S))
        return ok

    def public(self, project: str) -> bool:
        """Whether everyone can read this prefix's issues (the red team does not file its findings there)."""
        return not self._get(f"/repos/{self.repos[project]}").get("private", False)

    def _started_by_writer(self, key: str, repo: str, i: dict) -> bool:
        """Whether someone with write access put on the label or made the assignment that starts this issue."""
        if self._started.get(key) == i["updated_at"]:
            return True
        labelled_by = assigned_by = None
        for e in self._all(f"/repos/{repo}/issues/{i['number']}/events"):  # oldest first: the last one counts
            if e.get("event") == "labeled" and self._is_start_label(e.get("label")):
                labelled_by = e.get("actor")
            elif e.get("event") == "assigned" and self._is_assignee(e.get("assignee")):
                assigned_by = e.get("assigner") or e.get("actor")
        who = [labelled_by if any(map(self._is_start_label, i.get("labels", []))) else None]
        who.append(assigned_by if any(map(self._is_assignee, i.get("assignees") or [])) else None)
        ok = any(w and w.get("login") and self.can_write(repo, w["login"]) for w in who)
        if ok:
            self._started[key] = i["updated_at"]
        return ok

    def _is_start_label(self, label: dict | None) -> bool:
        return (label or {}).get("name", "").lower() == self.label.lower()

    def _is_assignee(self, user: dict | None) -> bool:
        return bool(self.assign_to) and (user or {}).get("login", "").lower() == self.assign_to.lower()

    # ---- Tracker protocol ----

    def search_assigned(self, projects: list[str], issue_types: list[str]) -> list[Issue]:
        out, self.skipped = [], {}
        for prefix, repo in self.repos.items():
            if prefix not in projects:
                continue
            found: dict[int, dict] = {}
            try:
                for by in ({"labels": self.label}, {"assignee": self.assign_to} if self.assign_to else None):
                    if by:
                        path = f"/repos/{repo}/issues"
                        for i in self._all(path, state="open", sort="created", direction="asc", **by):
                            if "pull_request" not in i:  # GitHub lists pull requests as issues too
                                found[i["number"]] = i
                for n in sorted(found):
                    issue = self._issue(prefix, found[n])
                    if issue.issue_type not in issue_types:
                        continue
                    if self._started_by_writer(issue.key, repo, found[n]):
                        out.append(issue)
                    else:
                        self.skipped[issue.key] = "labelled or assigned by someone without write access"
            except GitHubError as e:  # one repo that moved or cannot be seen must not stop the others
                self.skipped[prefix] = str(e)
        return out

    def get_issue(self, key: str) -> Issue:
        return self._issue(key.rsplit("-", 1)[0], self._raw(key))

    def _raw(self, key: str) -> dict:
        repo, n = self._where(key)
        try:
            i = self._get(f"/repos/{repo}/issues/{n}")
        except GitHubError as e:
            if e.status in (404, 410):
                raise KeyError(f"no issue {key}") from None
            raise
        if "pull_request" in i:
            raise KeyError(f"no issue {key}: #{n} is a pull request")
        return i

    def comments(self, key: str, after_id: str | None = None) -> list[Comment]:
        """What the issue's author, people with write access and the factory itself wrote, oldest first."""
        repo, n = self._where(key)
        params = {}
        if after_id and after_id in self._comment_times:
            params["since"] = self._comment_times[after_id]  # by update time, so an edited old comment comes too
        if key not in self._authors:
            self.get_issue(key)
        out = []
        rows = self._all(f"/repos/{repo}/issues/{n}/comments", **params)
        for c in sorted(rows, key=lambda c: c["id"]):
            if after_id and c["id"] <= int(after_id):
                continue
            user = c.get("user") or {}
            if not user.get("login"):
                continue
            body = c.get("body") or ""
            own = body.startswith(MARKER) and user["login"].lower() == self.login().lower()
            writer = own or self.can_write(repo, user["login"])
            if not writer and user.get("id") != self._authors[key]:
                continue
            self._remember_time(str(c["id"]), c["created_at"])
            who = self.bot if own else user["login"]
            out.append(Comment(str(c["id"]), key, who, _clean(body), _ts(c["created_at"]), own=own, writer=writer))
        return out

    def _remember_time(self, comment_id: str, created_at: str) -> None:
        if len(self._comment_times) >= MAX_CACHED * 10:
            self._comment_times.clear()  # the next read of each issue is a full one
        # A second earlier: `since` works in whole seconds, and two comments can share one.
        self._comment_times[comment_id] = datetime.fromtimestamp(_ts(created_at) - 1, UTC).strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )

    def latest_comment_id(self, key: str) -> str | None:
        """Where a new ticket starts reading. An issue often has a discussion before it is labelled; read as replies,
        it would answer questions nobody had asked yet."""
        seen = self.comments(key)
        return seen[-1].id if seen else None

    def add_comment(self, key: str, body: str, mention: str | None = None) -> Comment:
        repo, n = self._where(key)
        # Agents write some of this text, after reading an issue anyone may have written: only the person the factory
        # means to call is mentioned (a zero-width space breaks every other @name).
        text = (f"@{mention} " if mention else "") + _MENTION.sub("@​", body)
        c = self._send("POST", f"/repos/{repo}/issues/{n}/comments", json={"body": f"{MARKER}\n{text}"}).json()
        self._remember_time(str(c["id"]), c["created_at"])
        return Comment(
            str(c["id"]), key, self.bot, text, _ts(c["created_at"]), (mention,) if mention else (), True, True
        )

    def set_status(self, key: str, status: str) -> None:
        repo, n = self._where(key)
        i, want = self._raw(key), STATUS_PREFIX + status
        names = [x["name"] for x in i.get("labels", [])]
        for old in names:
            if old.startswith(STATUS_PREFIX) and old != want:
                try:
                    self._send("DELETE", f"/repos/{repo}/issues/{n}/labels/{quote(old, safe='')}")
                except GitHubError as e:
                    if e.status != 404:  # someone took it off first
                        raise
        if want not in names:
            self._ensure_label(repo, want)
            self._send("POST", f"/repos/{repo}/issues/{n}/labels", json={"labels": [want]})
        if status == "Won't Do" and i.get("state") == "open":
            self._send("PATCH", f"/repos/{repo}/issues/{n}", json={"state": "closed", "state_reason": "not_planned"})

    def _ensure_label(self, repo: str, name: str) -> None:
        if (repo, name) in self._labels:
            return
        try:
            body = {"name": name, "color": "6e7781", "description": "Set by the Software Factory"}
            self._send("POST", f"/repos/{repo}/labels", json=body)
        except GitHubError as e:
            if e.status != 422:  # 422: it is already there
                raise
        self._labels.add((repo, name))

    def linked_bugs(self, key: str, since: float) -> list[Issue]:
        """Issues labelled bug, opened since the merge in any configured repo, whose text names this ticket."""
        home, n = self._where(key)
        anywhere = rf"(?<![\w-]){key}(?!\d)|(?<![\w./-]){re.escape(home)}(?:#|/issues/){n}(?!\d)"
        anywhere += rf"|github\.com/{re.escape(home)}/issues/{n}(?!\d)"
        out = []
        day = datetime.fromtimestamp(since, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        for prefix, repo in self.repos.items():
            named = re.compile(anywhere + (rf"|(?<![\w/])#{n}(?!\d)" if repo == home else ""), re.I)
            for i in self._all(f"/repos/{repo}/issues", labels="bug", state="all", since=day):
                if "pull_request" in i or _ts(i["created_at"]) < since or (repo == home and i["number"] == n):
                    continue
                if named.search(f"{i['title']}\n{_clean(i.get('body'))}"):
                    out.append(self._issue(prefix, i))
        return out

    # ---- used by the factory's own lanes and by the pull request ----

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
        """File an issue as the factory's account. The factory assigns only itself, which here is the start label."""
        if project not in self.repos:
            raise KeyError(f"{project} does not belong to any repo set up for GitHub Issues")
        repo = self.repos[project]
        labels = [issue_type.lower()] if issue_type in ("Bug", "Task") else []
        labels += [self.label] if assignee else []
        for name in labels:
            self._ensure_label(repo, name)
        notes = [f"Priority: {priority}"] if priority else []
        notes.append(f"Filed by the Software Factory ({reporter}).")
        body = _MENTION.sub("@​", description) + "\n\n" + "\n".join(notes)
        made = self._send(
            "POST", f"/repos/{repo}/issues", json={"title": title[:250], "body": body, "labels": labels}
        ).json()
        return self._issue(project, made)

    def closing_line(self, key: str) -> str:
        """For the pull request's text: merging it closes the issue, as people expect on GitHub."""
        try:
            repo, n = self._where(key)
        except KeyError:  # a ticket from the tracker used before this one
            return ""
        return f"Closes {repo}#{n}"

    def _issue(self, prefix: str, i: dict) -> Issue:
        key = f"{prefix}-{i['number']}"
        self._authors[key] = (i.get("user") or {}).get("id") or -1  # -1: a deleted account, which cannot comment
        names = [x["name"] for x in i.get("labels", [])]
        lower = {x.lower() for x in names}
        status = next((x.removeprefix(STATUS_PREFIX) for x in names if x.startswith(STATUS_PREFIX)), "")
        assignees = i.get("assignees") or []
        return Issue(
            key=key,
            project=prefix,
            issue_type="Bug" if "bug" in lower else "Task" if "task" in lower else "Story",
            title=i.get("title") or "",
            description=_clean(i.get("body")),
            reporter=_login(i.get("user")),
            assignee=assignees[0]["login"] if assignees else None,
            status=status or ("Open" if i.get("state") == "open" else "Closed"),
            updated=_ts(i["updated_at"]),
        )
