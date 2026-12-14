"""The improver (learning Loop 3): low scores become pull requests against the factory definition.

    results = improve(ctx, workspace, githost)          # one PR per scorer with new failures
    results = improve(ctx, workspace, githost, dry_run=True)

It groups failing scores (passed = 0) from the last `window_days` by scorer, skipping runs an earlier improver PR
already covered. For each group the `improver` agent (Opus) gets the scorer, the failures with their reasons and
evidence, and the current text of the files that shape that behaviour, and returns edits. The edits may only touch
the definition (`self_improvement.editable`: agents, skills, stages, tools, scorers, factory.yaml), never the
engine. The branch must still pass `factory validate`; then it is pushed and a PR is opened with the evidence.
A person merges it. The benchmark gate (Phase 4) will replay past tickets before a merge.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from . import db
from .config import Factory, validate
from .githost import GitHost
from .harness import HarnessContext, run_agent
from .schemas import Edit, Improvement
from .workspace import Workspace, WorkspaceError, _git

MAX_FILE_CHARS = 8000


def failing_groups(f: Factory, con, now: float) -> dict[str, list[dict]]:
    si = f.spec.self_improvement
    covered: dict[str, set[str]] = {}
    for r in con.execute("SELECT scorer, tickets_json FROM improvements WHERE status IN ('open', 'merged')"):
        covered.setdefault(r["scorer"], set()).update(json.loads(r["tickets_json"]))
    groups: dict[str, list[dict]] = {}
    for r in con.execute(
        "SELECT * FROM scores WHERE passed = 0 AND at >= ? ORDER BY at", (now - si.window_days * 86400,)
    ):
        if r["scorer"] not in f.scorers or r["ticket"] in covered.get(r["scorer"], set()):
            continue
        groups.setdefault(r["scorer"], []).append(
            {
                "ticket": r["ticket"],
                "score": r["score"],
                "reason": r["reason"],
                "evidence": json.loads(r["evidence_json"])[:5],
            }
        )
    return {k: v for k, v in groups.items() if len(v) >= si.min_failures}


def _targets(f: Factory, scorer: str) -> dict[str, str]:
    """The definition files that shape this scorer's behaviour: its `improves` hint, the owner agent and its skills."""
    sc = f.scorers[scorer]
    owner = f.agents.get(sc.owner)
    paths = [sc.improves, f"agents/{sc.owner}.yaml", f"scorers/{scorer}.yaml"]
    if owner:
        paths += [f"{f.spec.skills_dir}/{s}/SKILL.md" for s in owner.skills]
    out = {}
    for rel in dict.fromkeys(paths):
        p = f.root / rel
        if p.is_file():
            out[rel] = p.read_text()[:MAX_FILE_CHARS]
    return out


def _editable(rel: str, editable: list[str]) -> bool:
    rel = rel.lstrip("/")
    return ".." not in Path(rel).parts and any(rel == e or (e.endswith("/") and rel.startswith(e)) for e in editable)


def pr_body(f: Factory, scorer: str, imp: Improvement, fails: list[dict], stat: str) -> str:
    sc = f.scorers[scorer]
    lines = [
        f"## Improver: {imp.title}",
        "",
        imp.rationale,
        "",
        f"**Expected effect:** {imp.expected_effect}",
        "",
        f"### Evidence: {len(fails)} run(s) below the {sc.title} threshold ({sc.threshold:g})",
        "",
        "| Ticket | Score | Reason | Run record |",
        "|---|---|---|---|",
    ]
    for x in fails:
        reason = (x["reason"] or "").replace("|", "/")[:160]
        lines.append(f"| {x['ticket']} | {x['score']:.2f} | {reason} | `runs/{x['ticket']}/condensed.json` |")
    ev = list(dict.fromkeys(e for x in fails for e in x["evidence"]))[:6]
    if ev:
        lines += ["", "Evidence quoted from the runs:", "", *[f"- {e}" for e in ev]]
    lines += [
        "",
        "### Change",
        "",
        "```",
        stat.strip(),
        "```",
        "",
        "- `factory validate` passes on this branch.",
        "- Benchmark gate: the stages this change touches are replayed on every benchmark case, main vs this"
        " branch; the verdict is posted as a comment. A person reviews and merges.",
        "- The factory never merges its own changes.",
        "",
        "_Opened by the Software Factory improver (learning Loop 3)._",
    ]
    return "\n".join(lines)


