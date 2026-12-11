import json

import httpx
import pytest

from swfactory.tracker.jira import JiraTracker, _adf_text
from swfactory.tracker.local import LocalTracker


def test_local_tracker_search_comments_status():
    tr = LocalTracker(":memory:", bot="factory-bot")
    a = tr.create("FACT", "One", "d", "alice", "Story", assignee="factory-bot")
    tr.create("FACT", "Not assigned", "d", "alice", "Story")
    tr.create("OTHER", "Other project", "d", "alice", "Story", assignee="factory-bot")
    tr.create("FACT", "Epic type", "d", "alice", "Epic", assignee="factory-bot")
    assert [i.key for i in tr.search_assigned(["FACT"], ["Story", "Bug"])] == [a.key]
    c1 = tr.add_comment(a.key, "question", mention="alice")
    c2 = tr.add_comment(a.key, "answer", author="alice")
    assert c1.body == "@alice question" and c1.author == "factory-bot"
    assert [c.id for c in tr.comments(a.key, after_id=c1.id)] == [c2.id]
    tr.set_status(a.key, "Awaiting creator")
    assert tr.get_issue(a.key).status == "Awaiting creator"
    with pytest.raises(KeyError):
        tr.get_issue("FACT-99")


def jira_issue(key="FACT-1"):
    return {
        "key": key,
        "fields": {
            "summary": "Filter tasks",
            "project": {"key": "FACT"},
            "issuetype": {"name": "Story"},
            "status": {"name": "To Do"},
            "reporter": {"accountId": "acc-alice"},
            "assignee": {"accountId": "acc-bot"},
            "updated": "2026-12-01T10:00:00.000+0000",
            "description": {
                "type": "doc",
                "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Hi"}]}],
            },
        },
    }


def test_jira_adapter_against_a_mocked_site():
    seen = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append((req.method, req.url.path, req.content))
        p = req.url.path
        if p.endswith("/myself"):
            return httpx.Response(200, json={"accountId": "acc-bot"})
        if p.endswith("/search/jql"):
            body = json.loads(req.content)
            if "nextPageToken" not in body:
                return httpx.Response(200, json={"issues": [jira_issue("FACT-1")], "nextPageToken": "p2"})
            return httpx.Response(200, json={"issues": [jira_issue("FACT-2")]})
        if p.endswith("/comment") and req.method == "GET":
            return httpx.Response(
                200,
                json={
                    "total": 2,
                    "comments": [
                        {
                            "id": "10",
                            "author": {"accountId": "acc-bot"},
                            "created": "2026-12-01T10:00:00.000+0000",
                            "body": {
                                "type": "doc",
                                "content": [
                                    {
                                        "type": "paragraph",
                                        "content": [
                                            {"type": "mention", "attrs": {"text": "@Alice"}},
                                            {"type": "text", "text": " 1. Which?"},
                                        ],
                                    }
                                ],
                            },
                        },
                        {
                            "id": "11",
                            "author": {"accountId": "acc-alice"},
                            "created": "2026-12-01T11:00:00.000+0000",
                            "body": {
                                "type": "doc",
                                "content": [{"type": "paragraph", "content": [{"type": "text", "text": "1. status"}]}],
                            },
                        },
                    ],
                },
            )
        if p.endswith("/comment") and req.method == "POST":
            return httpx.Response(201, json={"id": "12", "created": "2026-12-01T12:00:00.000+0000"})
        if p.endswith("/transitions") and req.method == "GET":
            return httpx.Response(200, json={"transitions": [{"id": "31", "to": {"name": "Awaiting creator"}}]})
        if p.endswith("/transitions") and req.method == "POST":
            return httpx.Response(204)
        return httpx.Response(404)

    jira = JiraTracker("https://x.atlassian.net", "bot@x", "tok", bot="acc-bot", transport=httpx.MockTransport(handler))
    issues = jira.search_assigned(["FACT"], ["Story"])
    assert [i.key for i in issues] == ["FACT-1", "FACT-2"]  # paginated
    assert issues[0].description == "Hi" and issues[0].reporter == "acc-alice"
    cs = jira.comments("FACT-1", after_id="10")
    assert [(c.id, c.author, c.body) for c in cs] == [("11", "acc-alice", "1. status")]
    c = jira.add_comment("FACT-1", "1. Which fields?", mention="acc-alice")
    assert c.id == "12"
    posted = json.loads([s for s in seen if s[0] == "POST" and s[1].endswith("/comment")][0][2])
    assert posted["body"]["content"][0]["content"][0] == {"type": "mention", "attrs": {"id": "acc-alice"}}
    jira.set_status("FACT-1", "awaiting creator")
    with pytest.raises(ValueError, match="no transition"):
        jira.set_status("FACT-1", "Done")


def test_jira_retries_on_rate_limit(monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"accountId": "acc-bot"})

    jira = JiraTracker("https://x.atlassian.net", "e", "t", bot="b", transport=httpx.MockTransport(handler))
    assert jira.bot_account_id() == "acc-bot" and calls["n"] == 2


def test_adf_flattening():
    doc = {
        "type": "doc",
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "a"}, {"type": "hardBreak"}, {"type": "text", "text": "b"}],
            }
        ],
    }
    assert _adf_text(doc).strip() == "a\nb"
