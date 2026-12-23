"""Security Lab phase 3: read a repo's whole source for security flaws, beside the standard scanners.

  segments   every source file is cut into parts and each part has a reviewer; what nobody read is listed, with why
  review     the reviewer reports a flaw with an exact quote; a quote that is not in the file drops the finding
  argue      one agent makes the case that the flaw is real and another that it is not, neither seeing the other
  judge      a fourth decides from the code and both cases:
             confirmed, rejected or unsure (unsure is kept for a person, never counted as clean)
  scanners   gitleaks (secrets), semgrep (patterns), trivy (dependencies, configuration), in throwaway containers

Code decides what must not depend on a model: coverage, the quote check, severity floors, duplicates and the spend
cap. A scan stopped by the cap goes on where it left off, on the same commit. Nothing is filed without a person.
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
import time
from pathlib import Path

from . import db, projects
from .harness import AgentOutputInvalid, DailyBudgetExceeded, HarnessContext, run_agent
from .retention import redact

SOURCE = {".py", ".js", ".jsx", ".ts", ".tsx", ".go", ".rb", ".java", ".kt", ".php", ".cs", ".rs", ".sql", ".sh"}
SOURCE |= {".html", ".vue", ".svelte", ".tf"}
CONFIG_NAMES = re.compile(r"(^|/)(Dockerfile[^/]*|docker-compose[^/]*\.ya?ml|\.github/workflows/[^/]+\.ya?ml)$")
SKIP_DIRS = {"node_modules", "dist", "build", "vendor", "__pycache__", ".venv"}
SEGMENT_CHARS = 14_000
MAX_FILE_CHARS = 400_000
CONTEXT_CHARS = 30_000
USES_CHARS, USED_BY_CHARS = 8_000, 4_000  # what a reviewer sees of the code around a part

RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}
# A model may rate these higher, never lower.
FLOORS = {
    "CWE-78": "critical", "CWE-94": "critical", "CWE-89": "high", "CWE-287": "high", "CWE-306": "high",
    "CWE-502": "high", "CWE-639": "high", "CWE-798": "high", "CWE-862": "high", "CWE-863": "high",
    "CWE-918": "high", "CWE-22": "high", "CWE-269": "high", "CWE-79": "medium", "CWE-352": "medium",
}  # fmt: skip

# What to look for, chosen by what a part of the code does.
CHECKS = [
    (r"@\w*(router|app|api)\.(get|post|put|patch|delete)|app\.(get|post|use)\(|Route\b",
     "Every route: is the caller signed in, and do they have access to the record they name?"),
    (r"(?i)execute\(|\btext\(|raw\(|SELECT |INSERT |UPDATE ", "Queries: is outside input ever joined into the text?"),
    (r"(?i)password|token|jwt|session|cookie|bcrypt|hashlib", "Sign-in: hashing, expiry, comparison, logout."),
    (r"subprocess|os\.system|exec\(|eval\(|child_process", "Commands: can outside input reach a shell or eval?"),
    (r"open\(|Path\(|send_file|FileResponse|readFile", "Files: can outside input choose the path?"),
    (r"requests\.|httpx\.|fetch\(|urlopen|axios", "Outgoing requests: can outside input choose the address?"),
    (r"dangerouslySetInnerHTML|innerHTML|\|\s*safe|v-html", "Page output: is outside text shown as markup?"),
    (r"pickle|yaml\.load\(|marshal|unserialize", "Loading data: is untrusted data turned into objects?"),
    (r"(?i)model_dump|\*\*\w+|setattr\(|Object\.assign", "Updates: can the caller set a field they should not?"),
    (r"(?i)debug\s*=\s*True|allow_origins|verify\s*=\s*False|USER root", "Settings: unsafe defaults."),
]  # fmt: skip

ROUTE = re.compile(r"^\s*@\w*(?:router|app|api)\.(?:get|post|put|patch|delete)\([^)\n]*", re.M)


# ------------------------------------------------------------------------------------------------ reading the source


def segments(tree: Path) -> tuple[list[dict], list[dict]]:
    """(parts to review, files nobody will read and why). Every tracked file is in exactly one of the two."""
    names = subprocess.run(["git", "ls-files", "-z"], cwd=tree, check=True, capture_output=True, text=True).stdout
    parts, skipped = [], []
    for name in sorted(n for n in names.split("\0") if n):
        path = tree / name
        why = None
        if path.is_symlink():
            why = "a link"  # it could point outside the repo
        elif set(Path(name).parts[:-1]) & SKIP_DIRS:
            why = "generated or third-party"
        elif path.suffix not in SOURCE and not CONFIG_NAMES.search(name):
            why = "not source code"
        else:
            try:
                text = path.read_text()
            except (UnicodeDecodeError, OSError):
                why = "unreadable"
            else:
                if len(text) > MAX_FILE_CHARS:
                    why = "too large"
                elif not text.strip():
                    why = "empty"
        if why:
            skipped.append({"file": name, "why": why})
            continue
        parts += [{"file": name, "start": a, "end": b} for a, b in _cut(text)]
    return parts, skipped


def _cut(text: str) -> list[tuple[int, int]]:
    """1-based line ranges of at most SEGMENT_CHARS, covering every line once."""
    out, start, size = [], 1, 0
    lines = text.splitlines()
    for i, line in enumerate(lines, 1):
        if size and size + len(line) > SEGMENT_CHARS:
            out.append((start, i - 1))
            start, size = i, 0
        size += len(line) + 1
    return [*out, (start, len(lines))]


def _lines(tree: Path, part: dict) -> str:
    return "\n".join((tree / part["file"]).read_text().splitlines()[part["start"] - 1 : part["end"]])


def project_map(tree: Path, parts: list[dict]) -> str:
    """The files and the routes they declare, so a reviewer of one part knows what the rest is."""
    out = []
    for name in sorted({p["file"] for p in parts}):
        routes = [" ".join(m.split()) for m in ROUTE.findall((tree / name).read_text())]
        out.append(name + ("".join(f"\n  {r})" for r in routes[:30])))
    return "\n".join(out)[:12_000]


PY_IMPORT = re.compile(r"^[ \t]*(?:from\s+([.\w]+)\s+)?import\s+(\([^)]*\)|[^\n#]+)", re.M)
JS_IMPORT = re.compile(r"""(?:from|require\(|import)\s*['"](\.[^'"]+)['"]""")


def imports(tree: Path, name: str, files: set[str]) -> list[str]:
    """The project files `name` imports, nearest mention first."""
    text = (tree / name).read_text(errors="replace")
    found: list[str] = []
    if name.endswith(".py"):
        for a, names in PY_IMPORT.findall(text):
            base = a.strip(".").replace(".", "/")
            parts = [n.split(" as ")[0].strip(" ()\n\t").replace(".", "/") for n in names.split(",")]
            for w in filter(None, [base, *(f"{base}/{n}".strip("/") for n in parts if n)]):
                found += [f for f in files if f.endswith((f"/{w}.py", f"/{w}/__init__.py")) or f == f"{w}.py"]
    for rel in JS_IMPORT.findall(text):
        base = (tree / name).parent.joinpath(rel).resolve()
        found += [f for f in files if (p := (tree / f).resolve()) == base or p.with_suffix("") == base]
    return [f for f in dict.fromkeys(found) if f != name]


DEFINED = re.compile(r"^(?:export\s+)?(?:async\s+)?(?:def|class|function|const)\s+(\w+)", re.M)


def surroundings(tree: Path, name: str, code: str, files: set[str], importers: dict[str, list[str]]) -> dict:
    """What a reviewer needs to judge a part that is not in it: the files it imports, and the lines that call it."""
    uses, left = {}, USES_CHARS
    for f in imports(tree, name, files):
        body = (tree / f).read_text()
        if len(body) <= left:
            uses[f] = body
            left -= len(body)
    names = DEFINED.findall(code)
    used_by, left = {}, USED_BY_CHARS
    if names:
        call = re.compile(r"\b(?:" + "|".join(map(re.escape, dict.fromkeys(names))) + r")\b")
        for f in importers.get(name, []):
            lines = (tree / f).read_text().splitlines()
            near = sorted({k for i, ln in enumerate(lines) if call.search(ln) for k in range(max(0, i - 3), i + 3)})
            text = "\n".join(f"{k + 1}: {lines[k]}" for k in near if k < len(lines))[: min(left, 1500)]
            if text:
                used_by[f] = text
                left -= len(text)
            if left <= 0:
                break
    return {k: v for k, v in (("uses", uses), ("used_by", used_by)) if v}


def related(tree: Path, name: str, files: set[str]) -> dict[str, str]:
    """The project files `name` imports, as far as they fit: where a missing check may really be."""
    out, left = {}, CONTEXT_CHARS
    for f in imports(tree, name, files):
        body = (tree / f).read_text()
        if len(body) <= left:
            out[f] = body
            left -= len(body)
    return out


def find_quote(text: str, quote: str) -> int | None:
    """The line where `quote` really is, ignoring only how it is spaced; None when it is not in the file."""
    want = [" ".join(ln.split()) for ln in quote.strip().splitlines() if ln.strip()]
    if not want or sum(map(len, want)) < 8:
        return None  # too little to identify anything
    have = [(i, " ".join(ln.split())) for i, ln in enumerate(text.splitlines(), 1) if ln.strip()]
    for k in range(len(have) - len(want) + 1):
        if all(w in have[k + j][1] for j, w in enumerate(want)):
            return have[k][0]
    return None


def floor(severity: str, cwe: str) -> str:
    least = FLOORS.get(cwe.upper(), "low")
    return severity if RANK[severity] >= RANK[least] else least


def fingerprint(repo: str, source: str, file: str, rule: str, quote: str) -> str:
    """The same flaw across scans: not the line, which moves when code above it changes."""
    return hashlib.sha256("\0".join([repo, source, file, rule, " ".join(quote.split())]).encode()).hexdigest()[:20]


# ---------------------------------------------------------------------------------------------------------- scanners

IMAGES = {
    "gitleaks": "zricethezav/gitleaks:v8.30.1",
    "semgrep": "semgrep/semgrep:1.140.0",
    "trivy": "aquasec/trivy:0.67.2",
}
COMMANDS = {
    "gitleaks": ["dir", "/src", "--redact=100", "--no-banner", "--exit-code=0", "-f=json", "-r=/out/gitleaks.json"],
    "semgrep": ["semgrep", "scan", "--config=p/default", "--metrics=off", "--json", "-o", "/out/semgrep.json", "/src"],
    "trivy": ["fs", "--scanners=vuln,misconfig", "--cache-dir=/tmp/trivy", "-f=json", "-o=/out/trivy.json", "/src"],
}  # fmt: skip


def export_tree(tree: Path, to: Path) -> None:
    """The tracked files alone. A linked worktree's .git points outside the container, and semgrep, not able to
    follow it, reads nothing and reports a clean result."""
    subprocess.run(["git", "checkout-index", "-a", f"--prefix={to}/"], cwd=tree, check=True, capture_output=True)


def docker_scan(name: str, tree: Path, out: Path) -> dict | list:
    """Run one scanner on a read-only mount. It has network access (rules and advisories are downloaded), so it gets
    the source and nothing else: no credentials and no host paths."""
    p = subprocess.run(
        ["docker", "run", "--rm", "--cap-drop=ALL", "--security-opt=no-new-privileges", "--memory=3g", "--cpus=2",
         "-v", f"{tree}:/src:ro", "-v", f"{out}:/out", IMAGES[name], *COMMANDS[name]],
        capture_output=True, text=True, timeout=900,
    )  # fmt: skip
    report = out / f"{name}.json"
    if not report.exists():
        raise RuntimeError(f"no report (exit {p.returncode}): {(p.stderr or p.stdout).strip()[-300:]}")
    if p.returncode != 0:
        raise RuntimeError(f"exit {p.returncode}: {(p.stderr or p.stdout).strip()[-300:]}")
    return json.loads(report.read_text() or "null") or {}


def _rel(path: str) -> str:
    return path.removeprefix("/src/").removeprefix("/")


def parse(name: str, data) -> list[dict]:
    """A scanner's report as findings. A secret's value is never kept."""
    out: list[dict] = []

    def add(rule, severity, title, file, line, why, fix="", cwe="", quote=""):
        out.append(
            {"rule": rule, "severity": severity, "title": title[:160], "file": _rel(file), "line": line or None,
             "why": why[:600], "fix": fix[:600], "cwe": cwe, "quote": quote[:600]}
        )  # fmt: skip

    if name == "gitleaks":
        for r in data or []:
            what = r.get("Description") or r["RuleID"]
            add(r["RuleID"], "high", f"A secret may be in the code: {r['RuleID']}", r["File"], r.get("StartLine"),
                what, "Revoke it, then load it from the environment.", "CWE-798",
                f"line {r.get('StartLine')}")  # fmt: skip
    elif name == "semgrep":
        level = {"CRITICAL": "critical", "ERROR": "high", "HIGH": "high", "WARNING": "medium", "MEDIUM": "medium"}
        for r in data.get("results", []):
            x, meta = r["extra"], r["extra"].get("metadata", {})
            cwe = meta.get("cwe") or ""
            cwe = re.search(r"CWE-\d+", cwe if isinstance(cwe, str) else " ".join(cwe))
            title = r["check_id"].rsplit(".", 1)[-1].replace("-", " ")
            add(r["check_id"], level.get(x.get("severity", ""), "low"), title, r["path"],
                r["start"]["line"], x.get("message", ""), x.get("fix", ""), cwe[0] if cwe else "")  # fmt: skip
    elif name == "trivy":
        for res in data.get("Results") or []:
            for v in res.get("Vulnerabilities") or []:
                pkg = f"{v['PkgName']} {v.get('InstalledVersion', '')}".strip()
                fix = f"Update to {v['FixedVersion']}." if v.get("FixedVersion") else "No fixed version yet."
                add(v["VulnerabilityID"], _sev(v), f"{pkg}: {v['VulnerabilityID']}", res["Target"], None,
                    v.get("Title") or v.get("Description", ""), fix, (v.get("CweIDs") or [""])[0],
                    v["PkgName"])  # fmt: skip
            for m in res.get("Misconfigurations") or []:
                line = (m.get("CauseMetadata") or {}).get("StartLine")
                add(m["ID"], _sev(m), m["Title"], res["Target"], line, m.get("Message", ""), m.get("Resolution", ""))
    return out


def _sev(row: dict) -> str:
    s = str(row.get("Severity", "")).lower()
    return s if s in RANK else "low"


def scanner_errors(name: str, data) -> str:
    """Semgrep can finish and still not have read a file, or any file: that is a gap, not a clean result."""
    if name != "semgrep":
        return ""
    if not data.get("paths", {}).get("scanned"):
        return "it read no files"
    bad = [e for e in data.get("errors", []) if e.get("level") == "error"]
    return f"{len(bad)} parts of the code could not be scanned" if bad else ""


# ---------------------------------------------------------------------------------------------------------- the scan


def _save(con, scan: int, repo: str, source: str, f: dict, status: str, now: float) -> int | None:
    """Store a finding once per flaw. One a person dismissed or filed keeps that decision. Returns a new row's id."""
    fp = fingerprint(repo, source, f["file"], f.get("rule") or f["cwe"] or f["title"], f.get("quote", ""))
    old = con.execute("SELECT id, status FROM source_findings WHERE fp = ?", (fp,)).fetchone()
    if old:
        # A person's decision stands; an earlier verdict of the judge does not outlive a new one.
        back = "status = CASE WHEN status IN ('gone', 'unsure', 'rejected') THEN ? ELSE status END"
        con.execute(
            f"UPDATE source_findings SET last_scan = ?, line = ?, severity = ?, {back} WHERE id = ?",
            (scan, f.get("line"), f["severity"], status, old["id"]),
        )
        return None
    return con.execute(
        "INSERT INTO source_findings (fp, repo, source, first_scan, last_scan, severity, cwe, title, file, line, quote,"
        " why, fix, status, note, found_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (fp, repo, source, scan, scan, f["severity"], f["cwe"], f["title"], f["file"], f.get("line"),
         redact(f.get("quote", "")), f["why"], f.get("fix", ""), status, f.get("note", ""), now),
    ).lastrowid  # fmt: skip


