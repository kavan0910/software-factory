"""Confluence Cloud, read only: one space per project, kept in that project's knowledge base (rag.py).

    list the space (ids and versions) -> drop what is gone -> read only the pages whose version changed -> index them

* Settings come from the console (Settings > Integrations > Confluence) or `confluence:` in factory.yaml; the API token
  is in the keychain (service `factory/confluence`, account = the email). Only https://<name>.atlassian.net is ever
  contacted, redirects are refused, and only the cursor is taken from a "next page" link, so a reply can't send the
  token anywhere else.
* The factory reads with one account, so it indexes what that account can read, and everyone in the project can then
  see those passages, whoever may open the page in Confluence. That is why only an admin links a space.
* A page leaves the index only when Confluence says so about that page: the listing reached its end without it, and
  asking for it by id answers "not found" or "not allowed", or shows it in the bin or in another space. A listing that
  failed, stopped half-way or came back malformed removes nothing. Neither does a sign-in that stopped working:
  Confluence can answer it as an anonymous visitor who sees no pages, so the account is checked at the start and again
  before anything is removed.
* `tick` runs from the line on an interval and starts each sync in its own process (`factory kb sync --project P`), like
  the source scans: a big space takes minutes and tickets don't wait. A lease keeps two syncs of one project apart.

Covered by tests against a mocked transport; not yet run against a live site.
"""

from __future__ import annotations

import contextlib
import html
import json
import os
import random
import re
import socket
import sqlite3
import subprocess
import sys
import time
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

import httpx

from . import db, integrations, rag
from .embedding import EmbedderUnavailable

SOURCE = "confluence"
API = "/wiki/api/v2"
SITE = re.compile(r"https://[a-z0-9][a-z0-9-]{0,62}\.atlassian\.net")
SPACE_KEY = re.compile(r"~?[A-Za-z0-9._:-]{1,200}")
PAGE_SIZE = 250  # the most Confluence gives at once
TRIES = 4
MAX_WAIT_S = 60  # asked to wait longer than this: stop, and go on at the next sync
RETRY_S = 900  # after a sync that failed, or that never said how it ended
LEASE_S = 900
GIVE_UP_AFTER = 5  # pages failing in a row: Confluence is in trouble, not the pages


class ConfluenceError(ValueError):
    """Why a sync could not go on, safe to show a person: it never holds a token, a URL's query or a page's text."""


class TryLater(ConfluenceError):
    def __init__(self, wait_s: float):
        super().__init__(f"Confluence asked the factory to wait {max(1, round(wait_s / 60))} min")
        self.wait_s = wait_s


class Unlinked(Exception):
    """The space was taken off the project while it was being read."""


def check_site(raw: str) -> str:
    """The site's address, when it is one the token may be sent to."""
    site = (raw or "").strip().rstrip("/").lower().removesuffix("/wiki")
    if not SITE.fullmatch(site):
        raise ConfluenceError("the Confluence site must look like https://yourteam.atlassian.net")
    return site


# ------------------------------------------------------------------------------------------------ the adapter


