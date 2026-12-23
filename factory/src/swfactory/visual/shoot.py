"""Runs inside the ticket's sandbox, never on the host: start the app, open each page in Chromium, take a screenshot
and run axe-core (axe.min.js next to this file, unmodified, MPL-2.0). Everything goes to ./out for design.py to read.

    python3 shoot.py '{"start": "npm run preview -- --port {port}", "pages": ["/"], "width": 1280}'
"""

import contextlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT = HERE / "out"
MAX_HEIGHT = 5000


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ready(url: str, server: subprocess.Popen, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end and server.poll() is None:
        try:
            urllib.request.urlopen(url, timeout=2)
            return True
        except urllib.error.HTTPError:
            return True  # it answers; a missing page is reported per page
        except OSError:
            time.sleep(0.3)
    return False


def look(browser, base: str, path: str, i: int, width: int, axe: str) -> dict:
    page = browser.new_page(viewport={"width": width, "height": 900}, reduced_motion="reduce")
    out = {"path": path, "shot": "", "error": "", "violations": []}
    try:
        answer = page.goto(base + path, wait_until="load", timeout=30_000)
        if answer is not None and answer.status >= 400:
            out["error"] = f"HTTP {answer.status}"
            return out
        page.wait_for_timeout(700)  # what the app draws after it loads
        height = min(MAX_HEIGHT, page.evaluate("document.documentElement.scrollHeight"))
        page.set_viewport_size({"width": width, "height": max(900, height)})
        page.screenshot(path=str(OUT / f"{i}.png"), animations="disabled")
        out["shot"] = f"{i}.png"
        page.evaluate(axe)  # evaluated, not added as a script tag, so the page's own CSP can't stop it
        found = page.evaluate("async () => (await axe.run(document, {resultTypes: ['violations']})).violations")
        out["violations"] = [
            {
                "id": v["id"],
                "impact": v["impact"] or "minor",
                "help": v["help"][:200],
                "nodes": len(v["nodes"]),
                "targets": [str(n["target"][0])[:150] for n in v["nodes"][:5]],
            }
            for v in found
        ]
    except Exception as e:  # noqa: BLE001 - one page that breaks is a finding; the others are still looked at
        out["error"] = f"{type(e).__name__}: {e}"[:300]
    finally:
        page.close()
    return out


def main() -> int:
    from playwright.sync_api import sync_playwright

    job = json.loads(sys.argv[1])
    OUT.mkdir(exist_ok=True)
    port = free_port()
    base = f"http://127.0.0.1:{port}"
    log = (HERE / "server.log").open("w")
    server = subprocess.Popen(
        ["bash", "-c", job["start"].replace("{port}", str(port))],
        cwd=HERE.parent,
        stdout=log,
        stderr=subprocess.STDOUT,
        start_new_session=True,
    )
    try:
        if not ready(base + job["pages"][0], server, 90):
            print("the app did not start:\n" + (HERE / "server.log").read_text(errors="replace")[-3000:])
            return 1
        with sync_playwright() as p:
            browser = p.chromium.launch()
            axe = (HERE / "axe.min.js").read_text()
            pages = [look(browser, base, path, i, job["width"], axe) for i, path in enumerate(job["pages"])]
            browser.close()
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(server.pid, signal.SIGKILL)
    (OUT / "report.json").write_text(json.dumps({"pages": pages}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
