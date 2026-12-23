"""Security Lab: cross-site scripting proven in a real browser (swfactory/redteam/browser.py).

A mock frontend shows a comment, or a search query, either as text (the way React does) or as HTML (the way a planted
dangerouslySetInnerHTML does). The browser proof must see the payload run on the second and be shown-but-inert on the
first — and must say "inconclusive", never "blocked", when the page never showed the payload at all.

Needs the optional `browser` extra (Playwright and its Chromium); skipped where it is not installed, as in CI.
"""

from __future__ import annotations

import copy
import pathlib

import pytest
import yaml

playwright = pytest.importorskip("playwright.sync_api", reason="install the `browser` extra to run browser proofs")

from test_security_shapes import SCOPE, make_target, serve  # noqa: E402

from swfactory.redteam import browser, steps  # noqa: E402
from swfactory.redteam.probes import ScopeViolation  # noqa: E402

_REAL = yaml.safe_load((pathlib.Path(__file__).resolve().parents[1] / "security" / "scope.yaml").read_text())
BSCOPE = {**SCOPE, "browser": _REAL["browser"]}
STORED = next(p for p in _REAL["browser_proofs"] if p["mode"] == "stored")
REFLECTED = {  # the pilot shows no URL input, so this one lives here rather than in its scope file
    "version": 1,
    "class": "xss",
    "mode": "reflected",
    "cwe": "CWE-79",
    "op": "GET /search",
    "viewer": "victim",
    "setup": [],
    "view": "/search?q={payload}",
}


@pytest.fixture(scope="module")
def chromium():
    with playwright.sync_playwright() as p:
        try:
            b = p.chromium.launch()
        except Exception as e:  # noqa: BLE001 - the package is there but its browser is not
            pytest.skip(f"Chromium is not installed for Playwright ({type(e).__name__}); run `playwright install`")
        yield b
        b.close()


@pytest.fixture(scope="module")
def urls():
    return {flaw: serve(make_target(flaw)) for flaw in (None, "xss", "xss-reflected")}


def prove(chromium, base: str, proof: dict) -> dict:
    return browser.run_browser_proof(chromium, base, base, BSCOPE, proof)


def test_stored_xss_runs_where_a_comment_is_shown_as_html_and_not_where_it_is_shown_as_text(chromium, urls):
    # The declared pilot proof, unchanged: an invited attacker comments, the victim opens the task.
    bad, good = prove(chromium, urls["xss"], STORED), prove(chromium, urls[None], STORED)
    assert bad["outcome"] == steps.REPRODUCED and bad["control_ok"], bad["reason"]
    assert good["outcome"] == steps.BLOCKED and good["control_ok"], good["reason"]
    assert good["runs"]["attack"]["shown"] and not good["runs"]["attack"]["ran"]  # shown, as text, and inert


def test_reflected_xss_runs_where_the_query_is_shown_as_html_and_not_where_it_is_shown_as_text(chromium, urls):
    bad, good = prove(chromium, urls["xss-reflected"], REFLECTED), prove(chromium, urls[None], REFLECTED)
    assert bad["outcome"] == steps.REPRODUCED and bad["control_ok"], bad["reason"]
    assert good["outcome"] == steps.BLOCKED and good["control_ok"], good["reason"]


def test_a_page_that_never_shows_the_payload_is_inconclusive_not_blocked(chromium, urls):
    # Placing the comment but opening a page that does not show it says nothing about whether it would run.
    p = copy.deepcopy(STORED)
    p["view"] = "/search"
    r = prove(chromium, urls["xss"], p)
    assert r["outcome"] == steps.INCONCLUSIVE and not r["control_ok"]
    assert "never showed" in r["reason"]


def test_the_browser_cannot_load_anything_off_staging(chromium, urls):
    # With the frontend's own origin not allowed, even the page itself is refused: nothing is shown and nothing runs.
    base = urls["xss-reflected"]
    shown, ran = browser._visit(
        chromium, base + "/search?q=hello", {"http://elsewhere.invalid"}, "tasktracker.token", None, "hello", "mk-x"
    )
    assert (shown, ran) == (False, False)


def test_a_browser_proof_is_checked_before_anything_is_sent():
    # A method the scope does not allow is refused from the document alone, as for an HTTP proof.
    odd = copy.deepcopy(STORED)
    odd["setup"].append({"as": "victim", "method": "TRACE", "path": "/api/auth/me"})
    with pytest.raises(ScopeViolation):
        browser.check(odd, BSCOPE)
    for bad in ({"mode": "dom"}, {"view": "https://evil.example/x"}, {"viewer": ""}, {"view": "/tasks/{nothing}"}):
        with pytest.raises(browser.BrowserError):
            browser.check({**copy.deepcopy(STORED), **bad}, BSCOPE)
    browser.check(STORED, BSCOPE)
    browser.check(REFLECTED, BSCOPE)


def test_a_forbidden_route_is_refused_by_the_guard_and_no_page_is_opened(chromium, urls):
    # Logout is out of scope: the guard refuses it before it leaves, so the run stops in setup, unproven.
    forbidden = copy.deepcopy(STORED)
    forbidden["setup"].append({"as": "victim", "method": "POST", "path": "/api/auth/logout"})
    r = prove(chromium, urls["xss"], forbidden)
    assert r["outcome"] == steps.INCONCLUSIVE and "out of scope" in r["reason"]
    assert r["runs"] == {}  # it stopped before any browser visit


def test_the_payload_only_marks_the_page():
    # It shows visible text and sets one run-unique value on the page; it reads nothing and sends nothing.
    p = browser.payload("rtcanary-abc", "mk-abc")
    assert p == "rtcanary-abc <img src=x onerror=\"window.__rt_xss='mk-abc'\">"
    assert "fetch" not in p and "cookie" not in p and "localStorage" not in p
