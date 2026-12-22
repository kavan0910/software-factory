"""Alerts: tell a person that a ticket needs them, on every channel that is switched on.

The orchestrator calls one `notify(title, message, kind, ticket)`; `Alerts` fans it out to
  - macOS notifications, always, as before (skipped where there is no `osascript`);
  - Slack, when an admin set it up under Settings > Integrations: a one-way post to an incoming webhook, with a link
    that opens the ticket in the console. The page asks for sign-in, so the link itself grants nothing, and nothing
    in Slack can answer or approve.

Rules it keeps:
  - Sending never stops or slows the line: one background thread with its own database connection and short timeouts.
    A failure is one `alert_failed` event that names the channel and the kind of error, and is not retried.
  - The webhook address is a secret. It is read from the keychain at the moment of sending and never logged, stored
    or put in an error.
  - Ticket text leaves this machine, so credentials and personal data in it are masked first (retention.py,
    guardrails.py), even when masking is switched off for model calls.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import shutil
import sqlite3
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

from . import db, integrations
from .config import Factory
from .guardrails import Masker
from .retention import redact

# What an alert is about. Each one is also the key of its on/off box on the Slack card (integrations.py).
GATE, PROBLEM, PR = "gates", "problems", "pr"

# What a ticket at each of these states asks a person for. The PR review has its own alert (build.py, h_pr).
ASKS = {
    "awaiting-creator": "needs your answers",
    "awaiting-approval": "needs you to approve the spec",
    "awaiting-plan-approval": "needs you to approve the plan",
    "awaiting-mission-approval": "needs you to approve the mission",
}

DEFAULT_CONSOLE = "http://127.0.0.1:8787"
_TIMEOUT = 5
_MAX_TEXT = 300
# One thread: alerts arrive in order. Python waits for it on exit, so `factory tick` still delivers its last alert.
_POOL = ThreadPoolExecutor(max_workers=1, thread_name_prefix="alerts")


class NotDelivered(RuntimeError):
    """The channel refused the alert; the message is safe to store (it never contains the webhook)."""


class _HideWebhook(logging.Filter):
    """httpx logs every request's full address at INFO, and here the address is the secret."""

    def filter(self, record: logging.LogRecord) -> bool:
        return "hooks.slack.com" not in record.getMessage()


logging.getLogger("httpx").addFilter(_HideWebhook())


def notify_macos(title: str, message: str) -> None:  # pragma: no cover - side effect
    if not shutil.which("osascript"):
        return
    text = [json.dumps(s[:200], ensure_ascii=False) for s in (message, title)]
    script = f"display notification {text[0]} with title {text[1]}"
    subprocess.run(["osascript", "-e", script], capture_output=True, timeout=5, check=False)


# ---------- the link ----------


def remember_console(con: sqlite3.Connection, url: str) -> None:
    """The console notes where it answers when it starts, so a runner in another process can link to it."""
    db.set_control(con, "console_url", url)


def console_url(con: sqlite3.Connection) -> str:
    """The address set on the Slack card, else where the console last started, else its default."""
    return integrations.saved_values(con, "slack").get("address") or db.get_control(con, "console_url", DEFAULT_CONSOLE)


def ticket_url(con: sqlite3.Connection, key: str) -> str:
    return f"{console_url(con)}/console/#/runs/{quote(key, safe='')}"


# ---------- Slack ----------


def _escape(text: str) -> str:
    """Slack's own three: without them a ticket title could write a link, or mention a whole channel."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def slack_text(factory: Factory, title: str, message: str, key: str | None = None, url: str = "") -> str:
    g = factory.spec.guardrails
    masker = Masker(g.kinds, g.allow)

    def clean(s: str) -> str:
        s = " ".join(masker.mask(redact(s)).split())  # masked before it is cut, so no half of a secret is left over
        return _escape(s if len(s) <= _MAX_TEXT else s[: _MAX_TEXT - 1] + "…")

    text = f"*{clean(title.removeprefix('Factory: '))}*: {clean(message)}"
    return f"{text}\n<{_escape(url)}|Open {_escape(key)} in the console>" if key else text


def post_slack(webhook: str, text: str) -> int:
    """Post one message; returns the HTTP status. May raise: the caller names the error's class only."""
    import httpx

    if not re.fullmatch(integrations.SLACK_WEBHOOK, webhook):  # the keychain can be edited outside the console
        raise NotDelivered("the stored webhook is not a Slack address")
    body = {"text": text, "unfurl_links": False, "unfurl_media": False}
    with (
        httpx.Client(timeout=_TIMEOUT, transport=integrations._TRANSPORT, follow_redirects=False) as c,
        c.stream("POST", webhook, json=body) as r,  # the answer's body is never read
    ):
        return r.status_code


# ---------- the fan-out ----------


class Alerts:
    """The `notify` callable of an Orchestrator. Calling it returns at once and never raises."""

    def __init__(self, factory: Factory, con: sqlite3.Connection | None = None, clock=time.time):
        """`con` is for an in-memory database (tests): alerts are then sent before the call returns."""
        self.f, self.con, self.clock = factory, con, clock

    def __call__(self, title: str, message: str, kind: str = PROBLEM, ticket: str | None = None) -> None:
        with contextlib.suppress(Exception):
            if self.con is not None:
                self._deliver(self.con, title, message, kind, ticket)
            else:
                _POOL.submit(self._send, title, message, kind, ticket)

    def _send(self, *alert) -> None:
        with (
            contextlib.suppress(Exception),
            contextlib.closing(db.connect(self.f.path(self.f.spec.paths.state_db))) as con,
        ):
            self._deliver(con, *alert)

    def _deliver(self, con: sqlite3.Connection, title: str, message: str, kind: str, ticket: str | None) -> None:
        for channel in ("macos", "slack"):
            try:
                if channel == "macos":
                    notify_macos(title, message)
                else:
                    self._slack(con, title, message, kind, ticket)
            except Exception as e:  # network errors can echo the address: name the class only
                why = str(e) if isinstance(e, NotDelivered) else type(e).__name__
                db.event(con, ticket, "alert_failed", self.clock(), channel=channel, about=kind, error=why)

    def _slack(self, con: sqlite3.Connection, title: str, message: str, kind: str, ticket: str | None) -> None:
        slack = integrations.REGISTRY["slack"]
        if not integrations.is_enabled(con, "slack"):
            return
        values = integrations.saved_values(con, "slack")
        if values.get(kind) == "false":  # a box never saved counts as ticked, as the card shows it
            return
        webhook = integrations.read_secret(slack, values)
        if not webhook:
            raise NotDelivered("no webhook in the keychain")
        url = ticket_url(con, ticket) if ticket else ""
        code = post_slack(webhook, slack_text(self.f, title, message, ticket, url))
        if not 200 <= code < 300:
            raise NotDelivered(f"HTTP {code}")