def _close_read(con, scan: int, repo: str) -> None:
    """After a review with gaps: only a file it read to the end can lose a finding it no longer reports."""
    con.execute(
        "UPDATE source_findings SET status = 'gone' WHERE repo = ? AND source = 'review' AND last_scan < ?"
        " AND status IN ('open', 'unsure') AND file IN"
        " (SELECT file FROM source_parts WHERE scan = ? GROUP BY file HAVING sum(status != 'read') = 0)",
        (repo, scan, scan),
    )


def _close_gone(con, scan: int, repo: str, source: str) -> int:
    """After a source ran in full: what it no longer reports is gone."""
    return con.execute(
        "UPDATE source_findings SET status = 'gone' WHERE repo = ? AND source = ? AND last_scan < ?"
        " AND status IN ('open', 'unsure')",
        (repo, source, scan),
    ).rowcount


def _start(con, repo: str, sha: str, now: float) -> tuple[int, bool]:
    """A review of the same commit that paused, or left parts unread, goes on; anything else starts new."""
    row = con.execute("SELECT * FROM source_scans WHERE repo = ? ORDER BY id DESC LIMIT 1", (repo,)).fetchone()
    if row and row["sha"] == sha and row["status"] in ("paused", "done"):
        again = con.execute(
            "UPDATE source_parts SET status = 'todo' WHERE scan = ? AND status = 'failed'", (row["id"],)
        )
        if row["status"] == "done" and not again.rowcount:
            row = None
    else:
        row = None
    if row:
        con.execute("UPDATE source_scans SET status = 'running' WHERE id = ?", (row["id"],))
        return row["id"], True
    cur = con.execute(
        "INSERT INTO source_scans (repo, sha, status, started_at) VALUES (?, ?, 'running', ?)", (repo, sha, now)
    )
    return cur.lastrowid, False