class Confluence:
    def __init__(
        self, site: str, email: str, token: str, transport: httpx.BaseTransport | None = None, sleep=time.sleep
    ):
        self.site, self.sleep = check_site(site), sleep
        self.client = httpx.Client(
            base_url=self.site,
            auth=(email, token),
            headers={"Accept": "application/json"},
            timeout=30,
            transport=transport or integrations._TRANSPORT,
            follow_redirects=False,
        )

    def _get(self, path: str, **params) -> dict | None:
        """The answer as an object; None when Confluence says this account can't see it (403, 404)."""
        why = ""
        for attempt in range(TRIES):
            wait = 2.0**attempt * random.uniform(0.7, 1.3)
            try:
                r = self.client.get(path, params=params)
            except httpx.TransportError as e:
                why = f"could not reach Confluence ({type(e).__name__})"
            else:
                if r.status_code == 200:
                    try:
                        body = r.json()
                    except ValueError:
                        body = None
                    if not isinstance(body, dict):
                        raise ConfluenceError("Confluence sent an answer the factory can't read")
                    return body
                if r.status_code in (403, 404):
                    return None
                if r.status_code == 401:
                    raise ConfluenceError("Confluence refused the sign-in: check the email and the token")
                if r.status_code == 429:
                    asked = _seconds(r.headers.get("Retry-After"))
                    wait = asked * random.uniform(1, 1.1) if asked else wait * 5
                    if wait > MAX_WAIT_S or attempt == TRIES - 1:
                        raise TryLater(max(wait, MAX_WAIT_S))
                elif r.status_code < 500:  # a redirect or a refusal: asking again changes nothing
                    raise ConfluenceError(f"Confluence gave an unexpected answer (HTTP {r.status_code})")
                why = f"Confluence is having trouble (HTTP {r.status_code})"
            if attempt < TRIES - 1:
                self.sleep(wait)
        raise ConfluenceError(why)

    def check_account(self) -> str:
        """The signed-in account's name. With a token that stopped working, Confluence may answer as if nobody had
        signed in, and nobody sees no pages: that must not look like an empty space."""
        me = self._get("/wiki/rest/api/user/current")
        if me is None or not me.get("accountId") or me.get("type") == "anonymous":
            raise ConfluenceError("Confluence did not accept the account: check the email and the token")
        return str(me.get("displayName") or "")[:80]

    def space_id(self, key: str) -> str | None:
        body = self._get(f"{API}/spaces", keys=key, limit=PAGE_SIZE)
        for s in _results(body):
            if isinstance(s, dict) and str(s.get("key", "")).lower() == key.lower() and _is_id(s.get("id")):
                return str(s["id"])
        return None

    def versions(self, space_id: str, max_pages: int) -> dict[str, int]:
        """Every current page of the space and its version: all of them, or an error. A caller may take a page that is
        missing here for one that has gone."""
        out: dict[str, int] = {}
        cursors: set[str] = set()
        cursor = None
        while True:
            more = {"cursor": cursor} if cursor else {}
            body = self._get(f"{API}/spaces/{space_id}/pages", status="current", sort="id", limit=PAGE_SIZE, **more)
            for p in _results(body):
                number = (p.get("version") or {}).get("number") if isinstance(p, dict) else None
                if not isinstance(number, int) or not _is_id(p.get("id")):
                    raise ConfluenceError("Confluence sent a page list the factory can't read")
                if p.get("status", "current") == "current":
                    out[str(p["id"])] = number
            if len(out) > max_pages:
                raise ConfluenceError(
                    f"the space has more than {max_pages} pages: raise confluence.max_pages in factory.yaml"
                )
            links = body.get("_links") if isinstance(body.get("_links"), dict) else {}
            following = links.get("next")
            if not following:
                return out
            cursor = (parse_qs(urlsplit(str(following)).query).get("cursor") or [""])[0]
            if not cursor or cursor in cursors:
                raise ConfluenceError("Confluence's page list did not come to an end")
            cursors.add(cursor)

    def page(self, page_id: str, body: bool = True) -> dict | None:
        """One page: {space, current, version, title, storage}. None: gone, or this account may not read it."""
        p = self._get(f"{API}/pages/{page_id}", **({"body-format": "storage"} if body else {}))
        if p is None:
            return None
        number = (p.get("version") or {}).get("number") if isinstance(p.get("version"), dict) else None
        storage = ((p.get("body") or {}).get("storage") or {}).get("value") if body else ""
        if str(p.get("id")) != page_id or not isinstance(number, int) or not isinstance(storage, str):
            raise ConfluenceError("Confluence sent a page the factory can't read")
        return {
            "space": str(p.get("spaceId")),
            "current": p.get("status") == "current",
            "version": number,
            "title": str(p.get("title") or ""),
            "storage": storage,
        }


def _is_id(v) -> bool:
    return bool(re.fullmatch(r"\d{1,20}", str(v)))  # it goes into an address


