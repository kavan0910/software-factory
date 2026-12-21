"""What happens when a step fails with an error (a tracker that is down, a model that answers nonsense, a bug).

The ticket stays in its state and is tried again, but not on every tick for ever: a real run once logged the same error
153 times. The first retry is immediate (most blips are gone by the next tick), then the wait grows. After MAX_TRIES in
a row the ticket is held, with the reason shown, until a person presses Retry on its page or runs `factory resume KEY`.

Two kinds of error never hold a ticket, because waiting fixes them and trying costs nothing: the network, and model
access (no key, a spending cap). Neither do errors in the states that only poll (a PR review, the 14-day monitor).

The record lives in the ticket's flags as `error`: {state, kind, message, count, at, retry_at, held}.
"""

from __future__ import annotations

import sqlite3

import httpx

from .harness.base import RealCallsDisabled
from .retention import redact

DELAYS_S = (0, 60, 300, 1800)  # the wait after the 1st, 2nd, 3rd, 4th failure in a row
MAX_TRIES = len(DELAYS_S) + 1
WAIT_CAP_S = 300  # for errors that never hold: how often the line looks again
POLLING_STATES = ("awaiting-review", "monitor")
MAX_MESSAGE = 400


def kind_of(e: Exception) -> str:
    if isinstance(e, RealCallsDisabled):
        return "model-access"
    if isinstance(e, ConnectionError | TimeoutError | httpx.TransportError):
        return "network"
    return "error"


def after(previous: dict | None, state: str, e: Exception, now: float) -> dict:
    """The ticket's error record after one more failure. Failures count up only while the ticket is in one state."""
    count = previous["count"] + 1 if previous and previous["state"] == state else 1
    kind = kind_of(e)
    may_hold = kind == "error" and state not in POLLING_STATES
    held = may_hold and count >= MAX_TRIES
    delay = DELAYS_S[min(count, len(DELAYS_S)) - 1]
    if not may_hold:
        delay = min(delay, WAIT_CAP_S)
    message = str(e) if kind == "model-access" else f"{type(e).__name__}: {e}"
    return {
        "state": state,
        "kind": kind,
        "message": redact(message)[:MAX_MESSAGE],
        "count": count,
        "at": now,
        "retry_at": None if held else now + delay,
        "held": held,
    }


def must_wait(error: dict | None, state: str, now: float) -> bool:
    if not error or error["state"] != state:  # a person moved the ticket on: the old error is moot
        return False
    return error["held"] or now < error["retry_at"]


def is_held(error: dict | None, state: str) -> bool:
    return bool(error and error["state"] == state and error["held"])


def clear(con: sqlite3.Connection, key: str) -> None:
    """Try again on the next tick, with a fresh count. One SQL statement: the runner may be writing other flags."""
    con.execute("UPDATE tickets SET flags_json = json_remove(flags_json, '$.error') WHERE key = ?", (key,))


def clear_model_access(con: sqlite3.Connection) -> None:
    """A new key was saved or switched on: every ticket waiting for one tries again now."""
    con.execute(
        "UPDATE tickets SET flags_json = json_remove(flags_json, '$.error')"
        " WHERE json_extract(flags_json, '$.error.kind') = 'model-access'"
    )
