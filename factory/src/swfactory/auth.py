"""Accounts, sessions, roles and invite codes for the console.

Modelled on Atelier's auth: the first account is the admin; the admin creates accounts directly or hands out one-time
invite codes; passwords are scrypt hashes; a session token is random, lives only in an HttpOnly cookie and is stored
hashed, so a copy of the database can't be used to sign in.

Roles
  admin     everything, plus accounts and invite codes
  manager   runs the factory and owns Settings (API keys, integrations), but cannot touch accounts or invites
  operator  runs the factory: start and steer tickets, approve, upload to the knowledge base, pause the line
  viewer    reads everything, changes nothing

Until the first account exists the console is in open local mode (as it was before accounts existed): fine on a laptop,
and the console refuses to stay open when it is served on a public URL (see console/app.py).

Everything here is standard library; the tables are created on first use, so an existing state database just works.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
import unicodedata
import uuid
from collections import defaultdict

ROLES = ("admin", "manager", "operator", "viewer")
MIN_PASSWORD = 10
SESSION_TTL_S = 14 * 24 * 3600
SESSION_SLIDE_S = 24 * 3600  # only write the new expiry when it has moved this far
INVITE_MINUTES = (5, 10, 15, 30, 60, 1440)
INVITE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O/1/I/L: nothing to misread when it is read out loud
INVITE_LENGTH = 8
_EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,255}\.[^@\s]{2,}$")

USERS_DDL = """
CREATE TABLE {name} (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('admin','manager','operator','viewer')),
  disabled_at REAL,
  created_at REAL NOT NULL,
  last_login REAL
)"""
INVITES_DDL = """
CREATE TABLE {name} (
  id TEXT PRIMARY KEY,
  code_hash TEXT NOT NULL UNIQUE,
  hint TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('admin','manager','operator','viewer')),
  created_by TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at REAL NOT NULL,
  expires_at REAL NOT NULL,
  used_at REAL,
  used_by TEXT REFERENCES users(id) ON DELETE SET NULL,
  revoked_at REAL
)"""
SCHEMA = (
    USERS_DDL.format(name="IF NOT EXISTS users").replace(
        "CREATE TABLE IF NOT EXISTS users", "CREATE TABLE IF NOT EXISTS users"
    )
    + ";\n"
    + """
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  expires_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);
"""
    + INVITES_DDL.format(name="IF NOT EXISTS invites")
    + ";\n"
)


class AuthError(Exception):
    """Something a person can fix. `status` is the HTTP code; the message is safe to show (it holds no secret)."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def ensure(con: sqlite3.Connection) -> None:
    con.executescript(SCHEMA)
    _allow_manager_role(con)


