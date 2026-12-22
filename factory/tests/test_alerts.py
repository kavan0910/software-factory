"""Alerts: one per arrival at a gate that really waits for a person, to macOS and Slack, with a link to the ticket.
Slack is an httpx.MockTransport here: nothing leaves the machine."""

from __future__ import annotations

import json
import logging

import httpx
import pytest
from conftest import Line
from fastapi import FastAPI
from fastapi.testclient import TestClient
from test_integrations import MemoryKeyring
from test_orchestrator import ANSWERS, run_to_awaiting_creator
from test_phase9 import PARENT, child, mission_line, ticks
from test_phase11 import chores, with_recipe

from swfactory import alerts, credentials, db, integrations, trust
from swfactory.config import load_factory
from swfactory.console.app import create_app
from swfactory.console.integrations_routes import register
from swfactory.harness.base import RawResult, Usage

# built from pieces: not a real webhook, and no scanner mistakes it for one
HOOK = "https://hooks.slack.com/" + "services/T0SECRET1/" + "B0SECRET2/" + "wEbHoOkSeCrEtToKeN123456"
SECRET = "wEbHoOkSeCrEtToKeN"


class Slack:
    """A stand-in for Slack: keeps every message, answers with `status`, or raises `error`."""

    def __init__(self):
        self.texts: list[str] = []
        self.urls: list[str] = []
        self.status, self.error = 200, None

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.urls.append(str(req.url))
        if self.error:
            raise self.error
        self.texts.append(json.loads(req.content)["text"])
        return httpx.Response(self.status, text="ok")


@pytest.fixture
def slack(monkeypatch):
    s, kr = Slack(), MemoryKeyring()
    monkeypatch.setattr(credentials, "_keyring", lambda: kr)
    monkeypatch.setattr(integrations, "_TRANSPORT", httpx.MockTransport(s))
    s.kr = kr
    return s


@pytest.fixture
def mac(monkeypatch):
    seen: list[tuple[str, str]] = []
    monkeypatch.setattr(alerts, "notify_macos", lambda title, message: seen.append((title, message)))
    return seen


def connect(line: Line, **values) -> Line:
    """Switch Slack on for this line, and send its alerts through the real fan-out."""
    integrations.save(line.con, line.f, "slack", values, {"webhook": HOOK}, True)
    line.orch.notify = alerts.Alerts(line.f, con=line.con, clock=line.clock)
    return line


def dump(con) -> str:
    return "\n".join(con.iterdump())


def failures(line) -> list[dict]:
    return [json.loads(e["detail"]) for e in line.events("alert_failed")]


# ---------------------------------------------------------------- gates


def test_each_gate_alerts_once_per_arrival(line, slack, mac):
    connect(line)
    key = run_to_awaiting_creator(line)
    ticks(line, 3)
    assert len(slack.texts) == 1  # not once per tick
    first = slack.texts[0]
    assert first.startswith(f"*{key} needs your answers*: Filter tasks by status and priority\n")
    assert f"<http://127.0.0.1:8787/console/#/runs/{key}|" in first
    line.say(key, ANSWERS)
    ticks(line, 3)
    assert len(slack.texts) == 2 and f"{key} needs you to approve the spec" in slack.texts[1]
    line.say(key, "Also filter by owner")  # the spec is revised: a new spec to approve is a new arrival
    ticks(line, 3)
    assert len(slack.texts) == 3 and "approve the spec" in slack.texts[2]
    line.say(key, "/approve")
    ticks(line, 3)
    assert len(slack.texts) == 4 and f"{key} needs you to approve the plan" in slack.texts[3]
    line.say(key, "/approve-plan")
    ticks(line, 3)
    assert line.state(key) == "implement" and len(slack.texts) == 4
    assert [t for t, _ in mac] == [
        f"Factory: {key} {ask}"
        for ask in (
            "needs your answers",
            "needs you to approve the spec",
            "needs you to approve the spec",
            "needs you to approve the plan",
        )
    ]
    assert not failures(line)


