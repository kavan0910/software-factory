"""Browser attacks (Security Lab): stored and reflected cross-site scripting, proven in a real browser.

The HTTP proofs read a server's answer. Cross-site scripting is different: a server can return a payload verbatim
and still be safe, because what matters is whether the *page* runs it. A React page shows user text as text; the
flaw is a page that hands that text to the DOM as HTML. So a browser proof places a payload through the API (every
request through the probe guard, as for any proof), opens the page a victim would open in headless Chromium, and
watches whether the payload runs.

A browser proof is a small document, like an HTTP one:

    version: 1
    class: xss
    mode: stored            # or reflected: the payload travels in the URL instead of being saved first
    cwe: CWE-79
    op: "POST /api/tasks/{task_id}/comments"   # where the payload enters, for labels and de-duplication
    viewer: victim          # whose browser opens the page (their token is put in the page's storage)
    setup: [...]            # HTTP steps, exactly as in a proof; {payload} is the string under test
    view: "/tasks/{task_id}"                    # the page the viewer opens, on the frontend

It runs twice, as two independent sessions: once with the real payload and once with a benign one (the same visible
text, nothing that can run). Three outcomes, as for the HTTP proofs:

    reproduced    the payload ran in the viewer's page
    blocked       the payload was shown on the page, as text, and did not run
    inconclusive  the page never showed it (nothing can be said), or the benign run misbehaved

The payload proves only that script runs: it sets one run-unique value on the page and does nothing else. The browser
may talk only to the staging frontend and API; every other request it tries is aborted, as the guard does for HTTP.

Needs the optional `browser` extra (Playwright and its Chromium); nothing else in the factory imports it.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx

try:
    from . import steps
    from .probes import Guard, ScopeViolation
except ImportError:  # pragma: no cover - run as a file, beside steps.py and probes.py, inside the browser container
    import steps
    from probes import Guard, ScopeViolation

VERSION = 1
MODES = {"stored", "reflected"}
RENDER_S = 10.0  # how long the page may take to show the content
RUN_S = 3.0  # once it is shown, how long an injected handler gets to fire
INJECTED = {"payload", "canary"}  # values the runner provides to the setup and the view


class BrowserError(ValueError):
    """The browser proof document itself is wrong."""


def payload(canary: str, marker: str) -> str:
    """Visible text, then an element whose error handler sets one value. A script tag would prove nothing: a browser
    never runs a <script> that innerHTML inserts, but it does fire an image's onerror."""
    return f"{canary} <img src=x onerror=\"window.__rt_xss='{marker}'\">"


def check(proof: dict, scope: dict) -> None:
    """Refuse a malformed or out-of-scope browser proof before anything is sent or opened."""
    if not isinstance(proof, dict) or proof.get("version") != VERSION:
        raise BrowserError(f"expected a version {VERSION} browser proof")
    for key in ("class", "op", "cwe"):
        if not isinstance(proof.get(key), str) or not proof[key]:
            raise BrowserError(f"a browser proof names its {key}")
    if proof.get("mode") not in MODES:
        raise BrowserError(f"mode must be one of {sorted(MODES)}")
    view = proof.get("view")
    if not isinstance(view, str) or not view.startswith("/") or "://" in view:
        raise BrowserError("view must be a path on the frontend, starting with /")
    if not proof.get("viewer"):
        raise BrowserError("a browser proof names whose browser opens the page (viewer)")
    setup = proof.get("setup") or []
    if not isinstance(setup, list):
        raise BrowserError("setup must be a list of steps")
    accounts = {s["as"] for s in setup if isinstance(s, dict) and s.get("as") and s["as"] != steps.ANONYMOUS}
    accounts.add(proof["viewer"])
    have = set(steps.RESERVED) | INJECTED | {f"{a}_{f}" for a in accounts for f in ("email", "name", "password", "id")}
    for s in setup:  # the same static check an HTTP proof gets (methods, paths, saved values); a forbidden route is
        steps._check_step(s, "setup", scope.get("actions") or {}, scope, have)  # refused by the guard, before it leaves
    if missing := set(steps.VAR.findall(view)) - have:
        raise BrowserError(f"the view uses {sorted(missing)} before anything saved it")


def _origin(url: str) -> str:
    """scheme://host:port, with a socket's ws/wss read as http/https so it is held to the same allow-list."""
    parts = urlsplit(url)
    scheme = {"ws": "http", "wss": "https"}.get(parts.scheme, parts.scheme)
    return f"{scheme}://{parts.netloc}"


