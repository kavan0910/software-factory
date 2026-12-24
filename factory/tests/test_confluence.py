"""Confluence sync against a stand-in site: what is read again, what is removed, and what a bad day must not remove."""

from __future__ import annotations

import base64
import json
from urllib.parse import parse_qs

import httpx
import pytest
from swf_knowledge import confluence as wiki
from swf_knowledge import documents
from test_integrations import MemoryKeyring
from test_projects import H, world  # noqa: F401 - a fixture: two projects and their people

from swfactory import cli, confluence, credentials, db, integrations
from swfactory.config import load_factory
from swfactory.guardrails import mask_inputs
from swfactory.service import Operator

SITE, EMAIL, TOKEN = "https://acme.atlassian.net", "bot@acme.com", "ATATT-SECRETCONFLUENCETOKEN-9876"


class Site:
    """Just enough of Confluence Cloud's v2 API. `fail` maps a path (or its start) to the answers it gives first."""

    def __init__(self):
        self.pages: dict[str, dict] = {}
        self.spaces = {"ENG": "100", "HR": "200"}
        self.asked: list[str] = []
        self.fail: dict[str, list] = {}
        self.size, self.anonymous, self.slept = 2, False, []

    def put(self, pid, title, body, version=1, space="100", status="current", hidden=False):
        self.pages[pid] = dict(title=title, body=body, version=version, space=space, status=status, hidden=hidden)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        assert req.url.scheme == "https" and req.url.host == "acme.atlassian.net" and req.method == "GET"
        assert req.headers["authorization"] == "Basic " + base64.b64encode(f"{EMAIL}:{TOKEN}".encode()).decode()
        path, q = req.url.path, {k: v[0] for k, v in parse_qs(req.url.query.decode()).items()}
        self.asked.append(path + (f"?cursor={q['cursor']}" if "cursor" in q else ""))
        for start, answers in self.fail.items():
            if self.asked[-1].startswith(start) and answers:
                a = answers.pop(0)
                if isinstance(a, Exception):
                    raise a
                return a
        if path == "/wiki/rest/api/user/current":
            me = {"type": "anonymous"} if self.anonymous else {"accountId": "a", "type": "known"}
            return httpx.Response(200, json=me)
        if path == "/wiki/api/v2/spaces":
            key = q["keys"]
            found = [] if self.anonymous or key not in self.spaces else [{"id": self.spaces[key], "key": key}]
            return httpx.Response(200, json={"results": found, "_links": {}})
        if path.endswith("/pages") and path.startswith("/wiki/api/v2/spaces/"):
            assert q["status"] == "current"  # the default would bring archived pages too
            space, at = path.split("/")[5], int(q.get("cursor", 0))
            seen = [
                (i, p) for i, p in sorted(self.pages.items())
                if p["space"] == space and p["status"] == "current" and not p["hidden"]
            ]  # fmt: skip
            part = seen[at : at + self.size]
            links = {"next": f"{path}?cursor={at + self.size}&limit=250"} if at + self.size < len(seen) else {}
            rows = [
                {"id": i, "status": "current", "title": p["title"], "version": {"number": p["version"]}}
                for i, p in part
            ]
            return httpx.Response(200, json={"results": rows, "_links": links})
        pid = path.rsplit("/", 1)[-1]
        p = self.pages.get(pid)
        if p is None or p["hidden"] or self.anonymous:
            return httpx.Response(404, json={"errors": []})
        out = {"id": pid, "status": p["status"], "title": p["title"], "spaceId": p["space"]}
        body = {"storage": {"value": p["body"], "representation": "storage"}} if "body-format" in q else {}
        return httpx.Response(200, json={**out, "version": {"number": p["version"]}, "body": body})

    def read(self) -> list[str]:
        """The pages asked for by id since last time."""
        out = [a.rsplit("/", 1)[-1] for a in self.asked if a.startswith("/wiki/api/v2/pages/")]
        self.asked.clear()
        return out


@pytest.fixture
def site():
    s = Site()
    s.put("11", "Refund policy", "<p>Customers may ask for a refund within 30 days.</p>")
    s.put("12", "On call", "<p>The pager rota changes on Mondays.</p>")
    s.put("13", "Exports", "<h1>Limits</h1><p>An export holds 100,000 rows.</p>")
    s.put("99", "Salaries", "<p>PAYROLLSECRET bands.</p>", space="200")
    return s