def scan(
    ctx: HarnessContext,
    repo: str,
    tree: Path,
    *,
    review: bool = True,
    scanners: tuple[str, ...] = tuple(IMAGES),
    max_usd: float = 5.0,
    run_scanner=docker_scan,
    only: set[str] | None = None,
) -> dict:
    """Scan the code in `tree`. Never raises for a scanner or a model reply that failed: that is a gap in the result."""
    con = ctx.con
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tree, check=True, capture_output=True, text=True)
    sid, resumed = _start(con, repo, sha.stdout.strip(), time.time())
    gaps: list[str] = []
    try:
        with tempfile.TemporaryDirectory() as d:
            if scanners:
                export_tree(tree, Path(d))
            for name in scanners:
                gaps += _scanner(con, sid, repo, Path(d), name, run_scanner)
        done = _review(ctx, sid, repo, tree, max_usd, gaps, only) if review else True
    except BaseException as e:
        con.execute(
            "UPDATE source_scans SET status = 'failed', ended_at = ?, gaps_json = ? WHERE id = ?",
            (time.time(), json.dumps([*gaps, f"{type(e).__name__}: {e}"[:300]]), sid),
        )
        raise
    if not review:
        gaps.append("the source review was not run")
    gaps += [f"{n} was not run" for n in IMAGES if n not in scanners]
    con.execute(
        "UPDATE source_scans SET status = ?, ended_at = ?, gaps_json = ? WHERE id = ?",
        ("done" if done else "paused", time.time(), json.dumps(gaps), sid),
    )
    res = {**summary(con, repo), "resumed": resumed}
    db.event(con, None, "source_scan", time.time(), repo=repo, scan=sid, status=res["status"], gaps=len(gaps))
    return res


