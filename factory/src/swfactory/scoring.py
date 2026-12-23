"""Online evals (layer 04, Fig 7): after a run, each scorer in scorers/*.yaml grades it.

    results = score_ticket(ctx, tracker, "FACT-2")              # all scorers
    results = score_ticket(ctx, tracker, "FACT-2", only=["verbosity"])

1. Condense: the run is rebuilt from the run store (transitions, comments, spec, plan, verify, diff, review) into a
   small JSON, about 10x smaller than the raw transcripts, saved as runs/<ticket>/condensed.json. Code, no tokens.
2. Code checks: every scorer has deterministic checks in this file that return a score, findings and evidence,
   or None when the scorer does not apply to this run (e.g. no tests were added).
3. Judge: `llm` and `hybrid` scorers also ask the `scorer` agent (Haiku) to grade the condensed run against the
   scorer's rubric. A hybrid score is min(code, judge).
4. Store: one row per (ticket, scorer) in `scores` (latest), every grading in `score_log`, with its own cost. The
   judge's spend is in the run store under agent `scorer` and never counts against the ticket's budget.
"""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from . import brevity, db
from .config import Factory, ScorerSpec
from .harness import HarnessContext, run_agent
from .schemas import Judgement
from .tracker.base import Tracker

MAX_QUESTION_WORDS = 25
MAX_COMMENT_LINES = 20
FILLER = [
    r"\bgreat question\b",
    r"\bi hope (this|that) helps\b",
    r"\bplease note that\b",
    r"\bas an ai\b",
    r"\bfeel free to\b",
    r"\bhappy to help\b",
    r"\bi would (love|like) to\b",
    r"\bi'?d (love|like) to\b",
    r"\bit is (important|worth) (to note|noting)\b",
    r"\bthank you so much\b",
    r"\bjust wanted to\b",
    r"\bin order to better understand\b",
]
TEST_FILE = re.compile(r"(^|/)(tests?/|test_[^/]+\.py$|[^/]+_test\.py$|[^/]+\.(test|spec)\.[jt]sx?$)")


@dataclass
class CodeResult:
    score: float
    findings: list[str] = field(default_factory=list)
    detail: dict = field(default_factory=dict)


@dataclass
class Run:
    """Everything a scorer may look at, read once from the run store."""

    f: Factory
    key: str
    row: sqlite3.Row
    flags: dict
    transitions: list[dict]
    comments: list[dict]  # {author, body, bot}
    spec: dict | None
    plan: dict | None
    verify: dict | None
    diff: str
    patterns: str
    events: dict[str, list[dict]]
    predictions: list[dict]


def _strip_mention(body: str) -> str:
    return re.sub(r"^@\S+\s+", "", body)


def load_run(f: Factory, con: sqlite3.Connection, tracker: Tracker, key: str) -> Run:
    row = con.execute("SELECT * FROM tickets WHERE key = ?", (key,)).fetchone()
    if row is None:
        raise KeyError(f"no ticket {key}")
    runs = f.path(f.spec.paths.runs) / key
    diff = (runs / "diff.patch").read_text(errors="replace") if (runs / "diff.patch").exists() else ""
    patterns = ""
    dev_inputs = sorted((runs / "dev").glob("*/input.json"), key=lambda p: int(p.parent.name)) if runs.exists() else []
    if dev_inputs:
        patterns = json.loads(dev_inputs[-1].read_text()).get("patterns", "")
    try:
        comments = [{"author": c.author, "body": c.body, "bot": c.author == tracker.bot} for c in tracker.comments(key)]
    except Exception:  # the tracker can be offline; scorers that need comments then report n/a
        comments = []
    events: dict[str, list[dict]] = {}
    for r in con.execute("SELECT kind, detail, at FROM events WHERE ticket = ? ORDER BY id", (key,)):
        events.setdefault(r["kind"], []).append({**json.loads(r["detail"]), "at": r["at"]})
    flags = json.loads(row["flags_json"] or "{}")
    return Run(
        f=f,
        key=key,
        row=row,
        flags=flags,
        transitions=[
            dict(r)
            for r in con.execute(
                "SELECT from_state, to_state, why, at FROM transitions WHERE ticket = ? ORDER BY id", (key,)
            )
        ],
        comments=comments,
        spec=json.loads(row["spec_json"]) if row["spec_json"] else None,
        plan=json.loads(row["plan_json"]) if row["plan_json"] else None,
        verify=flags.get("verify"),
        diff=diff,
        patterns=patterns,
        events=events,
        predictions=[dict(r) for r in con.execute("SELECT * FROM predictions WHERE ticket = ? ORDER BY id", (key,))],
    )