def _allow_manager_role(con: sqlite3.Connection) -> None:
    """Databases made before the manager role have `CHECK (role IN ('admin','operator','viewer'))`, which SQLite can't
    alter in place: rebuild the two tables (SQLite's documented 12-step procedure), keeping every row and every session.
    Runs once; a database that already allows the role is left alone."""
    old = [
        t
        for t in ("users", "invites")
        if (row := con.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?", (t,)).fetchone())
        and "'manager'" not in row["sql"]
    ]
    if not old:
        return
    con.execute("PRAGMA foreign_keys = OFF")  # must be set outside a transaction
    try:
        con.execute("BEGIN IMMEDIATE")
        for t, ddl in (("users", USERS_DDL), ("invites", INVITES_DDL)):
            if t not in old:
                continue
            con.execute(ddl.format(name=f"{t}_new"))
            cols = ", ".join(r["name"] for r in con.execute(f"PRAGMA table_info({t}_new)"))  # by name, not position
            con.execute(f"INSERT INTO {t}_new ({cols}) SELECT {cols} FROM {t}")
            con.execute(f"DROP TABLE {t}")
            con.execute(f"ALTER TABLE {t}_new RENAME TO {t}")
        bad = con.execute("PRAGMA foreign_key_check").fetchall()
        if bad:
            raise AuthError(f"the accounts migration would break {len(bad)} references: nothing was changed", 500)
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    finally:
        con.execute("PRAGMA foreign_keys = ON")


# ---------------------------------------------------------------------------------------------------------- passwords

_N, _R, _P = 2**14, 8, 1


def _scrypt(password: str, salt: bytes, n: int, r: int, p: int, length: int) -> bytes:
    pw = unicodedata.normalize("NFKC", password).encode()  # so the same word typed on two keyboards matches
    return hashlib.scrypt(pw, salt=salt, n=n, r=r, p=p, maxmem=64 * 1024 * 1024, dklen=length)


def _b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def hash_password(password: str) -> str:
    if not isinstance(password, str) or len(password) < MIN_PASSWORD:
        raise AuthError(f"the password needs at least {MIN_PASSWORD} characters")
    if len(password) > 256:
        raise AuthError("the password is too long (256 characters at most)")
    salt = secrets.token_bytes(16)
    return f"scrypt${_N}${_R}${_P}${_b64(salt)}${_b64(_scrypt(password, salt, _N, _R, _P, 64))}"


def verify_password(password: str, stored: str | None) -> bool:
    """Constant-time; a malformed stored hash is simply 'no', never an error."""
    try:
        scheme, n, r, p, salt, digest = (stored or "").split("$")
        if scheme != "scrypt" or not isinstance(password, str) or len(password) > 256:
            return False
        want = _unb64(digest)
        got = _scrypt(password, _unb64(salt), int(n), int(r), int(p), len(want))
        return hmac.compare_digest(got, want)
    except Exception:
        return False


_DUMMY = None


def _burn_time(password: str) -> None:
    """Spend about as long as a real check, so an unknown email can't be told apart from a wrong password by timing."""
    global _DUMMY
    _DUMMY = _DUMMY or hash_password("not-a-real-password")
    verify_password(password, _DUMMY)


# ----------------------------------------------------------------------------------------------------- rate limiting


class Limiter:
    """In-memory, per process: `max` failures per `window` seconds per key (an IP, an email, an invite-code guesser)."""

    def __init__(self, max_failures: int = 8, window: float = 15 * 60):
        self.max, self.window = max_failures, window
        self._hits: dict[str, list[float]] = defaultdict(list)

    def retry_after(self, key: str, now: float | None = None) -> float:
        now = now if now is not None else time.time()
        hits = [t for t in self._hits[key] if t > now - self.window]
        self._hits[key] = hits
        return (hits[0] + self.window - now) if len(hits) >= self.max else 0.0

    def fail(self, key: str, now: float | None = None) -> None:
        self._hits[key].append(now if now is not None else time.time())
        if len(self._hits) > 10_000:
            now = now if now is not None else time.time()
            for k in [k for k, v in self._hits.items() if not v or v[-1] <= now - self.window]:
                del self._hits[k]

    def reset(self, key: str) -> None:
        self._hits.pop(key, None)


def _clean_email(email: str) -> str:
    e = (email or "").strip().lower()
    if not _EMAIL.match(e):
        raise AuthError("enter a valid email address")
    return e


def _clean_name(name: str, email: str) -> str:
    n = " ".join((name or "").split())[:80]
    return n or email.split("@")[0]


def _clean_role(role: str) -> str:
    if role not in ROLES:
        raise AuthError(f"the role must be one of: {', '.join(ROLES)}")
    return role


# ---------------------------------------------------------------------------------------------------------- accounts


def public(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "email": row["email"],
        "name": row["name"],
        "role": row["role"],
        "disabled": row["disabled_at"] is not None,
        "created_at": row["created_at"],
        "last_login": row["last_login"],
    }


def user_count(con: sqlite3.Connection) -> int:
    return con.execute("SELECT COUNT(*) FROM users").fetchone()[0]


def _active_admins(con: sqlite3.Connection, excluding: str | None = None) -> int:
    return con.execute(
        "SELECT COUNT(*) FROM users WHERE role = 'admin' AND disabled_at IS NULL AND id IS NOT ?", (excluding,)
    ).fetchone()[0]


def create_user(
    con: sqlite3.Connection, email: str, name: str, password: str, role: str, now: float | None = None
) -> dict:
    email, role = _clean_email(email), _clean_role(role)
    h = hash_password(password)
    uid = str(uuid.uuid4())
    try:
        con.execute(
            "INSERT INTO users (id, email, name, password_hash, role, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (uid, email, _clean_name(name, email), h, role, now if now is not None else time.time()),
        )
    except sqlite3.IntegrityError:
        raise AuthError("an account with that email already exists", 409) from None
    return public(con.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())


def create_first_admin(con: sqlite3.Connection, email: str, name: str, password: str) -> dict:
    """Atomic: two tabs racing on first-run setup can't both become admin."""
    con.execute("BEGIN IMMEDIATE")
    try:
        if user_count(con):
            raise AuthError("the admin account already exists: sign in", 409)
        u = create_user(con, email, name, password, "admin")
        con.execute("COMMIT")
        return u
    except BaseException:
        con.execute("ROLLBACK")
        raise


def authenticate(con: sqlite3.Connection, email: str, password: str, now: float | None = None) -> dict:
    now = now if now is not None else time.time()
    row = con.execute("SELECT * FROM users WHERE email = ?", ((email or "").strip().lower(),)).fetchone()
    if row is None:
        _burn_time(password if isinstance(password, str) else "")
        raise AuthError("wrong email or password", 401)
    if not verify_password(password, row["password_hash"]):
        raise AuthError("wrong email or password", 401)
    if row["disabled_at"] is not None:  # said only after the password is right, so it reveals nothing to a guesser
        raise AuthError("this account is disabled: ask an admin", 403)
    con.execute("UPDATE users SET last_login = ? WHERE id = ?", (now, row["id"]))
    return public(con.execute("SELECT * FROM users WHERE id = ?", (row["id"],)).fetchone())


def list_users(con: sqlite3.Connection) -> list[dict]:
    return [public(r) for r in con.execute("SELECT * FROM users ORDER BY created_at, email")]


def update_user(
    con: sqlite3.Connection,
    uid: str,
    *,
    role: str | None = None,
    disabled: bool | None = None,
    password: str | None = None,
    name: str | None = None,
    now: float | None = None,
) -> dict:
    row = con.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None:
        raise AuthError("no such account", 404)
    new_role = _clean_role(role) if role is not None else row["role"]
    now = now if now is not None else time.time()
    will_be_disabled = row["disabled_at"] is not None if disabled is None else disabled
    losing_admin = row["role"] == "admin" and row["disabled_at"] is None and (new_role != "admin" or will_be_disabled)
    if losing_admin and _active_admins(con, excluding=uid) == 0:
        raise AuthError("there must always be one active admin: promote someone else first", 409)
    sets, args = [], []
    if role is not None:
        sets.append("role = ?")
        args.append(new_role)
    if disabled is not None:
        sets.append("disabled_at = ?")
        args.append(now if disabled else None)
    if name is not None:
        sets.append("name = ?")
        args.append(_clean_name(name, row["email"]))
    if password is not None:
        sets.append("password_hash = ?")
        args.append(hash_password(password))
    if sets:
        con.execute(f"UPDATE users SET {', '.join(sets)} WHERE id = ?", (*args, uid))
    if password is not None or disabled or (role is not None and new_role != row["role"]):
        con.execute("DELETE FROM sessions WHERE user_id = ?", (uid,))  # a changed password, role or ban signs them out
    return public(con.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())


def delete_user(con: sqlite3.Connection, uid: str) -> None:
    row = con.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    if row is None:
        raise AuthError("no such account", 404)
    if row["role"] == "admin" and row["disabled_at"] is None and _active_admins(con, excluding=uid) == 0:
        raise AuthError("there must always be one active admin: promote someone else first", 409)
    con.execute("DELETE FROM users WHERE id = ?", (uid,))  # sessions go with it (ON DELETE CASCADE)


# ---------------------------------------------------------------------------------------------------------- sessions


def _hash_token(token: str) -> str:
    return hashlib.sha256(b"factory-session:" + token.encode()).hexdigest()


def create_session(con: sqlite3.Connection, uid: str, now: float | None = None) -> str:
    now = now if now is not None else time.time()
    con.execute("DELETE FROM sessions WHERE expires_at < ?", (now,))  # opportunistic cleanup
    token = secrets.token_urlsafe(32)
    con.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (_hash_token(token), uid, now + SESSION_TTL_S),
    )
    return token