def _scanner(con, sid: int, repo: str, tree: Path, name: str, run_scanner) -> list[str]:
    try:
        with tempfile.TemporaryDirectory() as d:
            Path(d).chmod(0o777)  # the container's user is not ours
            data = run_scanner(name, tree, Path(d))
        found, missed = parse(name, data), scanner_errors(name, data)
    except Exception as e:  # noqa: BLE001 - no image, no network, a new report format: a gap, never "clean"
        return [f"{name} did not run: {type(e).__name__}: {e}"[:400]]
    for f in found:
        if name == "semgrep" and f["line"]:  # two hits of one rule in a file are two findings
            f["quote"] = _line_id(tree, f["file"], f["line"])
        _save(con, sid, repo, name, f, "open", time.time())
    if missed:
        return [f"{name}: {missed}"]
    _close_gone(con, sid, repo, name)
    return []


def _line_id(tree: Path, name: str, line: int) -> str:
    """Tells one line from another without keeping it: the line may hold a secret."""
    try:
        text = (tree / name).read_text().splitlines()[line - 1].strip()
        return "line " + hashlib.sha256(text.encode()).hexdigest()[:12]
    except (OSError, IndexError, UnicodeDecodeError):
        return f"line {line}"


def _spent(con, sid: int) -> float:
    return db.spent_usd(con, _key(sid))