def _results(body: dict | None) -> list:
    if body is None:
        raise ConfluenceError("the Confluence account may not list this space")
    if not isinstance(body.get("results"), list):
        raise ConfluenceError("Confluence sent a list the factory can't read")
    return body["results"]


def _seconds(header: str | None) -> float:
    return float(header) if header and re.fullmatch(r"\d{1,6}(\.\d+)?", header.strip()) else 0.0


# ------------------------------------------------------------------------------------------------ a page as text

_SETTINGS = re.compile(  # a macro's settings and a task's number are not something anyone wrote to be read
    r"<ac:(parameter|task-id|task-uuid|placeholder)\b[^<>]*(?<!/)>(?:(?!</?ac:\1\b).)*</ac:\1>", re.S
)


def page_html(title: str, storage: str) -> bytes:
    """Confluence's storage format as the plain HTML rag.extract_text reads. Code blocks sit in CDATA, which an HTML
    reader skips; table cells would run together; the page's title becomes the first heading, above its own."""
    first, *rest = storage.split("<![CDATA[")
    out = [first]
    for part in rest:
        code, _, after = part.partition("]]>")
        out += ["<pre>", html.escape(code), "</pre>", after]
    s = _SETTINGS.sub("", "".join(out))
    s = re.sub(r"</t([dh])>", r" | </t\1>", s)
    s = re.sub(r"<(/?)h([1-5])\b", lambda m: f"<{m[1]}h{int(m[2]) + 1}", s)
    s = re.sub(r"</h([1-6])>", r"</h\1><br/>", s)
    return f"<h1>{html.escape(' '.join(title.split()))}</h1><br/>{s}".encode()


# ------------------------------------------------------------------------------------------------ settings and links


@dataclass(frozen=True)
class Settings:
    site: str
    email: str


def settings(f, con: sqlite3.Connection) -> Settings | None:
    """What an admin saved in the console, else factory.yaml, else None: not connected. Read each time, so a change
    works at once."""
    v = {"site": f.spec.confluence.site, "email": f.spec.confluence.email}
    if integrations.is_enabled(con, SOURCE):
        v = integrations.saved_values(con, SOURCE)
    return Settings(v["site"], v["email"]) if v.get("site") and v.get("email") else None


def connect(f, con: sqlite3.Connection) -> Confluence:
    s = settings(f, con)
    if s is None:
        raise ConfluenceError("Confluence is not connected: an admin does that in Settings > Integrations")
    token = integrations.read_secret(integrations.REGISTRY[SOURCE], {"email": s.email})
    if not token:
        raise ConfluenceError("there is no Confluence token in this computer's keychain")
    return Confluence(s.site, s.email, token)


def link(con: sqlite3.Connection, project: str, space: str | None, by: str = "") -> None:
    """Give a project its space, or take it away (None). The pages of the old one go at once."""
    space = (space or "").strip()
    if space and not SPACE_KEY.fullmatch(space):
        raise ConfluenceError("that is not a space key: it is the part after /spaces/ in the space's address")
    with db.transaction(con):
        row = con.execute("SELECT space FROM kb_spaces WHERE project = ?", (project,)).fetchone()
        if row and row["space"] == space:
            return
        con.execute("DELETE FROM kb_docs WHERE project = ? AND source = ?", (project, SOURCE))
        con.execute("DELETE FROM kb_spaces WHERE project = ?", (project,))
        if space:
            con.execute("INSERT INTO kb_spaces (project, space, added_by) VALUES (?, ?, ?)", (project, space, by))


def _lease(project: str) -> str:
    return f"kb-sync:{project}"


def _running(con: sqlite3.Connection, project: str, now: float) -> bool:
    held = db.get_control(con, f"lease:{_lease(project)}")
    return bool(held) and float(held.rpartition("|")[2]) > now


