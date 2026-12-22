"""The standard scanners that look at a running app (Security Lab): nuclei and ZAP, beside the proofs.

They run on the campaign's internal network, against the throwaway copy, and only look: nuclei uses its exposure and
misconfiguration templates, ZAP reads the API description and passes over the answers (its active scan is off). They
are signed out, so what sits behind sign-in is not theirs to judge. What they report is kept with the source
findings, where a person can dismiss it or make it a ticket.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

from .. import source_review

NUCLEI = "projectdiscovery/nuclei:v3.4.10"
ZAP = "ghcr.io/zaproxy/zaproxy:2.16.1"
TEMPLATES = "factory-nuclei-templates"
SCANNERS = ("nuclei", "zap")
TIMEOUT_S = 900
RISK = {"0": None, "1": "low", "2": "medium", "3": "high"}  # ZAP's 0 is a remark, not a flaw


def command(name: str, net: str, out: Path, scope: dict) -> list[str]:
    box = ["docker", "run", "--rm", "--network", net, "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    box += ["--memory", "2g", "-v", f"{out}:/zap/wrk"]
    if name == "nuclei":
        return [
            *box, "-v", f"{TEMPLATES}:/templates:ro", NUCLEI, "-u", "http://app:8000",
            "-t", "/templates/http/misconfiguration", "-t", "/templates/http/exposures",
            "-exclude-tags", "dos,fuzz,intrusive,brute-force,default-login,oast", "-ni", "-duc", "-nh",
            "-rl", "150", "-timeout", "5", "-jsonl", "-o", "/zap/wrk/nuclei.jsonl", "-silent",
            "-stats", "-sj", "-si", "5",
        ]  # fmt: skip
    return [
        *box, ZAP, "zap-api-scan.py", "-t", f"http://app:8000{scope.get('openapi', '/openapi.json')}", "-f", "openapi",
        "-S", "-I", "-J", "zap.json", "-z", "-silent",
    ]  # fmt: skip


def parse(name: str, text: str) -> list[dict]:
    out = []

    def add(rule, severity, title, url, why, fix="", cwe=""):
        path = urlsplit(url).path or "/"
        path = re.sub(r"/\d+(?=/|$)", "/{id}", path)
        out.append(
            {"rule": rule, "severity": severity, "title": title[:160], "file": path[:300], "line": None,
             "why": why[:600], "fix": fix[:600], "cwe": cwe, "quote": ""}
        )  # fmt: skip

    if name == "nuclei":
        for line in filter(None, text.splitlines()):
            r = json.loads(line)
            info = r["info"]
            severity = info.get("severity", "low")
            if severity not in source_review.RANK:
                continue  # "info" says what the server is, not what is wrong with it
            cwe = ((info.get("classification") or {}).get("cwe-id") or [""])[0].upper()
            add(r["template-id"], severity, info["name"], r.get("matched-at") or r["host"],
                (info.get("description") or info["name"]).strip(), info.get("remediation") or "", cwe)  # fmt: skip
        return out
    for site in json.loads(text).get("site", []):
        for a in site.get("alerts", []):
            severity = RISK.get(a.get("riskcode", "0"))
            if severity is None:
                continue
            uri = (a.get("instances") or [{}])[0].get("uri", site.get("@name", ""))
            cwe = a.get("cweid", "")
            add(a["pluginid"], severity, a["name"], uri, _plain(a.get("desc", "")), _plain(a.get("solution", "")),
                f"CWE-{cwe}" if cwe.isdigit() and cwe != "0" else "")  # fmt: skip
    return out


def _plain(html: str) -> str:
    return " ".join(re.sub(r"<[^>]+>", " ", html).split())


def run(con, repo: str, scan_one, now: float) -> list[str]:
    """Run each scanner through `scan_one(name) -> its report` and keep what it finds. Returns what was not covered."""
    gaps = ["nuclei and ZAP looked signed out only"]
    scan = int(now)
    for name in SCANNERS:
        try:
            found = parse(name, scan_one(name))
        except Exception as e:  # noqa: BLE001 - no image, no templates, a new report format: a gap, never "clean"
            gaps.append(f"{name} did not run: {type(e).__name__}: {e}"[:400])
            continue
        for f in found:
            source_review._save(con, scan, repo, name, f, "open", time.time())
        source_review._close_gone(con, scan, repo, name)
    return gaps


def in_docker(sh, net: str, out: Path, scope: dict, name: str) -> str:
    """One scanner's report as text. Raises when it did not really look at the app."""
    folder = out / f"dast-{name}"
    folder.mkdir(exist_ok=True)
    folder.chmod(0o777)  # the container's user is not ours
    if name == "nuclei" and sh("docker", "volume", "inspect", TEMPLATES, check=False).returncode != 0:
        # Its templates come from the internet, which the campaign's network does not have: fetched once, beforehand.
        sh("docker", "volume", "create", TEMPLATES)
        got = sh(
            "docker", "run", "--rm", "-v", f"{TEMPLATES}:/templates", NUCLEI, "-ut", "-ud", "/templates", check=False
        )
        if got.returncode != 0:
            sh("docker", "volume", "rm", TEMPLATES, check=False)
            raise RuntimeError("its templates could not be downloaded")
    p = sh(*command(name, net, folder, scope), timeout=TIMEOUT_S, check=False)
    if p.returncode != 0:
        raise RuntimeError(f"exit {p.returncode}: {(p.stderr or p.stdout).strip()[-200:]}")
    if name == "nuclei":
        sent = [int(n) for n in re.findall(r'"requests":"?(\d+)', p.stdout + p.stderr)]
        if not sent or max(sent) == 0:
            raise RuntimeError("it sent no requests")
        report = folder / "nuclei.jsonl"
        return report.read_text() if report.exists() else ""  # no file: it looked and matched nothing
    text = (folder / "zap.json").read_text()
    if not json.loads(text).get("site"):
        raise RuntimeError("it reached no page")
    return text