def _key(sid: int) -> str:
    return f"scan-{sid}"  # the run store's key for this scan's agent calls


def _review(
    ctx: HarnessContext, sid: int, repo: str, tree: Path, max_usd: float, gaps: list[str], only: set[str] | None = None
) -> bool:
    """Review every part not read yet. False when the spend cap or the daily budget stopped it first."""
    con = ctx.con
    parts, skipped = segments(tree)
    if only is not None:
        parts = [p for p in parts if p["file"] in only]
    con.execute(
        "UPDATE source_scans SET skipped_json = ?, parts = ? WHERE id = ?", (json.dumps(skipped), len(parts), sid)
    )
    for p in parts:
        con.execute(
            "INSERT OR IGNORE INTO source_parts (scan, file, start, end) VALUES (?, ?, ?, ?)",
            (sid, p["file"], p["start"], p["end"]),
        )
    if only is None:
        overview, files = project_map(tree, parts), {p["file"] for p in parts}
    else:
        every = segments(tree)[0]
        overview, files = project_map(tree, every), {p["file"] for p in every}
    importers: dict[str, list[str]] = {}
    for name in sorted(files):
        for used in imports(tree, name, files):
            importers.setdefault(used, []).append(name)
    todo = con.execute("SELECT * FROM source_parts WHERE scan = ? AND status = 'todo' ORDER BY file, start", (sid,))
    for row in todo.fetchall():
        if _spent(con, sid) >= max_usd:
            gaps.append(f"stopped at the ${max_usd:g} cap: run the scan again to go on")
            return False
        try:
            _review_part(ctx, sid, repo, tree, dict(row), overview, files, importers)
            status, why = "read", ""
        except DailyBudgetExceeded:
            gaps.append("stopped at the daily budget: run the scan again to go on")
            return False
        except AgentOutputInvalid as e:
            status, why = "failed", str(e)[:300]
        con.execute("UPDATE source_parts SET status = ?, why = ? WHERE id = ?", (status, why, row["id"]))
    failed = con.execute("SELECT count(*) FROM source_parts WHERE scan = ? AND status = 'failed'", (sid,)).fetchone()[0]
    if failed:
        gaps.append(
            f"{failed} parts of the source were not reviewed: the model declined, or its answer could not be used."
            " Scan again to retry"
        )
        if only is None:
            _close_read(con, sid, repo)
    elif only is None:  # a review of some files says nothing about the others
        _close_gone(con, sid, repo, "review")
    return True