def view(f, con: sqlite3.Connection, project: str, now: float) -> dict:
    """What the console and the command line show about a project's space."""
    out = {"connected": settings(f, con) is not None, "every_h": f.spec.confluence.sync_every_h, "space": None}
    row = con.execute("SELECT * FROM kb_spaces WHERE project = ?", (project,)).fetchone()
    if row is None:
        return out
    status, detail = row["status"], row["detail"]
    if _running(con, project, now):
        status, detail = "running", ""
    elif status == "running":
        status, detail = "error", "the last sync stopped before it finished; it runs again by itself"
    counts = json.loads(row["counts_json"])
    return {**out, "space": row["space"], "status": status, "detail": detail, "synced_at": row["synced_at"],
            "tried_at": row["tried_at"], "counts": counts}  # fmt: skip


# ------------------------------------------------------------------------------------------------ the sync


def sync(f, con: sqlite3.Connection, store: rag.Store, project: str, client: Confluence | None = None) -> dict:
    """Bring a project's pages up to date. Returns {ok, status, detail, counts} and records the same for the console.
    Pages already done stay done when it stops early, and the next sync goes on from there."""
    now = store.clock()
    row = con.execute("SELECT space FROM kb_spaces WHERE project = ?", (project,)).fetchone()
    if row is None:
        return {"ok": False, "status": "error", "detail": f"no Confluence space is linked to {project}", "counts": {}}
    space = row["space"]
    owner = f"{socket.gethostname()}:{os.getpid()}:{id(store)}"
    if db.acquire_lease(con, _lease(project), owner, now, LEASE_S):
        return {"ok": False, "status": "running", "detail": "a sync of this project is already running", "counts": {}}
    counts = {"pages": 0, "updated": 0, "removed": 0, "failed": 0}
    wait, complete = RETRY_S, False
    try:
        con.execute(
            "UPDATE kb_spaces SET status = 'running', detail = '', tried_at = ?, next_at = ? WHERE project = ?",
            (now, now + RETRY_S, project),
        )
        try:
            detail = _sync(
                client or connect(f, con), store, project, space, counts, f.spec.confluence.max_pages,
                alive=lambda: db.acquire_lease(con, _lease(project), owner, store.clock(), LEASE_S),
            )  # fmt: skip
            complete = not detail
            status = "ok" if complete else "partial" if counts["pages"] else "error"
        except Unlinked:
            return {"ok": False, "status": "stopped", "detail": "the space was unlinked meanwhile", "counts": counts}
        except (ConfluenceError, EmbedderUnavailable) as e:
            detail, status = str(e), "partial" if counts["updated"] or counts["removed"] else "error"
            wait = max(wait, e.wait_s) if isinstance(e, TryLater) else wait
        except Exception as e:  # noqa: BLE001 - recorded where people look; another error's text could quote a page
            detail, status = f"the sync broke ({type(e).__name__})", "error"
        done = store.clock()
        every = f.spec.confluence.sync_every_h * 3600
        con.execute(
            "UPDATE kb_spaces SET status = ?, detail = ?, counts_json = ?, next_at = ?,"
            " synced_at = CASE WHEN ? THEN ? ELSE synced_at END WHERE project = ? AND space = ?",
            (status, detail, json.dumps(counts), done + (every if complete else wait), complete, done, project, space),
        )
        db.event(con, None, "kb_synced", done, project=project, status=status, detail=detail, **counts)
        return {"ok": complete, "status": status, "detail": detail, "counts": counts}
    finally:
        db.release_lease(con, _lease(project), owner)


