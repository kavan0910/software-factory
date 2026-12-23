"""Addresses of routes and calls, in one shape, so `/tasks/{id}`, `/tasks/:id` and `/tasks/${t.id}` can be compared.

`{}` is one unknown part and `{*}` is everything after it."""

from __future__ import annotations

import functools
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ..redteam.surface import METHODS as _METHODS

METHODS = tuple(_METHODS.split("|"))
ANY = "*"  # a method nobody could read, or a route that takes them all
MAX_PATH = 300
_REST = re.compile(r"\{\w{1,60}:path\}|<path:\w{1,60}>|\*\w{0,60}")
_PARAM = re.compile(r"\{[^{}/]{0,80}\}|<[^<>/]{1,80}>|:\w{1,60}(?:\([^()/]{0,80}\))?\??")
LOCAL = ("localhost", "127.0.0.1", "0.0.0.0", "")


@dataclass
class Route:
    method: str
    path: str  # as people write it, under the place its router is mounted
    file: str
    line: int = 0
    framework: str = ""
    exact: bool = True  # False: where its router is mounted could not be read
    needs: list[str] = field(default_factory=list)  # what a caller must send: query parameters and body fields
    gives: list[str] | None = None  # the fields of its answer; None: not known

    @property
    def key(self) -> tuple[str, str]:
        return self.method, shape(self.path)

    @property
    def op(self) -> str:
        return f"{self.method} {self.path}"


@dataclass
class Call:
    method: str
    path: str
    file: str
    line: int = 0
    host: str = ""  # a real host name written in the code; empty: this system, or not known
    loose: bool = False  # what comes before the path is only known when the app runs

    @property
    def op(self) -> str:
        return f"{self.method} {self.path}"


@functools.lru_cache(maxsize=20_000)
def shape(path: str) -> str:
    parts = []
    for seg in re.split(r"[?#]", path[:MAX_PATH], maxsplit=1)[0].split("/"):
        if not seg:
            continue
        if _REST.fullmatch(seg) or seg == "{*}":
            parts.append("{*}")
            break
        parts.append(_PARAM.sub("{}", seg))
    return "/" + "/".join(parts)


def clean(path: str) -> str:
    """One leading slash, no trailing one, no query, no control characters."""
    path = "".join(c for c in re.split(r"[?#]", path[:MAX_PATH], maxsplit=1)[0] if c.isprintable() and c != "`")
    return "/" + "/".join(p for p in path.split("/") if p)


def split_host(url: str) -> tuple[str, str]:
    """(host, path); a local address counts as this system."""
    if not re.match(r"(?i)(https?|wss?)://", url):
        return "", url
    try:
        u = urlsplit(url)
        host = (u.hostname or "").lower()
    except ValueError:
        return "invalid", "/"
    return ("" if host in LOCAL or "{}" in host else host), u.path or "/"


def _seg(route: str, call: str) -> bool:
    if route == call or route == "{}":
        return True
    if "{}" not in route:
        return False
    head, _, tail = route.partition("{}")
    return call.startswith(head) and call.endswith(tail) and len(call) > len(head) + len(tail)


def _fits(route: list[str], call: list[str]) -> bool:
    if route and route[-1] == "{*}":
        n = len(route) - 1
        return len(call) >= n and all(map(_seg, route[:n], call[:n]))
    return len(route) == len(call) and all(map(_seg, route, call))


def best(call: Call, routes: dict[tuple[str, str], Route]) -> tuple[str, str] | None:
    """The route this call reaches, or None. The most literal one wins, as in every router: `/tasks/summary` before
    `/tasks/{id}`. A call whose start is unknown may also match the end of a longer address."""
    want, found = shape(call.path).strip("/").split("/"), None
    for (method, path), _ in routes.items():
        if ANY not in (method, call.method) and method != call.method:
            continue
        have = path.strip("/").split("/")
        whole = _fits(have, want)
        if not whole:
            tail = have[-len(want) :]
            if not (call.loose and len(have) > len(want) and _fits(tail, want)):
                continue
            if not any(a == b and "{" not in a for a, b in zip(tail, want, strict=False)):
                continue  # only parameters in common: that is no evidence
        same = sum(a == b and "{" not in a for a, b in zip(have if whole else tail, want, strict=False))
        score = (whole, same, method != ANY, -len(have), path)
        if found is None or score > found[0]:
            found = (score, (method, path))
    return found[1] if found else None