def user_for_token(con: sqlite3.Connection, token: str | None, now: float | None = None) -> dict | None:
    if not token or len(token) > 200:
        return None
    now = now if now is not None else time.time()
    h = _hash_token(token)
    row = con.execute(
        "SELECT u.*, s.expires_at AS s_exp FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
        (h,),
    ).fetchone()
    if row is None:
        return None
    if row["s_exp"] <= now or row["disabled_at"] is not None:
        con.execute("DELETE FROM sessions WHERE token_hash = ?", (h,))
        return None
    if row["s_exp"] - now < SESSION_TTL_S - SESSION_SLIDE_S:
        con.execute("UPDATE sessions SET expires_at = ? WHERE token_hash = ?", (now + SESSION_TTL_S, h))
    return public(row)


def destroy_session(con: sqlite3.Connection, token: str | None) -> None:
    if token:
        con.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))


# ----------------------------------------------------------------------------------------------------------- invites


def _hash_code(code: str) -> str:
    return hashlib.sha256(b"factory-invite:" + code.encode()).hexdigest()


def normalize_code(raw: object) -> str | None:
    """'k7qm 4xpa' and 'K7QM-4XPA' are the same code; look-alike letters are mapped; None if it can't be a code."""
    if not isinstance(raw, str):
        return None
    s = re.sub(r"[\s-]+", "", raw.upper()).replace("O", "0").replace("I", "1").replace("L", "1")
    if len(s) != INVITE_LENGTH or any(c not in INVITE_ALPHABET for c in s):
        return None
    return s


def format_code(code: str) -> str:
    return f"{code[:4]}-{code[4:]}"