@pytest.fixture
def ops(factory_root, monkeypatch, site):
    kr = MemoryKeyring()
    kr.set_password("factory/confluence", EMAIL, TOKEN)
    monkeypatch.setattr(credentials, "_keyring", lambda: kr)
    monkeypatch.setattr(integrations, "_TRANSPORT", httpx.MockTransport(site))
    monkeypatch.setattr(wiki.time, "sleep", lambda s: None)
    monkeypatch.setattr(
        wiki.Confluence.__init__, "__defaults__", (None, lambda s: site.slept.append(s))
    )  # never really wait
    f = load_factory(factory_root)
    f.spec.confluence.site, f.spec.confluence.email = SITE, EMAIL
    ops = Operator(f, con=db.connect(f.path(f.spec.paths.state_db)))
    ops.kr = kr
    assert ops.kb_link("ENG")["ok"]
    return ops


def names(ops) -> set[str]:
    return {d["name"] for d in ops.kb_list()["docs"]}


ALL = {"Refund policy", "On call", "Exports"}


# ------------------------------------------------------------------------------- the ordinary day


def test_the_first_sync_reads_the_space_and_the_next_only_what_changed(ops, site):
    r = ops.kb_sync()
    assert r["ok"] and r["counts"] == {"pages": 3, "updated": 3, "removed": 0, "failed": 0}
    assert names(ops) == ALL and site.read() == ["11", "12", "13"]  # over two list pages, and nothing of space HR
    hit = ops.kb_search("refund within 30 days")["hits"][0]
    assert (hit["source"], hit["section"]) == ("Refund policy", "Refund policy")
    assert hit["url"] == f"{SITE}/wiki/spaces/ENG/pages/11"
    ids = {d["name"]: d["id"] for d in ops.kb_list()["docs"]}

    assert ops.kb_sync()["counts"]["updated"] == 0 and site.read() == []  # nothing changed: no page is read
    ops.kb_assign(ids["Refund policy"], shared=True)
    site.put("11", "Refund policy", "<p>Customers may ask for a refund within 45 days.</p>", version=2)
    assert ops.kb_sync()["counts"]["updated"] == 1 and site.read() == ["11"]
    text = json.dumps(ops.kb_search("refund within days")["hits"])
    assert "45 days" in text and "30 days" not in text
    d = next(d for d in ops.kb_list()["docs"] if d["name"] == "Refund policy")
    assert d["id"] == ids["Refund policy"] and d["shared"] and d["version"] == 2  # an admin's mark survives an edit


def test_a_page_that_went_away_or_was_restricted_leaves_the_index(ops, site):
    site.put("14", "Moved", "<p>To another space.</p>")
    site.put("15", "Binned", "<p>To the bin.</p>")
    ops.kb_sync()
    del site.pages["11"]
    site.pages["12"]["hidden"] = True  # the bot may no longer read it
    site.pages["14"]["space"] = "200"
    site.pages["15"]["status"] = "trashed"
    r = ops.kb_sync()
    assert r["ok"] and r["counts"]["removed"] == 4 and names(ops) == {"Exports"}
    assert ops.kb_search("refund within 30 days")["hits"] == []


def test_losing_the_whole_space_empties_the_index_and_says_so(ops, site):
    ops.kb_sync()
    del site.spaces["ENG"]
    for p in site.pages.values():
        p["hidden"] = True
    r = ops.kb_sync()
    assert not r["ok"] and "can't see a space called ENG" in r["detail"] and names(ops) == set()


def test_page_text_is_masked_and_the_link_reaches_the_agent_whole(ops, site):
    site.put("123456789012", "Talk with Dr. Alvarez / notes", "<p>Write to alvarez@corp.com about refunds.</p>")
    ops.kb_sync()
    dump = "\n".join([*ops.con.iterdump(), *ops.knowledge.con.iterdump()]).lower()
    assert "alvarez" not in dump and "[email_1]" in dump and TOKEN.lower() not in dump
    hit = next(h for h in ops.kb_search("write about refunds", k=9)["hits"] if "123456789012" in h["url"])
    assert hit["source"] == "Talk with Dr. [NAME_1] / notes"
    seen, _ = mask_inputs({"knowledge": [hit]}, ops.f.spec.guardrails)
    assert seen["knowledge"][0]["url"] == hit["url"] == f"{SITE}/wiki/spaces/ENG/pages/123456789012"


