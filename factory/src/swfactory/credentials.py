"""Bring your own API key.

The repo ships with no key. Whoever runs the factory can open Settings in the console, switch on "Use my own API
key", pick a provider and paste a key. From then on every agent call goes to that provider on that key.

Where things live, and why:
  - The key goes into the operating system's keychain (macOS Keychain, Windows Credential Locker, Secret Service on
    Linux) under service `factory/byo-<provider>`. It is never written to the repo, factory.yaml, the state database,
    the run store, an event or a log line.
  - The state database holds only the switch (`byo_enabled`, `byo_provider`) and the last four characters of each key
    (`byo_hint_<provider>`), so the console can show "…a1b2" without reading the keychain on every poll.
  - Calls go straight from this machine to the provider. Nothing is sent to anyone else.

The budget caps in factory.yaml (`budget_usd`) still apply on a visitor's own key: they are the guard on someone's
money, so a runaway loop stops at the cap instead of at the credit card.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from dataclasses import dataclass

from . import db


@dataclass(frozen=True)
class Provider:
    id: str
    name: str
    harness: str  # the harness kind that talks to it (factory.yaml: harness.default)
    prefix: str  # what a real key starts with: catches a pasted-wrong-thing before it costs a failed run
    where: str  # where the person gets one
    models: str  # one line on what runs on it


PROVIDERS: dict[str, Provider] = {
    "anthropic": Provider(
        "anthropic",
        "Claude (Anthropic)",
        "sdk",
        "sk-ant-",
        "console.anthropic.com/settings/keys",
        "Every agent runs on the Claude tier factory.yaml assigns it",
    ),
    "gemini": Provider(
        "gemini",
        "Gemini (Google)",
        "gemini",
        "AIza",
        "aistudio.google.com/apikey",
        "Each Claude tier runs on the Gemini model mapped to it in factory.yaml",
    ),
}

SERVICE = "factory/byo-{}"
ACCOUNT = "api-key"
_SHAPE = re.compile(r"^[A-Za-z0-9_\-.]{20,400}$")  # no spaces, quotes or newlines: those are paste accidents


class KeyProblem(ValueError):
    """The key can't be used or stored; the message is safe to show a person (it never contains the key)."""


def _keyring():
    try:
        import keyring
        from keyring.errors import KeyringError  # noqa: F401
    except ImportError as e:  # pragma: no cover
        raise KeyProblem("the keyring package is missing: run `uv sync`") from e
    return keyring


def _check(provider: str, key: str) -> str:
    p = PROVIDERS.get(provider)
    if p is None:
        raise KeyProblem(f"unknown provider {provider!r}; choose one of {', '.join(PROVIDERS)}")
    key = key.strip()
    if not _SHAPE.match(key):
        raise KeyProblem("that doesn't look like an API key: paste only the key, with no spaces or quotes")
    if not key.startswith(p.prefix):
        raise KeyProblem(f"a {p.name} key starts with {p.prefix!r}; this one doesn't")
    return key


def hint(key: str) -> str:
    return key[-4:]


def provider_enabled(con: sqlite3.Connection) -> str | None:
    """The provider whose own key is switched on, or None. Reads the database only (never the keychain), so it is
    cheap enough for the console's once-a-second poll."""
    if db.get_control(con, "byo_enabled") != "1":
        return None
    p = db.get_control(con, "byo_provider")
    return p if p in PROVIDERS else None


def status(con: sqlite3.Connection) -> dict:
    on = provider_enabled(con)
    chosen = db.get_control(con, "byo_provider")
    return {
        "enabled": on is not None,
        "provider": chosen if chosen in PROVIDERS else "anthropic",
        "providers": [
            {
                "id": p.id,
                "name": p.name,
                "prefix": p.prefix,
                "where": p.where,
                "models": p.models,
                "hint": db.get_control(con, f"byo_hint_{p.id}") or None,  # last four characters, or None: no key stored
            }
            for p in PROVIDERS.values()
        ],
    }