def test_no_second_alert_after_a_restart_or_a_retry(line, slack):
    connect(line)
    key = run_to_awaiting_creator(line)
    assert len(slack.texts) == 1
    line.orch.__class__(  # a new process on the same database
        line.f, line.con, line.tracker, line.harness, clock=line.clock, notify=line.orch.notify,
        workspace=line.workspace, runner=line.runner, githost=line.githost,
    ).tick()  # fmt: skip
    line.orch.resume(key)
    line.tick()
    assert line.state(key) == "awaiting-creator" and len(slack.texts) == 1


def test_a_mission_alerts_once_and_its_children_pass_their_gates_silently(factory_root, slack):
    line = connect(mission_line(factory_root))
    parent = line.ticket(*PARENT)
    ticks(line, 2)
    assert len(slack.texts) == 1 and f"{parent} needs you to approve the mission" in slack.texts[0]
    line.say(parent, "/approve-mission")
    ticks(line, 5)
    c1 = child(line, parent, "C1")
    assert line.state(c1) == "awaiting-review"
    assert ("spec", "awaiting-approval") in line.transitions(c1)  # it went through the gates
    assert [t.split("*")[1] for t in slack.texts[1:]] == [f"{c1} PR ready"]


def test_the_chore_lane_is_silent_until_its_pr(factory_root, slack):
    with_recipe(factory_root)
    line = connect(Line(factory_root, hold=()))
    ticks(line, 4)
    key = chores(line)[0]["ticket"]
    assert line.state(key) == "awaiting-review"
    assert [t.split("*")[1] for t in slack.texts] == [f"{key} PR ready"]


@pytest.mark.parametrize(("level", "asks"), [("L2", None), ("L1", "starts building in 2h unless you object")])
def test_a_trusted_plan(line, slack, level, asks):
    connect(line)
    trust.set_level(line.con, "alice", "pilot-tasktracker", level, "test", line.clock(), line.f.spec.trust)
    key = run_to_awaiting_creator(line)
    for text in (ANSWERS, "/approve"):
        line.say(key, text)
        line.tick()
    plan = slack.texts[2:]  # after the questions and the spec
    if asks is None:
        assert line.state(key) == "implement" and plan == []
    else:
        assert line.state(key) == "awaiting-plan-approval" and len(plan) == 1 and asks in plan[0]


def test_a_gate_the_operator_holds_alerts_when_the_hold_ends(line, slack):
    connect(line)
    db.set_control(line.con, "hold", "awaiting-creator")
    run_to_awaiting_creator(line)
    line.tick()
    assert not slack.texts
    db.set_control(line.con, "hold", "")
    ticks(line, 2)
    assert len(slack.texts) == 1


# ---------------------------------------------------------------- problems, and choosing what to send


def test_over_budget_says_what_was_spent(line, slack):
    connect(line)
    real_run = line.harness.run

    def expensive(call, agent, model, prompt):
        r = real_run(call, agent, model, prompt)
        return RawResult(r.output, Usage(model.id, cost_usd=31.0), r.transcript)

    line.harness.run = expensive
    key = line.ticket()
    ticks(line, 2)
    assert line.state(key) == "over-budget" and len(slack.texts) == 1
    assert f"*{key} over-budget*" in slack.texts[0] and "spent $31.00, hard budget $30.00" in slack.texts[0]


def test_only_the_chosen_alerts_go_to_slack(line, slack, mac):
    connect(line, gates="false")
    key = run_to_awaiting_creator(line)
    assert not slack.texts and len(mac) == 1  # macOS shows every alert, as before
    line.clock.advance(73)
    line.tick()
    assert line.state(key) == "blocked" and len(slack.texts) == 1
    assert f"{key} blocked" in slack.texts[0] and "no reply in 72h" in slack.texts[0]


def test_nothing_is_sent_while_slack_is_off(line, slack, mac):
    connect(line)
    integrations.save(line.con, line.f, "slack", {}, {}, False)
    run_to_awaiting_creator(line)
    assert len(mac) == 1 and not slack.urls and not failures(line)


# ---------------------------------------------------------------- delivery never hurts the line


