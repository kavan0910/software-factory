"""Moving a part's rows out of the factory's database, once, into the part's own.

Until version 12 the knowledge and the security tables were in the factory's database. The first command that needs a
part moves them, under the factory's write lock, so nobody adds a row meanwhile: back up, copy in one transaction that
also leaves a mark, compare every row, and only then drop the old tables. Stopped at any point, the next start finds
either the old tables whole and no mark, or the mark, and goes on from there."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from . import db

MOVED = "from-factory"  # in the part's control table: the factory's rows are here


class CantMove(RuntimeError):
    """Nothing was removed, and nothing goes on without somebody looking."""


@dataclass
class Rows:
    """`tables`: parents first; the first one tells whether they are still here. `numbers`: tables whose removed
    numbers must not be given out again. `controls`: keys (or `prefix*`) that belong to the part."""

    part: str
    tables: tuple[str, ...]
    numbers: tuple[str, ...] = ()
    controls: tuple[str, ...] = ()
    before: Callable = field(default=lambda own: None)  # (the part's connection)
    after: Callable = field(default=lambda con, own: None)  # inside the copy: (the factory's, the part's)


def file_of(con) -> Path | None:
    file = next((r["file"] for r in con.execute("PRAGMA database_list") if r["name"] == "main"), "")
    return Path(file) if file else None


def home(con, part: str) -> Path | None:
    """The part's database file, beside this factory's: factory.db -> factory.<part>.db. None: in memory."""
    file = file_of(con)
    return file.with_suffix(f".{part}.db") if file else None


def still_here(con, rows: Rows) -> bool:
    q = "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?"
    return bool(con.execute(q, (rows.tables[0],)).fetchone())


def _rows(con, table: str, cols: list[str]):
    return con.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY rowid")


def _digest(con, table: str, cols: list[str]) -> str:
    h = hashlib.sha256()
    for r in _rows(con, table, cols):
        h.update(repr(tuple(r)).encode())
    return h.hexdigest()


def _controls(con, rows: Rows) -> list:
    q = "SELECT key, value FROM control WHERE key GLOB ?"
    return [r for key in rows.controls for r in con.execute(q, (key,)).fetchall()]


def hand_over(con, own, rows: Rows) -> bool:
    """True when something moved."""
    if not still_here(con, rows):
        return False
    with db.transaction(con):
        if not still_here(con, rows):
            return False  # another process did it while this one waited
        cols = {t: [r["name"] for r in con.execute(f"PRAGMA table_info({t})")] for t in rows.tables}
        controls = _controls(con, rows)
        full = bool(controls) or any(con.execute(f"SELECT 1 FROM {t} LIMIT 1").fetchone() for t in rows.tables)
        if full:
            if state := file_of(con):
                back_up(state, rows.part)
            if not db.get_control(own, MOVED):
                rows.before(own)
                with db.transaction(own):
                    own.execute("PRAGMA defer_foreign_keys = ON")  # a row may point at a later one
                    for t in rows.tables:
                        q = f"INSERT INTO {t} ({', '.join(cols[t])}) VALUES ({', '.join('?' * len(cols[t]))})"
                        own.executemany(q, (tuple(r) for r in _rows(con, t, cols[t])))
                    if rows.numbers:
                        marks = ", ".join("?" * len(rows.numbers))
                        q = f"SELECT name, seq FROM sqlite_sequence WHERE name IN ({marks})"
                        for r in con.execute(q, rows.numbers):
                            own.execute("DELETE FROM sqlite_sequence WHERE name = ?", (r["name"],))
                            own.execute("INSERT INTO sqlite_sequence (name, seq) VALUES (?, ?)", (r["name"], r["seq"]))
                    for r in controls:
                        db.set_control(own, r["key"], r["value"])
                    rows.after(con, own)
                    db.set_control(own, MOVED, str(time.time()))
            wrong = [t for t in rows.tables if _digest(con, t, cols[t]) != _digest(own, t, cols[t])]
            if wrong:
                raise CantMove(
                    f"the {rows.part} rows in the factory's database and in its own differ ({', '.join(wrong)}), so"
                    " nothing was removed. Did an older version of the factory run after the move?"
                )
        for t in reversed(rows.tables):
            con.execute(f"DROP TABLE {t}")
        for r in controls:
            con.execute("DELETE FROM control WHERE key = ?", (r["key"],))
    return full


def back_up(state: Path, part: str) -> Path:
    """The factory's whole database as it is, beside it, read back once to be sure."""
    dest = state.parent / "backups" / f"{state.stem}-before-{part}-moved-{time.strftime('%Y%m%d-%H%M%S')}.db"
    dest.parent.mkdir(parents=True, exist_ok=True)
    a, b = sqlite3.connect(str(state)), sqlite3.connect(str(dest))
    try:
        a.backup(b)
        if b.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise CantMove(f"the backup {dest} can't be read back, so nothing was moved")
    finally:
        a.close()
        b.close()
    dest.chmod(0o600)
    return dest