def save(con: sqlite3.Connection, provider: str, key: str) -> None:
    key = _check(provider, key)
    kr = _keyring()
    try:
        kr.set_password(SERVICE.format(provider), ACCOUNT, key)
    except Exception as e:  # keyring has no single error type across backends
        raise KeyProblem(
            "this computer has no usable keychain, so the key can't be stored safely "
            f"({type(e).__name__}). Install a keyring backend, or run on macOS, Windows or a Linux desktop."
        ) from None
    db.set_control(con, f"byo_hint_{provider}", hint(key))


def forget(con: sqlite3.Connection, provider: str) -> None:
    if provider not in PROVIDERS:
        raise KeyProblem(f"unknown provider {provider!r}")
    kr = _keyring()
    with contextlib.suppress(Exception):  # already gone: the goal is "no key stored", which is true
        kr.delete_password(SERVICE.format(provider), ACCOUNT)
    db.set_control(con, f"byo_hint_{provider}", "")
    if provider_enabled(con) == provider:
        db.set_control(con, "byo_enabled", "")


def set_enabled(con: sqlite3.Connection, enabled: bool, provider: str | None = None) -> None:
    if provider is not None:
        if provider not in PROVIDERS:
            raise KeyProblem(f"unknown provider {provider!r}")
        db.set_control(con, "byo_provider", provider)
    chosen = db.get_control(con, "byo_provider") or "anthropic"
    if enabled and not db.get_control(con, f"byo_hint_{chosen}"):
        raise KeyProblem(f"paste a {PROVIDERS[chosen].name} key first: none is stored")
    db.set_control(con, "byo_enabled", "1" if enabled else "")
    if enabled:
        from . import retry  # imports the harness package, which imports this module

        retry.clear_model_access(con)  # tickets that were waiting for a working key


def test_key(provider: str, models: list[str], client=None) -> dict:
    """Ask the provider whether the stored key works, by listing the models it may use: no model is called, so it is
    free. {ok, detail}; the detail never contains the key."""
    import httpx

    if provider not in PROVIDERS:
        raise KeyProblem(f"unknown provider {provider!r}")
    name = PROVIDERS[provider].name
    key = read_key(provider)
    if not key:
        raise KeyProblem(f"no {name} key is stored: paste one first")
    if provider == "anthropic":
        url = "https://api.anthropic.com/v1/models"
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
        params: dict = {"limit": 1000}
    else:
        url = "https://generativelanguage.googleapis.com/v1beta/models"
        headers, params = {"x-goog-api-key": key}, {"pageSize": 1000}
    own = client is None
    client = client or httpx.Client(timeout=15)
    try:
        r = client.get(url, headers=headers, params=params)
    except httpx.HTTPError as e:
        return {"ok": False, "detail": f"Couldn't reach {name} ({type(e).__name__}). Check this computer's connection."}
    finally:
        if own:
            client.close()
    if r.status_code in (400, 401, 403):
        return {"ok": False, "detail": f"{name} refused this key. It may be wrong, expired or deleted."}
    if r.status_code != 200:
        return {"ok": False, "detail": f"{name} answered {r.status_code}. Try again in a minute."}
    body = r.json()
    ids = {
        str(m.get("id") or m.get("name", "")).removeprefix("models/") for m in body.get("data", body.get("models", []))
    }
    missing = [m for m in models if m not in ids]
    if missing:
        return {"ok": False, "detail": f"The key works, but it can't use {', '.join(missing)} (set in factory.yaml)."}
    return {"ok": True, "detail": f"{name} accepted the key, and it can use every model the agents need."}


def read_key(provider: str) -> str | None:
    """The stored key itself, for a harness about to make a call. The only function that returns it."""
    return _keyring().get_password(SERVICE.format(provider), ACCOUNT)