def sync(con, githost: GitHost) -> None:
    """Refresh open improver PRs. A PR closed without merging frees its runs, so the failures can be proposed again."""
    for r in con.execute("SELECT id, pr_url FROM improvements WHERE status = 'open' AND pr_url IS NOT NULL").fetchall():
        repo, number = r["pr_url"].rsplit("/pull/", 1)
        try:
            st = githost.status(repo, int(number))
        except Exception:
            continue
        if st.state in ("MERGED", "CLOSED"):
            con.execute("UPDATE improvements SET status = ? WHERE id = ?", (st.state.lower(), r["id"]))


def improve(
    ctx: HarnessContext,
    workspace: Workspace,
    githost: GitHost,
    dry_run: bool = False,
    only: str | None = None,
    gate: bool = True,
    gate_harness=None,
) -> list[dict]:
    """gate=True runs the benchmark gate on each new PR (when benchmark cases exist) and posts the verdict."""
    f, con = ctx.factory, ctx.con
    si = f.spec.self_improvement
    now = ctx.clock()
    sync(con, githost)
    results = []
    for scorer, fails in sorted(failing_groups(f, con, now).items()):
        if only and scorer != only:
            continue
        sc = f.scorers[scorer]
        out, _ = run_agent(
            ctx,
            ticket="_improver",
            role="improver",
            stage="improve",
            inputs={
                "scorer": {
                    "name": scorer,
                    "title": sc.title,
                    "desc": sc.desc,
                    "threshold": sc.threshold,
                    "improves": sc.improves,
                    "owner": sc.owner,
                },
                "failures": fails,
                "files": _targets(f, scorer),
                "editable": si.editable,
                "date": time.strftime("%Y-%m-%d", time.gmtime(now)),
            },
            budgeted=False,
        )
        imp: Improvement = out
        tickets = [x["ticket"] for x in fails]
        bad = [e.path for e in imp.edits if not _editable(e.path, si.editable)]
        if bad:
            results.append(
                _record(con, scorer, tickets, imp.title, "refused", now, f"edits outside the definition: {bad}")
            )
            continue
        if dry_run:
            results.append(
                {
                    "scorer": scorer,
                    "tickets": tickets,
                    "title": imp.title,
                    "status": "dry-run",
                    "edits": [e.model_dump() for e in imp.edits],
                }
            )
            continue
        n = con.execute("SELECT COUNT(*) FROM improvements").fetchone()[0] + 1
        branch = f"improver/{scorer.replace('_', '-')}-{n}"
        res = open_definition_pr(
            f,
            workspace,
            githost,
            key=f"improve-{n}",
            branch=branch,
            edits=[e.model_dump() for e in imp.edits],
            title=f"[improver] {imp.title}",
            body_for=lambda stat, imp=imp, fails=fails, scorer=scorer: pr_body(f, scorer, imp, fails, stat),
            message=f"Improver: {imp.title}\n\n{imp.rationale}\n\nEvidence: {', '.join(tickets)} ({sc.title}).",
            gate_with=(con, gate_harness) if gate else None,
        )
        if res["status"] != "open":
            results.append(_record(con, scorer, tickets, imp.title, res["status"], now, res.get("detail", "")))
            continue
        r = _record(con, scorer, tickets, imp.title, "open", now, "", branch=branch, pr_url=res["pr_url"])
        r["gate"] = res.get("gate")
        db.event(con, None, "improver_pr", now, scorer=scorer, tickets=tickets, pr=res["pr_url"], gate=res.get("gate"))
        results.append(r)
    return results