def _review_part(ctx, sid: int, repo: str, tree: Path, part: dict, overview: str, files: set[str], importers) -> None:
    con, code = ctx.con, _lines(tree, part)

    def ask(role: str, inputs: dict):
        return run_agent(ctx, ticket=_key(sid), role=role, stage=role, inputs=inputs, budgeted=False)[0]

    checks = [q for rx, q in CHECKS if re.search(rx, code)]
    # A part that raises no question is read alone: the code around it would only cost money.
    around = surroundings(tree, part["file"], code, files, importers) if checks else {}
    report = ask(
        "source-review",
        {
            "project": overview,
            "part": f"{part['file']} lines {part['start']} to {part['end']}",
            "checks": checks,
            "files": {part["file"]: code},
            **around,
        },
    )
    text = (tree / part["file"]).read_text()
    for f in report.findings:
        line = find_quote(text, f.quote)
        if line is None:
            db.event(con, None, "source_quote_missing", time.time(), scan=sid, file=part["file"], title=f.title)
            continue
        found = {**f.model_dump(), "file": part["file"], "line": line, "severity": floor(f.severity, f.cwe)}
        if _known(con, sid, repo, found):
            continue
        case = {"finding": found, "files": {part["file"]: _around(text, line), **related(tree, part["file"], files)}}
        try:
            real = ask("source-advocate", case)
            defence = ask("source-defend", case)
            verdict = ask("source-judge", {**case, "case_for": real.case, "defence": defence.case})
        except AgentOutputInvalid:  # reported but not judged: a person decides, it is never dropped
            found["note"], status = "Not judged: the model's answer could not be used.", "unsure"
        else:
            found["note"] = verdict.reason
            status = {"confirmed": "open", "unsure": "unsure", "rejected": "rejected"}[verdict.verdict]
        _save(con, sid, repo, "review", found, status, time.time())


def _around(text: str, line: int) -> str:
    """The file, or for a long one the part around the finding."""
    if len(text) <= CONTEXT_CHARS:
        return text
    lines = text.splitlines()
    return "\n".join(lines[max(0, line - 250) : line + 250])[:CONTEXT_CHARS]


def _known(con, sid: int, repo: str, f: dict) -> bool:
    """The same flaw already judged: in this scan (same weakness within a few lines), or decided in an earlier one."""
    near = con.execute(
        "SELECT 1 FROM source_findings WHERE last_scan = ? AND source = 'review' AND file = ? AND cwe = ?"
        " AND abs(line - ?) <= 5",
        (sid, f["file"], f["cwe"], f["line"]),
    ).fetchone()
    if near:
        return True
    fp = fingerprint(repo, "review", f["file"], f["cwe"] or f["title"], f["quote"])
    decided = con.execute(
        "SELECT id FROM source_findings WHERE fp = ? AND status IN ('open', 'filed', 'dismissed')", (fp,)
    ).fetchone()
    if decided:
        con.execute("UPDATE source_findings SET last_scan = ?, line = ? WHERE id = ?", (sid, f["line"], decided["id"]))
    return bool(decided)


# ------------------------------------------------------------------------------------------------ results and actions