def condense(run: Run) -> dict:
    """The small view of a run that judges read (Fig 7 'Condense'), with the size saving recorded."""
    v = run.verify or {}
    data = {
        "ticket": {
            "key": run.key,
            "title": run.row["title"],
            "type": run.row["issue_type"],
            "creator": run.row["creator"],
        },
        "state": run.row["state"],
        "work_type": run.row["work_type"],
        "clarify_level": run.flags.get("clarify_level"),
        "path": [f"{t['from_state'] or '·'} -> {t['to_state']} ({t['why']})" for t in run.transitions],
        "comments": [{"by": "factory" if c["bot"] else c["author"], "text": c["body"][:500]} for c in run.comments],
        "spec": run.spec,
        "plan": {
            "subtasks": [
                {"owner": s["owner"], "title": s["title"], "files": s.get("files", [])}
                for s in (run.plan or {}).get("subtasks", [])
            ],
            "pattern_breaks": (run.plan or {}).get("pattern_breaks", []),
        }
        if run.plan
        else None,
        "verify": {k: v.get(k) for k in ("suites", "criteria", "missing_tests", "changed_files")} if v else None,
        "diff": run.diff[:6000],
        "review_comments": run.flags.get("review_comments", []),
        "rework_loops": run.flags.get("rework", 0),
    }
    out_dir = run.f.path(run.f.spec.paths.runs) / run.key
    raw = (
        sum(p.stat().st_size for p in out_dir.glob("*/*/transcript.jsonl") if p.parent.parent.name != "scorer")
        if out_dir.exists()
        else 0
    )
    text = json.dumps(data, default=str)
    data["_size"] = {"raw_transcript_chars": raw, "condensed_chars": len(text)}
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "condensed.json").write_text(json.dumps(data, indent=2, default=str))
    return data


# ---------------------------------------------------------------------------------------------------- code checks


def check_stage_compliance(run: Run) -> CodeResult | None:
    bp = run.f.blueprint
    pol = bp.policies
    findings = []
    for t in run.transitions:
        src, dst = t["from_state"], t["to_state"]
        if src is None:
            if dst != bp.start:
                findings.append(f"started in '{dst}', not '{bp.start}'")
            continue
        if not bp.allowed(src, dst):
            findings.append(f"undeclared transition {src} -> {dst}")
    for e in run.events.get("illegal_transition", []):
        findings.append(f"attempted undeclared transition {e.get('src')} -> {e.get('dst')}")
    if run.row["round"] > pol.clarify.max_rounds:
        findings.append(f"{run.row['round']} question rounds (limit {pol.clarify.max_rounds})")
    per_round: dict[int, int] = {}
    for p in run.predictions:
        per_round[p["round"]] = per_round.get(p["round"], 0) + 1
    for r, n in per_round.items():
        if n > pol.clarify.max_questions:
            findings.append(f"round {r} asked {n} questions (limit {pol.clarify.max_questions})")
    if run.flags.get("rework", 0) > pol.rework["max_loops"]:
        findings.append(f"{run.flags['rework']} rework loops (limit {pol.rework['max_loops']})")
    return CodeResult(max(0.0, 1.0 - 0.25 * len(findings)), findings)


def _question_lines(body: str) -> list[str]:
    return [m.group(1) for m in re.finditer(r"^\d+\.\s+(.+)$", body, re.M)]


def check_verbosity(run: Run) -> CodeResult | None:
    return verbosity_of([_strip_mention(c["body"]) for c in run.comments if c["bot"]])