def create_invite(con: sqlite3.Connection, admin_id: str, role: str, minutes: int, now: float | None = None) -> dict:
    role = _clean_role(role)
    if minutes not in INVITE_MINUTES:
        raise AuthError(f"the lifetime must be one of {', '.join(map(str, INVITE_MINUTES))} minutes")
    now = now if now is not None else time.time()
    code = "".join(secrets.choice(INVITE_ALPHABET) for _ in range(INVITE_LENGTH))
    iid = str(uuid.uuid4())
    con.execute(
        "INSERT INTO invites (id, code_hash, hint, role, created_by, created_at, expires_at) VALUES (?,?,?,?,?,?,?)",
        (iid, _hash_code(code), code[-2:], role, admin_id, now, now + minutes * 60),
    )
    # the only time the plain code exists anywhere
    return {"id": iid, "code": format_code(code), "role": role, "expires_at": now + minutes * 60}


def list_invites(con: sqlite3.Connection, now: float | None = None, limit: int = 30) -> list[dict]:
    now = now if now is not None else time.time()
    out = []
    for r in con.execute(
        "SELECT i.*, u.email AS used_email FROM invites i LEFT JOIN users u ON u.id = i.used_by "
        "ORDER BY i.created_at DESC LIMIT ?",
        (limit,),
    ):
        status = (
            "used"
            if r["used_at"]
            else "revoked"
            if r["revoked_at"]
            else "active"
            if r["expires_at"] > now
            else "expired"
        )
        out.append(
            {
                "id": r["id"],
                "hint": r["hint"],
                "role": r["role"],
                "status": status,
                "created_at": r["created_at"],
                "expires_at": r["expires_at"],
                "used_by": r["used_email"],
            }
        )
    return out


def revoke_invite(con: sqlite3.Connection, iid: str, now: float | None = None) -> None:
    n = con.execute(
        "UPDATE invites SET revoked_at = ? WHERE id = ? AND used_at IS NULL AND revoked_at IS NULL",
        (now if now is not None else time.time(), iid),
    ).rowcount
    if n != 1:
        raise AuthError("that invite is already used or revoked", 404)


def redeem_invite(
    con: sqlite3.Connection, raw_code: str, email: str, name: str, password: str, now: float | None = None
) -> dict:
    """Use the code up and create the account in one transaction: one code makes exactly one account, even when two
    browsers submit it at the same moment."""
    now = now if now is not None else time.time()
    code = normalize_code(raw_code)
    if code is None:
        raise AuthError("that invite code isn't valid", 400)
    email = _clean_email(email)
    pw_hash = hash_password(password)
    con.execute("BEGIN IMMEDIATE")
    try:
        inv = con.execute("SELECT * FROM invites WHERE code_hash = ?", (_hash_code(code),)).fetchone()
        if inv is None or inv["revoked_at"]:
            raise AuthError("that invite code isn't valid", 400)
        if inv["used_at"]:
            raise AuthError("that invite code was already used: ask for a new one", 400)
        if inv["expires_at"] <= now:
            raise AuthError("that invite code has expired: ask for a new one", 400)
        uid = str(uuid.uuid4())
        try:
            con.execute(
                "INSERT INTO users (id, email, name, password_hash, role, created_at) VALUES (?,?,?,?,?,?)",
                (uid, email, _clean_name(name, email), pw_hash, inv["role"], now),
            )
        except sqlite3.IntegrityError:
            raise AuthError("an account with that email already exists", 409) from None
        con.execute("UPDATE invites SET used_at = ?, used_by = ? WHERE id = ?", (now, uid, inv["id"]))
        con.execute("COMMIT")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    return public(con.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone())


# ---------------------------------------------------------------------------------------------------- authorization

# Accounts and invite codes: admin only, reads included (they list who can get in).
USER_ADMIN_PREFIXES = ("/api/users", "/api/invites")
# API keys and integrations: how money is spent and what the factory can reach. Admin or manager, reads included.
SETTINGS_PREFIXES = ("/api/byo", "/api/integrations")
# Reachable with no session: how a person gets one.
PUBLIC_API = frozenset({"/api/auth/me", "/api/auth/login", "/api/auth/setup", "/api/auth/signup", "/api/auth/logout"})


def can_do(role: str) -> dict:
    """What the console may offer an account role. Whether someone may change *tickets* is not decided here but by
    their role in each project (projects.py); `write` here only says the account is not an admin or manager."""
    return {"write": False, "admin": role == "admin", "settings": role in ("admin", "manager")}


def authorize(user: dict | None, method: str, path: str) -> tuple[int, str] | None:
    """None when allowed, else (status, message). `user` None = no valid session. Project rules (who may see or change
    which ticket) are applied after this, in console/policy.py."""
    if user is None:
        return 401, "sign in"
    role = user["role"]
    if path.startswith(USER_ADMIN_PREFIXES):
        return None if role == "admin" else (403, "only an admin can manage accounts")
    if path.startswith(SETTINGS_PREFIXES):
        return None if role in ("admin", "manager") else (403, "only an admin or a manager can change settings")
    return None