def summary(con, repo: str) -> dict:
    """The last scan of a repo: what was found, and what was not looked at."""
    s = con.execute("SELECT * FROM source_scans WHERE repo = ? ORDER BY id DESC LIMIT 1", (repo,)).fetchone()
    if s is None:
        return {"repo": repo, "status": "never scanned"}
    done = con.execute("SELECT count(*) FROM source_parts WHERE scan = ? AND status = 'read'", (s["id"],))
    counts = con.execute(
        "SELECT severity, count(*) FROM source_findings WHERE repo = ? AND status IN ('open', 'filed') GROUP BY 1",
        (repo,),
    )
    unsure = con.execute("SELECT count(*) FROM source_findings WHERE repo = ? AND status = 'unsure'", (repo,))
    return {
        "repo": repo,
        "scan": s["id"],
        "commit": s["sha"][:12],
        "status": s["status"],
        "started_at": s["started_at"],
        "parts_read": done.fetchone()[0],
        "parts": s["parts"],
        "files_not_read": len(json.loads(s["skipped_json"])),
        "gaps": json.loads(s["gaps_json"]),
        "open": {sev: n for sev, n in sorted(counts.fetchall(), key=lambda r: -RANK[r[0]])},
        "unsure": unsure.fetchone()[0],
        "cost_usd": round(_spent(con, s["id"]), 4),
    }


def findings(con, repo: str | None = None, status: tuple[str, ...] = ("open", "filed", "unsure")) -> list[dict]:
    marks = ",".join("?" * len(status))
    rows = con.execute(
        f"SELECT * FROM source_findings WHERE status IN ({marks}) AND (? IS NULL OR repo = ?)", (*status, repo, repo)
    )
    out = _merged([dict(r) for r in rows])
    return sorted(out, key=lambda r: (-RANK[r["severity"]], r["file"], r["line"] or 0))


def _same(a: dict, b: dict) -> bool:
    """One flaw reported by two tools: the same weakness, in the same file, within a few lines."""
    return bool(
        a["source"] != b["source"]
        and (a["repo"], a["file"], a["cwe"]) == (b["repo"], b["file"], b["cwe"])
        and a["cwe"]
        and a["line"]
        and b["line"]
        and abs(a["line"] - b["line"]) <= 5
    )


def _merged(rows: list[dict]) -> list[dict]:
    """Each flaw once. The tools' own rows stay in the database, so one that stops reporting it closes only its own.
    A filed one leads, because it has the ticket; then the review, which explains more; then the more severe."""

    def lead(r: dict) -> tuple:
        return r["status"] != "filed", r["source"] != "review", -RANK[r["severity"]], r["id"]

    left, out = sorted(rows, key=lead), []
    while left:
        first = left.pop(0)
        twins: dict[str, dict] = {}  # from each other tool, its nearest report
        for r in left:
            if _same(first, r):
                best = twins.get(r["source"])
                if best is None or abs(r["line"] - first["line"]) < abs(best["line"] - first["line"]):
                    twins[r["source"]] = r
        taken = {r["id"] for r in twins.values()}
        left = [r for r in left if r["id"] not in taken]
        worst = max([first, *twins.values()], key=lambda r: RANK[r["severity"]])["severity"]
        out.append({**first, "severity": worst, "twins": sorted(taken), "also": sorted(twins)})
    return out


def _group(con, fid: int) -> list[int]:
    """A finding and the other tools' reports of the same flaw: a decision on one is a decision on all."""
    for r in findings(con, _get(con, fid)["repo"]):
        if fid in (r["id"], *r["twins"]):
            return [r["id"], *r["twins"]]
    return [fid]


def _get(con, fid: int):
    row = con.execute("SELECT * FROM source_findings WHERE id = ?", (fid,)).fetchone()
    if row is None:
        raise KeyError(f"no source finding {fid}")
    return row


def dismiss(con, fid: int, reason: str, by: str) -> None:
    if len(reason.strip()) < 5:
        raise ValueError("say why: the reason is kept with the finding")
    row = _get(con, fid)
    if row["status"] == "filed":
        raise ValueError(f"finding {fid} is ticket {row['ticket']}: close it there")
    for i in _group(con, fid):
        con.execute(
            "UPDATE source_findings SET status = 'dismissed', note = ? WHERE id = ? AND status != 'filed'",
            (reason.strip(), i),
        )
    db.event(con, None, "source_dismissed", time.time(), finding=fid, by=by, reason=reason.strip())