def verbosity_of(posted: list[str]) -> CodeResult | None:
    """The Verbosity code checks on a list of posted comments (also used by benchmark replays of clarify)."""
    if not posted:
        return None
    failed, findings = 0, []
    for i, body in enumerate(posted, 1):
        problems = []
        lines = body.splitlines()
        if len(lines) > MAX_COMMENT_LINES:
            problems.append(f"{len(lines)} lines (limit {MAX_COMMENT_LINES})")
        for pat in FILLER:
            m = re.search(pat, body, re.I)
            if m:
                problems.append(f"filler '{m.group(0)}'")
        if lines and lines[0].startswith(("A few questions", "Thanks. A follow-up")):
            for n, q in enumerate(_question_lines(body), 1):
                words = len(q.split())
                if q.endswith("…"):
                    problems.append(f"question {n} was cut at {brevity.MAX_QUESTION_CHARS} characters")
                elif words > MAX_QUESTION_WORDS:
                    problems.append(f"question {n} is {words} words (limit {MAX_QUESTION_WORDS})")
                if brevity.is_leading(q):
                    problems.append(f"question {n} leads toward an answer")
                if len(re.findall(r"[.?!](\s|$)", q.rstrip("…"))) > 1:
                    problems.append(f"question {n} has more than one sentence")
        if body.startswith("Spec:"):
            spec_lines = body.split("\n\n")[0].splitlines()
            if len(spec_lines) > brevity.MAX_SPEC_LINES:
                problems.append(f"spec is {len(spec_lines)} lines (limit {brevity.MAX_SPEC_LINES})")
        if problems:
            failed += 1
            findings.append(f"comment {i} ({lines[0][:40] if lines else ''}…): " + "; ".join(problems[:4]))
    return CodeResult(round((len(posted) - failed) / len(posted), 3), findings, {"comments": len(posted)})


def _added_by_file(diff: str) -> dict[str, list[str]]:
    files: dict[str, list[str]] = {}
    cur = None
    for line in diff.splitlines():
        m = re.match(r"^diff --git a/(\S+) b/(\S+)", line)
        if m:
            cur = m.group(2)
            files[cur] = []
        elif cur and line.startswith("+") and not line.startswith("+++"):
            files[cur].append(line[1:])
    return files


def _test_blocks(lines: list[str]) -> list[tuple[str, str]]:
    """(name, normalised body) for each test function or it()/test() block in the added lines."""
    blocks: list[tuple[str, list[str]]] = []
    indent = None
    for line in lines:
        py = re.match(r"^(\s*)(?:async\s+)?def\s+(test\w*)\s*\(", line)
        js = re.match(r"^(\s*)(?:it|test)\(\s*['\"`](.+?)['\"`]", line)
        if py or js:
            m = py or js
            indent = len(m.group(1))
            blocks.append((m.group(2), []))
            continue
        if blocks and indent is not None:
            stripped = line.strip()
            if stripped and (len(line) - len(line.lstrip())) <= indent and not stripped.startswith((")", "}")):
                indent = None
                continue
            if stripped and not stripped.startswith(("#", "//")):
                blocks[-1][1].append(re.sub(r"\s+", " ", stripped))
    return [(n, " ".join(b)) for n, b in blocks]


def _similar(a: str, b: str) -> bool:
    """SequenceMatcher.ratio() >= 0.92, asking its two cheap upper bounds first: most pairs are nothing alike."""
    m = SequenceMatcher(None, a, b)
    return m.real_quick_ratio() >= 0.92 and m.quick_ratio() >= 0.92 and m.ratio() >= 0.92


def check_redundant_tests(run: Run) -> CodeResult | None:
    blocks = []
    for path, added in _added_by_file(run.diff).items():
        if TEST_FILE.search(path):
            blocks += [(path, n, b) for n, b in _test_blocks(added)]
    if not blocks:
        return None
    redundant, findings = 0, []
    for i, (path, name, body) in enumerate(blocks):
        for p2, n2, b2 in blocks[:i]:
            if body and (body == b2 or (len(body) > 20 and _similar(body, b2))):
                redundant += 1
                findings.append(f"{path}::{name} repeats {p2}::{n2}")
                break
    return CodeResult(round(1 - redundant / len(blocks), 3), findings, {"tests": len(blocks), "redundant": redundant})


def check_spec_coverage(run: Run) -> CodeResult | None:
    if not run.spec or not run.verify:
        return None
    total = len(run.spec.get("criteria", []))
    if not total:
        return None
    results = {c["index"]: c for c in run.verify.get("criteria", [])}
    planned = {i for s in (run.plan or {}).get("subtasks", []) for i in s.get("criteria", [])}
    covered, findings = 0, []
    for i in range(1, total + 1):
        c = results.get(i)
        mapped = not run.plan or i in planned
        if c and c["status"] == "pass" and mapped:
            covered += 1
            continue
        if not (c and c["status"] == "pass"):
            findings.append(
                f"criterion {i}: {c['status'] if c else 'not reported'}" + (f" ({c['evidence']})" if c else "")
            )
        if not mapped:  # the scorer's rule: every criterion is planned for, not only passed by luck
            findings.append(f"criterion {i} is not mapped to any plan subtask")
    return CodeResult(round(covered / total, 3), findings, {"criteria": total, "covered": covered})