def test_storage_format_keeps_code_and_tables_apart_and_drops_macro_settings():
    storage = (
        '<h1>Setup</h1><ac:structured-macro ac:name="code"><ac:parameter ac:name="language">bashlang</ac:parameter>'
        "<ac:plain-text-body><![CDATA[if a < b && c > d; then run --fast; fi]]></ac:plain-text-body>"
        "</ac:structured-macro><table><tbody><tr><th>Plan</th><th>Days</th></tr><tr><td>Basic</td><td>30</td></tr>"
        "</tbody></table><ac:task><ac:task-id>77</ac:task-id><ac:task-body>Ship it</ac:task-body></ac:task>"
    )
    text = documents.extract_text("page.html", wiki.page_html("A & B", storage))
    assert text.startswith("# A & B\n") and "\n## Setup\n" in text  # the page's own headings go under its title
    assert "if a < b && c > d; then run --fast; fi" in text and "Basic | 30" in text and "Ship it" in text
    assert "bashlang" not in text and "77" not in text and "CDATA" not in text
    chunks = documents.chunk_text(text)
    assert chunks[0].heading == "A & B > Setup" and "run --fast" in chunks[0].text


def test_a_page_emptied_or_grown_too_big_loses_its_old_text_and_is_not_read_every_time(ops, site):
    ops.kb_sync()
    site.put("11", "Refund policy", "", version=2)
    site.put("12", "On call", "x" * (documents.MAX_BYTES + 1), version=2)
    assert ops.kb_sync()["ok"]
    notes = {d["name"]: d["note"] for d in ops.kb_list()["docs"]}
    assert notes == {"Refund policy": "no text to read", "On call": "too large to read", "Exports": ""}
    assert ops.kb_search("refund within 30 days")["hits"] == []
    site.read()
    assert ops.kb_sync()["ok"] and site.read() == []


# ------------------------------------------------------------------------------- the bad day: nothing is lost

LIST = "/wiki/api/v2/spaces/100/pages"


def _bad(status=500, **kw):
    return httpx.Response(status, **kw)


@pytest.mark.parametrize(
    ("where", "answer", "said"),
    [
        (LIST, _bad(500), "having trouble"),
        (LIST + "?cursor", _bad(502), "having trouble"),  # the second half of the list
        (LIST + "?cursor", httpx.ReadTimeout("slow"), "could not reach"),
        (LIST + "?cursor", _bad(404), "may not list"),
        (LIST + "?cursor", _bad(200, text="<html>maintenance</html>"), "can't read"),
        (LIST + "?cursor", _bad(200, json={"message": "?"}), "can't read"),
        (LIST + "?cursor", _bad(200, json={"results": [{"id": "13"}]}), "can't read"),
        (LIST, _bad(200, json={"results": [], "_links": {"next": "/x?limit=2"}}), "did not come to an end"),
        (LIST, _bad(302, headers={"Location": "https://evil.example.com/"}), "HTTP 302"),
        ("/wiki/api/v2/spaces", _bad(401), "refused the sign-in"),
        ("/wiki/rest/api/user/current", _bad(403), "did not accept"),
    ],
)
def test_a_listing_that_failed_or_stopped_half_way_removes_nothing(ops, site, where, answer, said):
    ops.kb_sync()
    site.size = 1  # so the list still takes two requests
    del site.pages["11"]  # really gone, and still it waits for a sync that can be trusted
    site.fail[where] = [answer] * wiki.TRIES
    r = ops.kb_sync()
    assert not r["ok"] and said in r["detail"] and r["counts"]["removed"] == 0
    assert names(ops) == ALL and ops.kb_space()["status"] == "error"
    site.fail.clear()
    assert ops.kb_sync()["ok"] and names(ops) == ALL - {"Refund policy"}


def test_a_token_that_stopped_working_is_not_an_empty_space(ops, site):
    ops.kb_sync()
    site.anonymous = True
    r = ops.kb_sync()
    assert "did not accept the account" in r["detail"] and names(ops) == ALL
    # and when it stops in the middle: everything now looks "not found"
    site.fail["/wiki/rest/api/user/current"] = [_bad(200, json={"accountId": "a"})]
    r = ops.kb_sync()
    assert not r["ok"] and names(ops) == ALL


