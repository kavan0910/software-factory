"""SQLite the way every part uses it: one connection per thread, all-or-nothing writes, an event log, named settings
and leases. A database that uses `event`, `set_control` or a lease has the two tables in TABLES."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

TABLES = (
    "CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, ticket TEXT, kind TEXT NOT NULL,"
    " detail TEXT NOT NULL DEFAULT '{}', at REAL NOT NULL)",
    "CREATE TABLE IF NOT EXISTS control (key TEXT PRIMARY KEY, value TEXT NOT NULL)",
)


def share(con: sqlite3.Connection, wait_s: float = 10) -> None:
    """Let several processes use this file at once: they wait for each other, and nobody waits to read.

    Turning WAL on does not wait, whatever busy_timeout says. So when two processes open a new file at the same moment
    one of them is told it is locked, and has to ask again."""
    con.execute(f"PRAGMA busy_timeout = {int(wait_s * 1000)}")
    until = time.monotonic() + wait_s
    while True:
        try:
            con.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as e:
            if "locked" not in str(e) or time.monotonic() > until:
                raise
            time.sleep(0.02)


class PerThread:
    """A connection for code that many threads call, such as the console's request handlers: each thread gets its own.

    One sqlite3 connection used by two threads at once fails now and then with "bad parameter or other API misuse",
    or gives one request another one's rows. `open_` makes a connection; `:memory:` cannot be shared this way."""

    def __init__(self, open_: Callable[[], sqlite3.Connection]):
        self._open, self._local = open_, threading.local()
        self._con()  # now, so a bad path fails at start-up and migrations run once

    def _con(self) -> sqlite3.Connection:
        con = getattr(self._local, "con", None)
        if con is None:
            con = self._local.con = self._open()
        return con

    def __getattr__(self, name: str):
        return getattr(self._con(), name)

    def __enter__(self):
        return self._con().__enter__()

    def __exit__(self, *exc):
        return self._con().__exit__(*exc)


@contextmanager
def transaction(con: sqlite3.Connection) -> Iterator[None]:
    """BEGIN IMMEDIATE … COMMIT, or ROLLBACK when anything at all goes wrong."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise


def event(con: sqlite3.Connection, ticket: str | None, kind: str, at: float, **detail) -> None:
    con.execute(
        "INSERT INTO events (ticket, kind, detail, at) VALUES (?, ?, ?, ?)",
        (ticket, kind, json.dumps(detail, default=str), at),
    )


def get_control(con: sqlite3.Connection, key: str, default: str = "") -> str:
    row = con.execute("SELECT value FROM control WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_control(con: sqlite3.Connection, key: str, value: str) -> None:
    con.execute(
        "INSERT INTO control (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


LEASE_TTL_S = 900.0  # a tick that builds in Docker can take minutes; a crashed holder's lease expires


def acquire_lease(con: sqlite3.Connection, name: str, owner: str, now: float, ttl: float = LEASE_TTL_S) -> str | None:
    """Take a named lease (atomic under BEGIN IMMEDIATE). Returns None when taken, else the current holder."""
    con.execute("BEGIN IMMEDIATE")
    try:
        row = con.execute("SELECT value FROM control WHERE key = ?", (f"lease:{name}",)).fetchone()
        if row:
            holder, _, until = row["value"].rpartition("|")
            if holder != owner and float(until) > now:
                con.execute("COMMIT")
                return holder
        set_control(con, f"lease:{name}", f"{owner}|{now + ttl}")
        con.execute("COMMIT")
        return None
    except Exception:
        con.execute("ROLLBACK")
        raise


def release_lease(con: sqlite3.Connection, name: str, owner: str) -> None:
    row = con.execute("SELECT value FROM control WHERE key = ?", (f"lease:{name}",)).fetchone()
    if row and row["value"].rpartition("|")[0] == owner:
        con.execute("DELETE FROM control WHERE key = ?", (f"lease:{name}",))