def _visit(browser, url: str, allowed: set[str], token_key: str, token: str | None, canary: str, marker: str):
    """One viewer opening one page: (shown, ran)."""
    from playwright.sync_api import Error as PlaywrightError
    from playwright.sync_api import TimeoutError as PlaywrightTimeout

    context = browser.new_context(service_workers="block")  # a service worker's requests would skip the route below
    try:
        # The browser stays on staging: anything it tries to load from elsewhere is aborted, sockets included.
        context.route("**/*", lambda r: r.continue_() if _origin(r.request.url) in allowed else r.abort())
        context.route_web_socket(
            "**/*", lambda ws: ws.connect_to_server() if _origin(ws.url) in allowed else ws.close()
        )
        if token:  # signed in as the viewer, the way the app itself keeps the session
            context.add_init_script(
                f"try {{ localStorage.setItem({json.dumps(token_key)}, {json.dumps(token)}); }} catch (e) {{}}"
            )
        page = context.new_page()
        try:
            page.goto(url, wait_until="domcontentloaded")
        except PlaywrightError:  # the page could not be opened at all (refused, or the frontend is down): not shown
            return False, False
        try:
            page.wait_for_function(
                "(c) => document.body && document.body.innerText.includes(c)", arg=canary, timeout=RENDER_S * 1000
            )
            shown = True
        except PlaywrightTimeout:
            shown = False
        ran = False
        if shown:
            with contextlib.suppress(PlaywrightTimeout):
                page.wait_for_function("(m) => window.__rt_xss === m", arg=marker, timeout=RUN_S * 1000)
                ran = True
        return shown, ran or bool(page.evaluate("(m) => window.__rt_xss === m", marker))
    finally:
        context.close()


def run_browser_proof(browser, api: str, frontend: str, scope: dict, proof: dict, client=None) -> dict:
    """Run a browser proof against a frontend and the API it talks to; say which outcome it is.

    `browser` is a launched Playwright browser. The API requests go through one probe guard, shared by both runs."""
    check(proof, scope)
    out: dict = {"outcome": steps.INCONCLUSIVE, "reason": "", "effect": None, "control_ok": False, "runs": {}}
    token_key = (scope.get("browser") or {}).get("token_key", "token")
    allowed = {_origin(frontend), _origin(api)}
    guard = Guard(client or httpx.Client(base_url=api, timeout=30), scope)
    seen: dict[str, tuple[bool, bool]] = {}
    try:
        for run, benign in (("control", True), ("attack", False)):  # the benign run first: it must work at all
            s = steps.Session(guard, scope)
            canary = f"rtcanary-{s.ctx['run']}"
            text = canary if benign else payload(canary, s.ctx["marker"])
            s.ctx.update(canary=canary, payload=text)
            s.setup(proof.get("setup") or [])
            # A reflected payload travels in the URL, so it is encoded there; a stored one was saved by the setup.
            ctx = {**s.ctx, "payload": quote(text, safe="")} if proof["mode"] == "reflected" else s.ctx
            view = steps.fill(proof["view"], ctx)
            token = s.token(proof["viewer"])
            seen[run] = _visit(browser, frontend.rstrip("/") + view, allowed, token_key, token, canary, s.ctx["marker"])
            out["runs"][run] = {"view": view, "shown": seen[run][0], "ran": seen[run][1], "trace": s.trace}
        c_shown, c_ran = seen["control"]
        if not c_shown:
            raise steps.Unusable("the page never showed the benign text, so it shows nothing about the payload")
        if c_ran:
            raise steps.Unusable("the marker was set without the payload, so seeing it proves nothing")
        out["control_ok"] = True
        shown, ran = seen["attack"]
        out["effect"] = ran
        if ran:
            out["outcome"], out["reason"] = steps.REPRODUCED, "the payload ran in the viewer's page"
        elif shown:
            out["outcome"], out["reason"] = steps.BLOCKED, "the payload was shown as text and did not run"
        else:
            out["reason"] = "the page never showed the payload, so it is not known whether it would run"
    except (steps.Unusable, ScopeViolation) as e:
        out["reason"] = str(e)
    except Exception as e:  # noqa: BLE001 - the browser failed (a crash, a page reloaded mid-check): nothing learned
        if type(e).__module__.split(".")[0] != "playwright":
            raise
        out["reason"] = f"the browser failed: {e}"[:300]
    out["requests"] = guard.sent
    return out


# The staging frontend on the campaign's internal network, unless the scope says otherwise. Not "web": Chromium's
# HSTS preload list covers that name, so it would turn http://web into https and the page would never open.
FRONTEND = "^http://frontend:8080$"


def main() -> int:  # pragma: no cover - runs inside the browser container
    ap = argparse.ArgumentParser()
    ap.add_argument("--api", required=True)
    ap.add_argument("--frontend", required=True)
    ap.add_argument("--scope", required=True)
    ap.add_argument("--proof", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    scope = json.loads(Path(a.scope).read_text())
    for url, pattern in (
        (a.api, scope["target_pattern"]),
        (a.frontend, (scope.get("browser") or {}).get("frontend_pattern", FRONTEND)),
    ):
        if not re.match(pattern, url):
            print(f"refusing: {url} is not the scope's staging target", file=sys.stderr)
            return 2
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        b = p.chromium.launch(args=["--disable-dev-shm-usage"])
        try:
            res = run_browser_proof(b, a.api, a.frontend, scope, json.loads(Path(a.proof).read_text()))
        finally:
            b.close()
    Path(a.out).write_text(json.dumps(res, indent=2))
    print(f"{res['outcome']}: {res['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