def test_a_page_missing_from_a_whole_list_but_still_there_is_kept(ops, site):
    ops.kb_sync()
    rows = [{"id": i, "status": "current", "version": {"number": 1}} for i in ("12", "13")]
    site.fail[LIST] = [_bad(200, json={"results": rows})]  # no link to a next page, and page 11 left out
    r = ops.kb_sync()
    assert r["counts"]["removed"] == 0 and names(ops) == ALL


def test_one_page_that_fails_keeps_its_old_text_and_is_tried_again(ops, site):
    ops.kb_sync()
    site.put("11", "Refund policy", "<p>A refund within 45 days.</p>", version=2)
    site.put("12", "On call", "<p>The pager rota changes on Fridays.</p>", version=2)
    site.fail["/wiki/api/v2/pages/11"] = [_bad(503)] * wiki.TRIES
    r = ops.kb_sync()
    assert r["status"] == "partial" and r["counts"]["failed"] == 1 and r["counts"]["updated"] == 1
    assert "30 days" in json.dumps(ops.kb_search("refund within days")["hits"])
    assert ops.kb_sync()["ok"] and "45 days" in json.dumps(ops.kb_search("refund within days")["hits"])


def test_one_failing_page_does_not_keep_the_others_from_going_or_changing(ops, site):
    ops.kb_sync()
    del site.pages["11"], site.pages["12"]  # both left the list; Confluence can't say anything about 11 today
    site.put("13", "Exports", "<p>An export holds 200,000 rows.</p>", version=2)
    site.fail["/wiki/api/v2/pages/11"] = [_bad(503)] * wiki.TRIES
    r = ops.kb_sync()
    assert r["status"] == "partial" and r["counts"] == {"pages": 1, "updated": 1, "removed": 1, "failed": 1}
    assert names(ops) == {"Refund policy", "Exports"}  # 12 went, 13 changed, 11 waits for a clear answer
    assert "200,000" in json.dumps(ops.kb_search("how many rows an export holds")["hits"])
    assert ops.kb_sync()["ok"] and names(ops) == {"Exports"}


@pytest.mark.parametrize(
    "trouble", [[_bad(429, headers={"Retry-After": "1847"})], [_bad(503)] * wiki.TRIES * wiki.GIVE_UP_AFTER]
)
def test_a_sync_that_must_stop_still_removes_what_it_knows_is_gone(ops, site, trouble):
    for n in range(20, 26):
        site.put(str(n), f"Page {n}", f"<p>Words of page {n}.</p>")
    ops.kb_sync()
    for pid in ("11", *map(str, range(20, 26))):
        del site.pages[pid]
    site.fail["/wiki/api/v2/pages/2"] = list(trouble)
    r = ops.kb_sync()
    assert r["status"] == "partial" and r["counts"]["removed"] == 1
    assert "Refund policy" not in names(ops) and len(names(ops)) == 8


def test_a_short_wait_is_waited_and_a_long_one_is_put_off(ops, site):
    site.fail[LIST] = [_bad(429, headers={"Retry-After": "7"})]
    assert ops.kb_sync()["ok"] and 7 <= site.slept[0] <= 8
    site.slept.clear()
    site.put("11", "Refund policy", "<p>New.</p>", version=2)
    site.put("12", "On call", "<p>New.</p>", version=2)
    site.fail["/wiki/api/v2/pages/12"] = [_bad(429, headers={"Retry-After": "1847"})]
    now = ops.clock()
    r = ops.kb_sync()
    assert r["status"] == "partial" and "wait 3" in r["detail"] and site.slept == []
    assert ops.knowledge.con.execute("SELECT next_at FROM kb_spaces").fetchone()[0] >= now + 1847
    site.read()
    assert ops.kb_sync()["ok"] and site.read() == ["12"]  # page 11 was already done


def test_a_page_list_that_never_ends_is_an_error_and_so_is_a_space_too_big(ops, site):
    loop = {"results": [{"id": "11", "version": {"number": 1}}], "_links": {"next": f"{LIST}?cursor=2"}}
    site.fail[LIST] = [_bad(200, json=loop)] * 9
    assert "did not come to an end" in ops.kb_sync()["detail"]
    site.fail.clear()
    ops.f.spec.confluence.max_pages = 2
    assert "more than 2 pages" in ops.kb_sync()["detail"] and names(ops) == set()