def open_definition_pr(
    f: Factory,
    workspace: Workspace,
    githost: GitHost,
    *,
    key: str,
    branch: str,
    edits: list[dict],
    title: str,
    body_for,
    message: str,
    gate_with: tuple | None = None,
) -> dict:
    """Apply edits to the factory definition on a new branch, validate, push and open a PR; optionally run the
    benchmark gate (main vs this branch) and post the verdict as a PR comment. Shared by the improver and
    `factory bench promote`."""
    from .bench import gate as bench_gate
    from .bench import gate_comment, list_cases

    si = f.spec.self_improvement
    if not si.repo_url:
        return {"status": "refused", "detail": "self_improvement.repo_url is empty"}
    try:
        wt = workspace.checkout(key, si.repo_url, si.base, branch=branch)
        Workspace.apply(wt / si.subdir, [Edit.model_validate(e) for e in edits], [], True)
        problems = validate(wt / si.subdir) + _factory_yaml_problems(wt, si) + _blueprint_problems(wt, si)
        if problems:
            workspace.remove(key, si.repo_url)
            return {"status": "invalid", "detail": "; ".join(problems[:5])}
        stat = Workspace.diff(wt).split("\n\n")[0]
        prefix = si.subdir.rstrip("/") + "/"
        changed = [x.removeprefix(prefix) for x in Workspace.changed_files(wt) if x.startswith(prefix)]
        Workspace.commit(wt, message)
        # The benchmark gate runs BEFORE anything is pushed (LRN-1): a failing change never becomes a PR, and the
        # verdict goes in the PR body, so a reviewer sees the evidence first. Only a passing gate opens a ready PR;
        # "not evaluated" or no gate at all opens a draft that says so.
        verdict = None
        if gate_with and list_cases(f):
            con, harness_for = gate_with
            main_key = f"{key}-main"
            main_wt = workspace.checkout(main_key, si.repo_url, si.base, branch=f"bench/main-{key}")
            try:
                verdict = bench_gate(f, con, main_wt / si.subdir, wt / si.subdir, changed, harness_for=harness_for)
            finally:
                workspace.remove(main_key, si.repo_url)
            if verdict.get("evaluated", True) and verdict["pass"] is False:
                workspace.remove(key, si.repo_url)
                return {"status": "gate-failed", "detail": gate_comment(verdict, f)[:500], "gate": _gate(verdict)}
        passed = bool(verdict and verdict.get("evaluated", True) and verdict["pass"])
        evidence = gate_comment(verdict, f) if verdict else "Benchmark gate: **not run** (no cases, or gate off)."
        Workspace.push(wt, key, branch=branch)
        pr = githost.open_pr(si.repo_url, branch, si.base, title, body_for(stat) + "\n\n" + evidence, not passed)
        workspace.remove(key, si.repo_url)
    except (WorkspaceError, RuntimeError, ValueError) as e:
        return {"status": "failed", "detail": str(e)[-500:]}
    return {
        "status": "open",
        "pr_url": pr.url,
        "branch": branch,
        "draft": not passed,
        "gate": _gate(verdict),
    }


def _gate(verdict: dict | None) -> dict | None:
    if verdict is None:
        return None
    return {"pass": verdict["pass"], "evaluated": verdict.get("evaluated", True), "stages": list(verdict["stages"])}


def _blueprint_problems(wt, si) -> list[str]:
    """The blueprint's structure is the line's safety: the transitions are the human gates, the policies are the
    limits. The improver may reword descriptions, never change states, transitions, policies or the start (LRN-1)."""
    import yaml

    out = []
    for path in sorted((wt / si.subdir / "stages").glob("*.y*ml")):
        rel = path.relative_to(wt).as_posix()
        try:
            before = yaml.safe_load(_git(wt, "show", f"HEAD:{rel}")) or {}
        except WorkspaceError:
            before = {}
        after = yaml.safe_load(path.read_text()) or {}
        if before == after:
            continue
        for k in ("start", "transitions", "policies", "version"):
            if before.get(k) != after.get(k):
                out.append(f"{rel}: the improver may not change `{k}`")
        b, a = before.get("states") or {}, after.get("states") or {}
        if set(b) != set(a):
            out.append(f"{rel}: the improver may not add or remove states")
        for name in set(a) & set(b):
            strip = lambda d: {k: v for k, v in (d or {}).items() if k != "desc"}  # noqa: E731
            if strip(a[name]) != strip(b[name]):
                out.append(f"{rel}: the improver may change only the description of state `{name}`")
    return out


def _factory_yaml_problems(wt, si) -> list[str]:
    """factory.yaml edits may change only si.factory_yaml_keys (e.g. which model a tier maps to), never budgets, the
    real-call guard, trust, or the improver's own settings (LRN-1)."""
    import yaml

    rel = f"{si.subdir.rstrip('/')}/factory.yaml"
    path = wt / rel
    if not path.exists():
        return []
    try:
        before = yaml.safe_load(_git(wt, "show", f"HEAD:{rel}")) or {}
    except WorkspaceError:
        return []
    after = yaml.safe_load(path.read_text()) or {}
    touched = sorted(k for k in set(before) | set(after) if before.get(k) != after.get(k))
    bad = [k for k in touched if k not in si.factory_yaml_keys]
    return [f"factory.yaml: the improver may not change `{k}`" for k in bad]


def _record(con, scorer, tickets, title, status, now, detail, branch=None, pr_url=None) -> dict:
    con.execute(
        "INSERT INTO improvements (scorer, tickets_json, title, branch, pr_url, status, detail, at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (scorer, json.dumps(tickets), title, branch, pr_url, status, detail, now),
    )
    return {
        "scorer": scorer,
        "tickets": tickets,
        "title": title,
        "status": status,
        "detail": detail,
        "branch": branch,
        "pr_url": pr_url,
    }