def check_scope_creep(run: Run) -> CodeResult | None:
    changed = (run.verify or {}).get("changed_files") or run.flags.get("changed") or []
    planned = {f for s in (run.plan or {}).get("subtasks", []) for f in s.get("files", [])}
    if not changed or not planned:
        return None
    dirs = {str(Path(p).parent) for p in planned}
    out = [
        f
        for f in changed
        if f not in planned and not TEST_FILE.search(f) and not f.startswith("e2e/") and str(Path(f).parent) not in dirs
    ]
    return CodeResult(
        round(1 - len(out) / len(changed), 3),
        [f"{f} is outside the plan" for f in out],
        {"changed": len(changed), "outside": len(out)},
    )


def check_human_feedback(run: Run) -> CodeResult | None:
    fl = run.flags
    if not fl.get("pr") or not (fl.get("first_review_at") or fl.get("merged_at")):
        return None
    reviews = fl.get("review_rounds", 0)
    spec_rev = max(0, fl.get("spec_version", 1) - 1)
    plan_rev = fl.get("plan_revisions", 0)
    reverted = bool(fl.get("reverted"))
    score = 1.0 - 0.25 * reviews - 0.1 * (spec_rev + plan_rev) - (0.5 if reverted else 0.0)
    findings = [f"review comment: {c[:160]}" for c in fl.get("review_comments", [])]
    if spec_rev:
        findings.append(f"{spec_rev} spec revision(s) before /approve")
    if plan_rev:
        findings.append(f"{plan_rev} plan revision(s) before /approve-plan")
    if reverted:
        findings.append("the PR was reverted within the monitor window")
    return CodeResult(round(max(0.0, min(1.0, score)), 3), findings, {"review_rounds": reviews})


def check_pattern_conformance(run: Run) -> CodeResult | None:
    if not run.plan or not run.diff:
        return None
    findings = []
    for b in run.plan.get("pattern_breaks", []):
        missing = [k for k in ("justification", "expected_gain", "measured_by") if not str(b.get(k, "")).strip()]
        if missing:
            findings.append(f"pattern break '{b.get('pattern')}' has no {', '.join(missing)}")
    if not run.patterns:
        findings.append("no patterns.toon was available to the Dev")
    return CodeResult(max(0.0, 1.0 - 0.5 * len(findings)), findings)


def check_assumption_accuracy(run: Run) -> CodeResult | None:
    posted = run.flags.get("assumptions_posted", [])
    if not posted:
        return None
    wrong = set(run.flags.get("assumptions_corrected", [])) | set(run.flags.get("assumptions_review_traced", []))
    return CodeResult(
        round(1 - len(wrong) / len(posted), 3),
        [f"corrected: {a[:160]}" for a in sorted(wrong)],
        {"assumptions": len(posted), "corrected": len(wrong)},
    )


CHECKS = {
    "stage_compliance": check_stage_compliance,
    "verbosity": check_verbosity,
    "redundant_tests": check_redundant_tests,
    "spec_coverage": check_spec_coverage,
    "scope_creep": check_scope_creep,
    "human_feedback": check_human_feedback,
    "pattern_conformance": check_pattern_conformance,
    "assumption_accuracy": check_assumption_accuracy,
}


# ---------------------------------------------------------------------------------------------------- scoring