def test_the_next_page_link_cannot_send_the_token_elsewhere(ops, site):
    rows = [{"id": "11", "version": {"number": 1}}]
    site.fail[LIST] = [_bad(200, json={"results": rows, "_links": {"next": "https://evil.example.com/a?cursor=2"}})]
    assert ops.kb_sync()["ok"]  # Site refuses any other host: only the cursor was taken


# ------------------------------------------------------------------------------- where it may connect


@pytest.mark.parametrize(
    "bad",
    [
        *("http://acme.atlassian.net", "https://acme.atlassian.net.evil.com", "https://evil.com", "https://127.0.0.1"),
        *("https://acme.atlassian.net@evil.com", "https://acme.atlassian.net:8443", "https://a.b.atlassian.net", ""),
        *("https://atlassian.net", "https://acme.atlassian.net/x", "https://evil.com/acme.atlassian.net", "file:///x"),
    ],
)
def test_only_an_atlassian_site_over_https(ops, site, bad):
    with pytest.raises(wiki.ConfluenceError):
        wiki.Confluence(bad, EMAIL, TOKEN)
    if bad:
        ops.f.spec.confluence.site = bad  # written into factory.yaml by hand
        assert "must look like" in ops.kb_sync()["detail"] and site.asked == []


def test_the_integration_saves_tests_and_keeps_the_token_secret(ops, site):
    f, con = ops.f, ops.con
    f.spec.confluence.site = f.spec.confluence.email = ""
    assert not ops.kb_space()["connected"] and "not connected" in ops.kb_sync()["detail"]
    values = {"site": "https://evil.example.com", "email": EMAIL}
    with pytest.raises(integrations.IntegrationError, match="atlassian.net"):
        integrations.save(con, f, "confluence", values, {"token": TOKEN}, True)
    item = integrations.save(con, f, "confluence", {**values, "site": SITE + "/"}, {"token": TOKEN}, True)
    assert item["enabled"] and TOKEN not in json.dumps(item)
    assert integrations.test(con, f, "confluence")["ok"] and ops.kb_space()["connected"] and ops.kb_sync()["ok"]
    site.anonymous = True
    assert not integrations.test(con, f, "confluence")["ok"]
    assert TOKEN not in "\n".join(con.iterdump())
    integrations.save(con, f, "confluence", {}, {}, False)
    assert not ops.kb_space()["connected"]
    f.spec.confluence.site, f.spec.confluence.email = SITE, EMAIL  # factory.yaml's own take over, as SETUP.md says
    assert ops.kb_space()["connected"]


# ------------------------------------------------------------------------------- links, leases and the line


def test_another_space_or_none_drops_the_old_pages_at_once(ops, site):
    ops.kb_sync()
    ops.kb_add("mine.md", b"# Mine\n\nuploaded by hand")
    assert ops.kb_link("HR")["ok"] and names(ops) == {"mine.md"}
    ops.kb_sync()
    assert names(ops) == {"mine.md", "Salaries"}
    assert ops.kb_link(None)["space"] is None and names(ops) == {"mine.md"}
    assert not ops.kb_link("a b/../c")["ok"] and not ops.kb_sync()["ok"]


def test_a_space_unlinked_during_a_sync_stays_gone(ops, site):
    real = site.__call__

    def unlink_midway(req):
        if req.url.path.endswith("/pages/12"):
            wiki.link(ops.knowledge.con, "default", None)
        return real(req)

    client = wiki.Confluence(SITE, EMAIL, TOKEN, httpx.MockTransport(unlink_midway))
    r = wiki.sync(ops.knowledge.con, ops.kb(), "default", lambda: client, ops.f.spec.confluence)
    assert r["status"] == "stopped" and names(ops) == set() and ops.kb_space()["space"] is None


def test_pages_of_another_site_are_not_taken_for_this_ones(ops, site):
    ops.kb_sync()
    ops.knowledge.con.execute("UPDATE kb_docs SET url = replace(url, 'acme', 'old')")
    r = ops.kb_sync()
    assert r["counts"]["removed"] == 3 and r["counts"]["updated"] == 3 and names(ops) == ALL


def test_two_syncs_of_one_project_never_overlap(ops, site):
    db.acquire_lease(ops.knowledge.con, "kb-sync:default", "someone", ops.clock(), 900)
    r = ops.kb_sync()
    assert r["status"] == "running" and site.asked == [] and ops.kb_space()["status"] == "running"
    assert not ops.kb_sync_start()["ok"]