@pytest.mark.parametrize("problem", ["network", "status", "no secret", "edited keychain"])
def test_a_failed_delivery_is_one_event_and_the_line_carries_on(line, slack, problem):
    connect(line)
    if problem == "network":
        slack.error = httpx.ConnectTimeout(f"timed out talking to {HOOK}")
    elif problem == "status":
        slack.status = 404
    elif problem == "no secret":
        slack.kr.store.clear()
    else:
        slack.kr.store[("factory/slack", "token")] = "https://evil.example.com/services/T1/B1/xyz"
    key = run_to_awaiting_creator(line)
    ticks(line, 2)
    [f] = failures(line)
    assert f == {
        "channel": "slack",
        "about": "gates",
        "error": {
            "network": "ConnectTimeout",
            "status": "HTTP 404",
            "no secret": "no webhook in the keychain",
            "edited keychain": "the stored webhook is not a Slack address",
        }[problem],
    }
    assert not any("evil" in u for u in slack.urls)
    assert SECRET not in dump(line.con)
    line.say(key, ANSWERS)
    line.tick()
    assert line.state(key) == "awaiting-approval" and not line.events("handler_error")


def test_a_broken_macos_channel_does_not_stop_slack(line, slack, monkeypatch):
    def broken(title, message):
        raise OSError("no display")

    monkeypatch.setattr(alerts, "notify_macos", broken)
    connect(line)
    run_to_awaiting_creator(line)
    assert len(slack.texts) == 1 and [(f["channel"], f["error"]) for f in failures(line)] == [("macos", "OSError")]


def test_a_real_runner_sends_from_a_background_thread_with_its_own_connection(factory_root, slack, mac):
    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    integrations.save(con, f, "slack", {}, {"webhook": HOOK}, True)
    notify = alerts.Alerts(f)
    notify("Factory: PAY-12 needs your answers", "Export tasks as CSV", kind=alerts.GATE, ticket="PAY-12")
    slack_ok = alerts._POOL.submit(lambda: list(slack.texts)).result()  # one thread, in order: the alert is done
    assert len(slack_ok) == 1 and len(mac) == 1
    slack.error = httpx.ConnectError(HOOK)
    notify("Factory: PAY-12 blocked", "Export tasks as CSV", ticket="PAY-12")
    alerts._POOL.submit(lambda: None).result()
    [e] = con.execute("SELECT * FROM events WHERE kind = 'alert_failed'").fetchall()
    assert e["ticket"] == "PAY-12" and "ConnectError" in e["detail"] and SECRET not in dump(con)


# ---------------------------------------------------------------- what a message says


def test_the_text_is_escaped_masked_and_short(line):
    text = lambda title, message="x": alerts.slack_text(line.f, title, message)  # noqa: E731
    assert text("Factory: A-1 blocked", "<!channel> a < b & c > d") == (
        "*A-1 blocked*: &lt;!channel&gt; a &lt; b &amp; c &gt; d"
    )
    masked = text("T", f"Mail jo@acme.com, password: hunter22, ghp_{'a' * 36}, {HOOK}")
    assert "[EMAIL_1]" in masked and "[redacted]" in masked
    assert all(s not in masked for s in ("jo@acme.com", "hunter22", "ghp_", SECRET))
    line.f.spec.guardrails.enabled = False  # that switch is about model calls; Slack text is masked regardless
    assert "jo@acme.com" not in text("T", "Mail jo@acme.com")
    cut = text("T", "x" * 295 + " ghp_" + "a" * 36)
    assert "ghp_" not in cut and cut.endswith("…") and "\n" not in text("T", "two\nlines")


def test_a_ticket_title_is_masked_end_to_end(line, slack):
    connect(line)
    line.tracker.create("FACT", "Reset <b>jo@acme.com</b>", "d", "alice", "Story", assignee=line.f.spec.tracker.bot)
    line.tick()
    assert "Reset &lt;b&gt;[EMAIL_1]&lt;/b&gt;" in slack.texts[0]