def score_one(ctx: HarnessContext, run: Run, sc: ScorerSpec, condensed: dict) -> dict | None:
    check = CHECKS.get(sc.name)
    code = check(run) if check else None
    if check and code is None:
        return None  # the scorer does not apply to this run
    judge = None
    cost = tin = tout = 0
    if sc.kind != "code":
        before = _scorer_usage(ctx.con, run.key)
        out, _ = run_agent(
            ctx,
            ticket=run.key,
            role="scorer",
            stage="score",
            inputs={
                "scorer": sc.name,
                "title": sc.title,
                "rubric": sc.rubric,
                "threshold": sc.threshold,
                "code_score": code.score if code else None,
                "code_findings": code.findings if code else [],
                "run": condensed,
            },
            budgeted=False,
        )
        judge: Judgement = out
        after = _scorer_usage(ctx.con, run.key)
        cost, tin, tout = (round(after[0] - before[0], 6), after[1] - before[1], after[2] - before[2])
    if sc.kind == "code" or judge is None:
        score, reason = code.score, "; ".join(code.findings[:3]) or "no problems found"
    elif code is None:
        score, reason = judge.score, judge.reason
    else:
        score = min(code.score, judge.score)
        reason = judge.reason if judge.score <= code.score else "; ".join(code.findings[:3]) or judge.reason
    evidence = list(dict.fromkeys((code.findings if code else []) + (judge.evidence if judge else [])))
    now = ctx.clock()
    passed = int(score >= sc.threshold)
    ctx.con.execute(
        "INSERT INTO scores (ticket, scorer, kind, score, code_score, judge_score, threshold, passed, reason,"
        " evidence_json, cost_usd, tokens_in, tokens_out, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT(ticket, scorer) DO UPDATE SET kind = excluded.kind, score = excluded.score,"
        " code_score = excluded.code_score, judge_score = excluded.judge_score, threshold = excluded.threshold,"
        " passed = excluded.passed, reason = excluded.reason, evidence_json = excluded.evidence_json,"
        " cost_usd = scores.cost_usd + excluded.cost_usd, tokens_in = scores.tokens_in + excluded.tokens_in,"
        " tokens_out = scores.tokens_out + excluded.tokens_out, at = excluded.at",
        (
            run.key,
            sc.name,
            sc.kind,
            score,
            code.score if code else None,
            judge.score if judge else None,
            sc.threshold,
            passed,
            reason[:400],
            json.dumps(evidence[:10]),
            cost,
            tin,
            tout,
            now,
        ),
    )
    ctx.con.execute(
        "INSERT INTO score_log (ticket, scorer, score, passed, cost_usd, at) VALUES (?, ?, ?, ?, ?, ?)",
        (run.key, sc.name, score, passed, cost, now),
    )
    db.event(ctx.con, run.key, "scored", now, scorer=sc.name, score=score, passed=bool(passed))
    return {
        "scorer": sc.name,
        "score": score,
        "passed": bool(passed),
        "threshold": sc.threshold,
        "reason": reason,
        "evidence": evidence[:10],
        "cost_usd": cost,
    }


def _scorer_usage(con: sqlite3.Connection, ticket: str) -> tuple[float, int, int]:
    r = con.execute(
        "SELECT COALESCE(SUM(cost_usd), 0), COALESCE(SUM(tokens_in), 0), COALESCE(SUM(tokens_out), 0) FROM runs"
        " WHERE ticket = ? AND agent = 'scorer'",
        (ticket,),
    ).fetchone()
    return r[0], r[1], r[2]


def score_ticket(ctx: HarnessContext, tracker: Tracker, key: str, only: list[str] | None = None) -> list[dict]:
    run = load_run(ctx.factory, ctx.con, tracker, key)
    condensed = condense(run)
    results = []
    for name, sc in sorted(ctx.factory.scorers.items()):
        if only and name not in only:
            continue
        r = score_one(ctx, run, sc, condensed)
        results.append(r or {"scorer": name, "score": None, "passed": None, "reason": "n/a for this run"})
    return results


def backfill(ctx: HarnessContext, tracker: Tracker, only: list[str] | None = None) -> dict[str, list[dict]]:
    """Re-score every past run (after a scorer or its threshold changes)."""
    keys = [r[0] for r in ctx.con.execute("SELECT key FROM tickets ORDER BY created_at")]
    return {k: score_ticket(ctx, tracker, k, only) for k in keys}


def pass_rate(
    con: sqlite3.Connection, scorer: str, creator: str | None = None, repo: str | None = None, last: int = 10
) -> float | None:
    q = "SELECT s.passed FROM scores s JOIN tickets t ON t.key = s.ticket WHERE s.scorer = ?"
    args: list = [scorer]
    if creator:
        q += " AND t.creator = ?"
        args.append(creator)
    if repo:
        q += " AND t.repo = ?"
        args.append(repo)
    rows = con.execute(q + " ORDER BY s.at DESC LIMIT ?", (*args, last)).fetchall()
    return sum(r[0] for r in rows) / len(rows) if rows else None