def test_a_page_from_confluence_is_not_removed_or_moved_by_hand(ops, site):
    ops.kb_sync()
    d = ops.kb_list()["docs"][0]["id"]
    assert "Confluence" in ops.kb_remove(d)["error"] and len(names(ops)) == 3


class Proc:
    done = None

    def poll(self):
        return self.done


def test_the_line_starts_a_sync_when_one_is_due_and_does_not_wait(line, monkeypatch):
    f, con = line.f, line.kcon
    started = []
    proc = Proc()

    def start(f, project):
        started.append(project)
        return proc

    monkeypatch.setattr(confluence, "start_sync", start)
    line.tick()
    assert started == []  # nothing is linked or connected
    wiki.link(con, "default", "ENG")
    line.tick()
    assert started == []
    f.spec.confluence.site, f.spec.confluence.email = SITE, EMAIL
    line.tick()
    assert started == ["default"]
    line.clock.advance(1)
    line.tick()
    assert started == ["default"]  # that one is still going
    proc.done = 0
    line.tick()
    assert started == ["default", "default"]  # it never said how it ended: tried again after a while
    con.execute("UPDATE kb_spaces SET next_at = ?", (line.clock() + 6 * 3600,))
    line.clock.advance(5)
    line.tick()
    assert len(started) == 2
    f.spec.confluence.sync_every_h = 0  # only by hand
    line.clock.advance(50)
    line.tick()
    assert len(started) == 2


def test_a_sync_that_cannot_start_never_stops_the_line(line, monkeypatch):
    def broken(f, project):
        raise OSError("no more processes")

    monkeypatch.setattr(confluence, "start_sync", broken)
    line.f.spec.confluence.site, line.f.spec.confluence.email = SITE, EMAIL
    wiki.link(line.kcon, "default", "ENG")
    key = line.ticket()
    line.tick()
    assert line.state(key) and "no more processes" in line.events("kb_sync_error")[0]["detail"]


def test_the_command_line_links_and_syncs(ops, site, factory_root, capsys):
    y = factory_root / "factory.yaml"
    y.write_text(y.read_text() + f"\nconfluence: {{site: '{SITE}', email: '{EMAIL}'}}\n")
    kb = lambda *a: cli.main(["--root", str(factory_root), "kb", *a])  # noqa: E731
    assert kb("space", "--off") == 0 and kb("sync") == 0 and "no project has" in capsys.readouterr().out
    assert kb("space", "ENG") == 0 and kb("sync") == 0
    assert "default: ok (3 pages, 3 updated" in capsys.readouterr().out
    assert kb("search", "refund within 30 days") == 0 and "/pages/11" in capsys.readouterr().out
    site.fail[LIST] = [_bad(500)] * 4
    assert kb("sync", "--project", "default") == 1


# ------------------------------------------------------------------------------- the console


def test_only_an_admin_links_a_space_and_a_manager_syncs_it(world, monkeypatch):  # noqa: F811
    started = []
    monkeypatch.setattr(confluence, "start_sync", lambda f, project: started.append(project))
    monkeypatch.setattr(confluence, "settings", lambda f, con: wiki.Settings(SITE, EMAIL))
    admin, alice, bob, carol = (world[w] for w in ("admin", "alice", "bob", "carol"))
    where = "/api/projects/alpha/confluence"
    for c in (alice, carol):  # carol manages alpha, but the factory's account may read more than she can
        assert c.put(where, json={"space": "HR"}, headers=H).status_code == 403
    assert carol.post(where + "/sync", headers=H).status_code == 409  # nothing to sync
    assert admin.put(where, json={"space": "no spaces"}, headers=H).status_code == 400
    r = admin.put(where, json={"space": "ENG"}, headers=H)
    assert r.status_code == 200 and r.json()["space"] == "ENG" and started == ["alpha"]
    assert carol.post(where + "/sync", headers=H).status_code == 200 and started == ["alpha", "alpha"]
    assert alice.post(where + "/sync", headers=H).status_code == 403
    assert bob.post(where + "/sync", headers=H).status_code == 404
    assert alice.get("/api/knowledge").json()["confluence"]["space"] == "ENG"
    assert bob.get("/api/knowledge").json()["confluence"]["space"] is None
    assert admin.put(where, json={"space": ""}, headers=H).json()["space"] is None
    assert admin.put("/api/projects/nope/confluence", json={"space": "ENG"}, headers=H).status_code in (404, 409)