def _sync(client: Confluence, store: rag.Store, project: str, space: str, counts: dict, max_pages: int, alive) -> str:
    """The work itself. Returns what was not done, in words; empty when the space was read to its end."""
    con = store.con

    def still() -> bool:
        return bool(con.execute("SELECT 1 FROM kb_spaces WHERE project = ? AND space = ?", (project, space)).fetchone())

    client.check_account()
    home = f"{client.site}/wiki/spaces/{space}/pages/"
    known = store.pages(project, SOURCE)
    for pid, d in list(known.items()):
        if d["url"] != home + pid:  # the factory was pointed at another site: its page numbers mean nothing here
            store.remove(d["id"])
            counts["removed"] += 1
            del known[pid]

    space_id = client.space_id(space)
    listed = client.versions(space_id, max_pages) if space_id else {}
    counts["pages"] = len(listed)

    in_a_row = 0

    def read(pid: str, body: bool = True) -> tuple[bool, dict | None]:
        """(answered, the page). A page that fails is counted and left as it is: one bad page must not keep the rest
        from being updated or removed. Several in a row is Confluence itself, and stops the sync."""
        nonlocal in_a_row
        alive()
        try:
            p = client.page(pid, body)
        except TryLater:
            raise
        except ConfluenceError as e:
            counts["failed"] += 1
            in_a_row += 1
            if in_a_row >= GIVE_UP_AFTER:
                raise ConfluenceError(f"stopped after {in_a_row} pages in a row failed: {e}") from None
            return False, None
        in_a_row = 0
        return True, p

    gone, stop = [], None
    for pid in [p for p in known if p not in listed]:
        try:
            answered, p = read(pid, body=False)
        except ConfluenceError as e:
            stop = e  # what is already known to be gone still goes, below
            break
        if answered and (p is None or not p["current"] or (space_id and p["space"] != space_id)):
            gone.append(known[pid]["id"])
    if gone:
        client.check_account()  # still signed in, so "not found" was about the pages
    for doc in gone:
        store.remove(doc)
        counts["removed"] += 1
    if stop:
        raise stop

    for pid, version in listed.items():
        if pid in known and known[pid]["version"] == version:
            continue
        answered, p = read(pid)
        if not answered:  # what is stored stays, and its old version makes the next sync ask again
            continue
        if p is None or not p["current"] or p["space"] != space_id:  # restricted, deleted or moved since the listing
            if pid in known:
                store.remove(known[pid]["id"])
                counts["removed"] += 1
            continue
        stored = store.put_page(
            project, SOURCE, pid, p["version"], p["title"], home + pid, page_html(p["title"], p["storage"]), still=still
        )
        if stored is None:
            raise Unlinked
        counts["updated"] += 1
    if space_id is None:
        return f"the Confluence account can't see a space called {space}"
    return f"{counts['failed']} pages could not be read; the next sync tries again" if counts["failed"] else ""


# ------------------------------------------------------------------------------------------------ from the line


def start_sync(f, project: str) -> subprocess.Popen:
    """In its own process, like a source scan: the line, and the console, must not wait for it."""
    cmd = [sys.executable, "-m", "swfactory.cli", "--root", str(f.root), "kb", "sync", "--project", project]
    log = f.path(f.spec.paths.runs) / "kb-sync.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("ab") as out:
        return subprocess.Popen(cmd, stdout=out, stderr=out, stdin=subprocess.DEVNULL, env=os.environ.copy())


def tick(orch, start=None) -> str | None:
    """Start the sync that is due, one at a time. Returns its project. Background work: whatever goes wrong here is
    recorded, and the tickets go on."""
    f, con, now = orch.f, orch.con, orch.clock()
    try:
        proc = getattr(orch, "_kb_proc", None)
        if proc is not None and proc.poll() is None:
            return None
        if not f.spec.rag.enabled or not f.spec.confluence.sync_every_h or settings(f, con) is None:
            return None
        rows = con.execute("SELECT project FROM kb_spaces WHERE next_at <= ? ORDER BY next_at, project", (now,))
        due = [r["project"] for r in rows if not _running(con, r["project"], now)]
        if not due:
            return None
        con.execute("UPDATE kb_spaces SET next_at = ? WHERE project = ?", (now + RETRY_S, due[0]))  # even if it dies
        orch._kb_proc = (start or start_sync)(f, due[0])
        return due[0]
    except Exception as e:  # noqa: BLE001 - see above
        with contextlib.suppress(sqlite3.Error):
            db.event(con, None, "kb_sync_error", now, error=f"{type(e).__name__}: {e}"[:300])
        return None