def mark_fixed(con, fid: int, reason: str, by: str) -> None:
    """A person says the flaw was real and is fixed. Not a dismissal: that would count it as a false alarm. A later
    scan that reports it opens it again."""
    if len(reason.strip()) < 5:
        raise ValueError("say what fixed it: the reason is kept with the finding")
    row = _get(con, fid)
    if row["status"] not in ("open", "unsure"):
        raise ValueError(f"finding {fid} is {row['status']}")
    for i in _group(con, fid):
        con.execute("UPDATE source_findings SET status = 'gone', note = ? WHERE id = ?", (reason.strip(), i))
    db.event(con, None, "source_marked_fixed", time.time(), finding=fid, by=by, reason=reason.strip())


def file_ticket(f, con, tracker, fid: int, access: projects.Access | None = None) -> str:
    """Make a finding a ticket for the line, in a project that uses its repo and where `access` may file one (None:
    anywhere). Refused on a public issue repo: the flaw is not fixed yet."""
    row = _get(con, fid)
    if row["status"] not in ("open", "unsure"):
        raise ValueError(f"finding {fid} is {row['status']}")
    access, group = access or projects.Access(everything=True), _group(con, fid)
    project = projects.tracker_key_for(con, access, row["repo"])
    if project is None:  # never another project's tracker: that would show the flaw to the wrong people
        raise ValueError(f"no project of yours that uses {row['repo']} has a ticket key. An admin can add one.")
    public = getattr(tracker, "public", None)
    if public and public(project):
        raise ValueError("the issue repo is public: report this one privately")
    where = f"{row['file']}:{row['line']}" if row["line"] else row["file"]
    body = f"{row['why']}\n\nWhere: {where}\nWeakness: {row['cwe'] or 'not classified'}\nFound by: {row['source']}"
    body += f"\n\nSuggested fix: {row['fix']}" if row["fix"] else ""
    title = f"[{row['severity'].capitalize()}] {row['title']}"
    issue = tracker.create(project, title, body, "redteam", "Bug", assignee=tracker.bot, priority=row["severity"])
    db.set_control(con, f"repo:{issue.key}", row["repo"])  # intake: this repo, not the project's first one
    for i in group:
        con.execute("UPDATE source_findings SET status = 'filed', ticket = ? WHERE id = ?", (issue.key, i))
    db.event(con, issue.key, "source_filed", time.time(), finding=fid)
    return issue.key


def failing(rows: list[dict], at: str) -> list[dict]:
    """The findings at or over a severity, for a CI job's exit code. An unsure one counts: nobody cleared it."""
    return [r for r in rows if RANK[r["severity"]] >= RANK[at]]


def export(rows: list[dict], fmt: str) -> str:
    if fmt == "json":
        keep = ("id", "source", "severity", "cwe", "title", "file", "line", "why", "fix", "status", "ticket", "note")
        return json.dumps([{k: r[k] for k in keep} for r in rows], indent=2)
    if fmt == "sarif":
        return json.dumps(_sarif(rows), indent=2)
    out = ["# Source security findings", "", f"{len(rows)} findings."]
    for r in rows:
        where = f"{r['file']}:{r['line']}" if r["line"] else r["file"]
        about = f"`{where}` · {r['cwe'] or 'no CWE'} · {r['source']} · {r['status']}"
        out += ["", f"## {r['severity'].capitalize()}: {r['title']}", "", about, "", r["why"]]
        out += ["", f"Fix: {r['fix']}"] if r["fix"] else []
    return "\n".join(out) + "\n"


def _sarif(rows: list[dict]) -> dict:
    """SARIF 2.1.0, as GitHub code scanning reads it."""
    level = {"critical": "error", "high": "error", "medium": "warning", "low": "note"}
    score = {"critical": "9.5", "high": "8.0", "medium": "5.5", "low": "2.0"}
    rules, results = {}, []
    for r in rows:
        rule = f"{r['source']}/{r['cwe'] or 'unclassified'}/{r['severity']}"
        rules[rule] = {
            "id": rule,
            "shortDescription": {"text": f"{r['cwe'] or 'Unclassified weakness'} ({r['source']})"},
            "properties": {"security-severity": score[r["severity"]], "tags": ["security"]},
        }
        place = {"artifactLocation": {"uri": r["file"]}, "region": {"startLine": r["line"] or 1}}
        results.append(
            {
                "ruleId": rule,
                "level": level[r["severity"]],
                "message": {"text": f"{r['title']}. {r['why']}"},
                "locations": [{"physicalLocation": place}],
                "partialFingerprints": {"factory/v1": r["fp"]},
            }
        )
    tool = {"driver": {"name": "Software Factory", "rules": list(rules.values())}}
    return {
        "$schema": "https://json.schemastore.org/sarif-2.1.0.json",
        "version": "2.1.0",
        "runs": [{"tool": tool, "results": results}],
    }