def test_the_link_uses_the_setting_then_the_running_console_then_the_default(factory_root, slack):
    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    assert alerts.ticket_url(con, "PAY-12") == "http://127.0.0.1:8787/console/#/runs/PAY-12"
    create_app(factory_root, port=8790)
    assert alerts.ticket_url(con, "PAY-12") == "http://127.0.0.1:8790/console/#/runs/PAY-12"
    create_app(factory_root, public_url=["https://mac.tail1.ts.net:8446/", "https://other.example.com"])
    assert alerts.ticket_url(con, "PAY-12") == "https://mac.tail1.ts.net:8446/console/#/runs/PAY-12"
    integrations.save(con, f, "slack", {"address": "https://factory.example.com/"}, {}, False)
    assert alerts.ticket_url(con, "A/B|<c>") == "https://factory.example.com/console/#/runs/A%2FB%7C%3Cc%3E"


# ---------------------------------------------------------------- Settings > Integrations


@pytest.fixture
def api(factory_root, slack):
    f = load_factory(factory_root)
    con = db.connect(f.path(f.spec.paths.state_db))
    app = FastAPI()
    register(app, con=con, f=f)
    return TestClient(app), con


def test_the_webhook_stays_in_the_keychain(api, slack, caplog):
    c, con = api
    caplog.set_level(logging.DEBUG)
    replies = [c.put("/api/integrations/slack", json={"secrets": {"webhook": HOOK}, "enabled": True})]
    assert replies[0].status_code == 200, replies[0].text
    item = replies[0].json()
    fields = {f["key"]: f for f in item["fields"]}
    assert item["enabled"] and item["test_label"] == "Send a test message"
    assert fields["webhook"]["value"] is None and fields["webhook"]["secret_hint"] == HOOK[-4:]
    assert [fields[k]["value"] for k in ("gates", "problems", "pr")] == ["true"] * 3
    assert slack.kr.store == {("factory/slack", "token"): HOOK}
    replies.append(c.post("/api/integrations/slack/test"))
    assert replies[-1].json()["ok"] and slack.urls == [HOOK] and "Test message" in slack.texts[0]
    slack.error = httpx.ConnectError(f"no route to {HOOK}")
    replies.append(c.post("/api/integrations/slack/test"))
    assert replies[-1].json() == {"ok": False, "detail": "could not reach it (ConnectError)"}
    replies.append(c.get("/api/integrations"))
    replies.append(c.delete("/api/integrations/slack/secrets/webhook"))
    assert not slack.kr.store and not replies[-1].json()["enabled"]
    assert all(SECRET not in r.text for r in replies) and SECRET not in dump(con) and SECRET not in caplog.text


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.slack.com/services/T1/B1/wEbHoOkSeCrEtToKeN",
        "https://hooks.slack.com.evil.com/services/T1/B1/wEbHoOkSeCrEtToKeN",
        "https://evil.com/https://hooks.slack.com/services/T1/B1/wEbHoOkSeCrEtToKeN",
        "https://me@hooks.slack.com/services/T1/B1/wEbHoOkSeCrEtToKeN",
        "https://hooks.slack.com:8443/services/T1/B1/wEbHoOkSeCrEtToKeN",
        "https://hooks.slack.com/services/../api/wEbHoOkSeCrEtToKeN",
        "https://hooks.slack.com/services/T1/B1/wEbHoOkSeCrEtToKeN?x=1",
        "https://hooks.slack.com/workflows/T1/B1/wEbHoOkSeCrEtToKeN",
        "wEbHoOkSeCrEtToKeN",
    ],
)
def test_only_a_slack_webhook_address_is_accepted(api, slack, url):
    c, con = api
    r = c.put("/api/integrations/slack", json={"secrets": {"webhook": url}, "enabled": True})
    assert r.status_code == 400 and "hooks.slack.com/services/" in r.json()["detail"]
    assert SECRET not in r.text and SECRET not in dump(con) and not slack.kr.store


def test_a_webhook_pasted_into_the_wrong_box_is_refused_without_repeating_it(api):
    c, con = api
    r = c.put("/api/integrations/slack", json={"values": {"address": HOOK}, "secrets": {"webhook": HOOK}})
    assert r.status_code == 400 and SECRET not in r.text and SECRET not in dump(con)
