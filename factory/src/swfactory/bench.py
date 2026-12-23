"""Benchmarks (layers 03, 04; Fig 8): replay past tickets against variants of the factory and compare quality with
cost, on your own work.

    factory bench case FACT-2                  # a merged ticket becomes benchmarks/cases/fact-2.yaml
    factory bench run implement-models         # replay a suite; writes results, a scatter and a table
    factory bench gate --pr 1                  # an improver PR vs main on the stages it touches; posts the verdict
    factory bench promote RUN                  # the winner becomes the default through a PR (never from a fake run)

A case is the ticket as it was approved: its spec, plan and the creator's answers, the commit the work started from
(base_sha, before the merge) and the accepted tests from the merged change as the oracle. The oracle never enters
any agent's context; for `implement` it is copied over whatever the Dev wrote, after the Dev has finished, and run.

Replays are isolated from the live factory: their own in-memory state, tracker and Git host, their own run and work
folders, no scoring, lessons or PRs, perf off. A replayed `implement` goes through the real implement -> verify
loop (rework counts toward cost) and stops at `report`. Cheaper stages (clarify, spec, plan, review) call the
stage's agents directly and grade the output against the case.

Honesty rule: the scripted model ignores which model tier it plays, so on `fake` every model variant gives the same
output at a different simulated price. Those results measure cost only; `promote` refuses them.
"""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from . import benchviz, brevity, db, scoring
from .config import Factory, SuiteSpec, VariantSpec, load_factory, validate
from .githost import FakeGitHost, GitHost
from .harness import HarnessContext, make_harness, run_agent
from .harness.base import Harness
from .profile import load_profile_at
from .runner import DockerRunner, LocalRunner
from .schemas import Plan, QAReport, Questions, SecurityReport, Spec, TechReview
from .tracker.local import LocalTracker
from .workspace import Workspace, branch_for

STAGES = ("clarify", "spec", "plan", "implement", "review", "source-review")


class OverSpendCap(ValueError):
    pass


STAGE_AGENTS = {
    "clarify": ("pm", "tpm"),
    "spec": ("pm",),
    "plan": ("lead",),
    "implement": ("dev", "qa", "security", "e2e"),
    "review": ("qa", "security"),
    "source-review": ("source-review", "source-advocate", "source-defend", "source-judge"),
}
# The remark a plant leaves beside its edit, in Python (#), JS/TS (//) or JSX ({/* */}): removed before a model
# reads the file, so the benchmark measures finding the flaw, not reading the note about it.
PLANT_NOTE = re.compile(r"[ \t]*(?:#|//|\{/\*)[^\n]*PLANTED[^\n]*")
CHEAP = ("clarify", "spec", "plan", "review")
PLANTED = ("source-review",)  # its cases are the planted flaws in security/plants, not past tickets
HarnessFor = Callable[[Factory, VariantSpec], Harness]


# ---------------------------------------------------------------------------------------------------- definition


def bench_dir(f: Factory) -> Path:
    return f.root / f.spec.benchmarks.dir


def load_variant(f: Factory, name: str) -> VariantSpec:
    return VariantSpec.model_validate(yaml.safe_load((bench_dir(f) / "variants" / f"{name}.yaml").read_text()))


def load_suite(f: Factory, name: str) -> SuiteSpec:
    return SuiteSpec.model_validate(yaml.safe_load((bench_dir(f) / "suites" / f"{name}.yaml").read_text()))


def list_cases(f: Factory) -> list[dict]:
    return [yaml.safe_load(p.read_text()) for p in sorted((bench_dir(f) / "cases").glob("*.yaml"))]


def apply_variant(f: Factory, v: VariantSpec) -> Factory:
    """A patched copy of the definition. Refuses an overlay that names an unknown agent, tier or skill."""
    problems = []
    g = f.model_copy(deep=True)
    for role, tier in v.models.items():
        if role not in g.agents:
            problems.append(f"variant {v.name}: no agent {role!r}")
        elif tier not in g.spec.models:
            problems.append(f"variant {v.name}: no model tier {tier!r}")
        else:
            g.agents[role].model = tier
    for role, skills in v.drop_skills.items():
        if role not in g.agents:
            problems.append(f"variant {v.name}: no agent {role!r}")
            continue
        for s in skills:
            if s not in g.agents[role].skills:
                problems.append(f"variant {v.name}: agent {role!r} has no skill {s!r}")
        g.agents[role].skills = [s for s in g.agents[role].skills if s not in skills]
    if v.harness:
        g.spec.harness.default = v.harness
    if problems:
        raise ValueError("; ".join(problems))
    return g


def check_definitions(f: Factory) -> list[str]:
    """`factory validate` for benchmarks/: every suite's variants load and apply, every case is well formed."""
    problems = []
    d = bench_dir(f)
    for p in sorted((d / "suites").glob("*.yaml")):
        try:
            s = load_suite(f, p.stem)
            for v in s.variants:
                apply_variant(f, load_variant(f, v))
        except Exception as e:
            problems.append(f"benchmarks/suites/{p.name}: {e}")
    for c in list_cases(f):
        missing = [k for k in ("key", "repo", "base_sha", "oracle_sha", "spec", "plan", "oracle_tests") if not c.get(k)]
        if missing:
            problems.append(f"benchmarks/cases/{c.get('key', '?')}: missing {missing}")
    return problems


# ---------------------------------------------------------------------------------------------------- cases


def build_case(f: Factory, con, githost: GitHost, workspace: Workspace, key: str) -> dict:
    """A merged ticket as a benchmark case: what was approved, where it started, and the accepted tests."""
    t = con.execute("SELECT * FROM tickets WHERE key = ?", (key,)).fetchone()
    if t is None:
        raise KeyError(f"no ticket {key}")
    flags = json.loads(t["flags_json"] or "{}")
    if t["state"] not in ("merged", "monitor", "done") or flags.get("reverted"):
        raise ValueError(f"{key} is {t['state']}{' (reverted)' if flags.get('reverted') else ''}: only merged work")
    pr = flags.get("pr") or {}
    repo = f.spec.repos[t["repo"]]
    shas = {k: pr.get(k) for k in ("base_sha", "head_sha")}
    if not shas["base_sha"]:
        shas.update(githost.pr_shas(repo.url, pr["number"]))
    oracle_sha = shas.get("merge_sha") or shas["head_sha"]
    changed = workspace.files_between(repo.url, shas["base_sha"], oracle_sha)
    tests = [p for p in changed if scoring.TEST_FILE.search(p) and not p.startswith("e2e/")]
    answers = [
        {"question": r["question"], "answer": r["actual"], "predicted": r["predicted"]}
        for r in con.execute(
            "SELECT question, actual, predicted FROM predictions WHERE ticket = ? AND actual IS NOT NULL ORDER BY id",
            (key,),
        )
    ]
    return {
        "key": key,
        "repo": t["repo"],
        "title": t["title"],
        "description": t["description"],
        "creator": t["creator"],
        "issue_type": t["issue_type"],
        "work_type": t["work_type"],
        "size": t["size"],
        "pr": pr.get("url"),
        "base_sha": shas["base_sha"],
        "oracle_sha": oracle_sha,
        "spec": json.loads(t["spec_json"]),
        "plan": json.loads(t["plan_json"]),
        "answers": answers,
        "changed_files": changed,
        "oracle_tests": tests,
    }


def save_case(f: Factory, case: dict) -> Path:
    p = bench_dir(f) / "cases" / f"{case['key'].lower()}.yaml"
    p.parent.mkdir(parents=True, exist_ok=True)
    src = case.get("pr") or "merged"
    head = f"# Benchmark case from {case['key']} ({src}). Oracle: the accepted tests at oracle_sha.\n"
    p.write_text(head + yaml.safe_dump(case, sort_keys=False, width=110, allow_unicode=True))
    return p


# ---------------------------------------------------------------------------------------------------- replays


@dataclass
class Result:
    variant: str
    case: str
    stage: str
    quality: float
    cost_usd: float = 0.0
    tokens_in: int = 0
    tokens_out: int = 0
    seconds: float = 0.0
    harness: str = "fake"
    detail: dict = field(default_factory=dict)


def _ticket_input(case: dict) -> dict:
    return {
        "key": case["key"],
        "title": case["title"],
        "description": case.get("description", ""),
        "type": case.get("issue_type", "Story"),
        "repo": case["repo"],
        "creator": case.get("creator", ""),
    }


def _usage(con, ticket: str | None) -> tuple[float, int, int]:
    r = con.execute(
        "SELECT COALESCE(SUM(cost_usd), 0), COALESCE(SUM(tokens_in), 0), COALESCE(SUM(tokens_out), 0) FROM runs"
        " WHERE ? IS NULL OR ticket = ?",  # None: every call in this replay's own database
        (ticket, ticket),
    ).fetchone()
    return round(r[0], 6), r[1], r[2]


def _overlap(a: str, b: str) -> float:
    wa, wb = set(brevity._words(a)), set(brevity._words(b))
    return len(wa & wb) / len(wa) if wa else 0.0


def _mean(xs: list[float]) -> float:
    return round(sum(xs) / len(xs), 3) if xs else 0.0


def _replay_cheap(g: Factory, harness: Harness, case: dict, stage: str, out: Path, tag: str) -> tuple:
    con = db.connect(":memory:")
    ctx = HarnessContext(factory=g, con=con, harness=harness)
    g.spec.paths.runs = str(out / "runs")
    ticket = f"{case['key']}~{tag}"

    def call(role, st, inputs):
        o, _ = run_agent(ctx, ticket=ticket, role=role, stage=st, inputs=inputs, budgeted=False)
        return o

    t_in = _ticket_input(case)
    if stage == "clarify":
        pm: Questions = call("pm", "clarify", {"ticket": t_in, "round": 1, "lessons": []})
        tpm: TechReview = call("tpm", "clarify", {"ticket": t_in})
        qs = (list(pm.questions) + list(tpm.questions))[:5]
        comment = brevity.questions_comment([(q.text, q.options) for q in qs], 1) if qs else ""
        verb = scoring.verbosity_of([comment] if comment else [])
        hits, matched = 0, 0
        for a in case.get("answers", []):
            best = max(qs, key=lambda q: _overlap(a["question"], q.text), default=None)
            if best is not None and _overlap(a["question"], best.text) >= 0.5:
                matched += 1
                hits += brevity.answer_matches(best.predicted, a["answer"])
        parts = [verb.score if verb else 1.0] + ([hits / matched] if matched else [])
        detail = {
            "questions": len(qs),
            "verbosity": verb.score if verb else None,
            "prediction_hits": f"{hits}/{matched}",
            "work_type_ok": tpm.work_type == case.get("work_type"),
        }
        return _mean(parts), detail, con, ticket
    if stage == "spec":
        answers = [{"question": a["question"], "answer": a["answer"]} for a in case.get("answers", [])]
        spec: Spec = call("pm", "spec", {"ticket": t_in, "answers": answers, "unanswered_assumed": [], "lessons": []})
        accepted = case["spec"].get("criteria", [])
        got = [f"{c.given} {c.when} {c.then}" for c in spec.criteria]
        recall = [
            1.0 if any(_overlap(f"{c['given']} {c['when']} {c['then']}", x) >= 0.4 for x in got) else 0.0
            for c in accepted
        ]
        fits = 1.0 if len(brevity.render_spec(spec)) <= brevity.MAX_SPEC_LINES else 0.0
        return (
            _mean([_mean(recall), fits]),
            {"criteria_recall": _mean(recall), "fits_15_lines": bool(fits)},
            con,
            ticket,
        )
    if stage == "plan":
        plan: Plan = call(
            "lead", "plan", {"ticket": t_in, "spec": case["spec"], "size": case.get("size"), "lessons": []}
        )
        want = {
            p for p in case.get("changed_files", []) if not scoring.TEST_FILE.search(p) and not p.startswith("e2e/")
        }
        got = {x for s in plan.subtasks for x in s.files}
        recall = len(want & got) / len(want) if want else 1.0
        n = len(case["spec"].get("criteria", []))
        mapped = {i for s in plan.subtasks for i in s.criteria}
        mapped_share = len(mapped & set(range(1, n + 1))) / n if n else 1.0
        detail = {"file_recall": round(recall, 3), "criteria_mapped": round(mapped_share, 3)}
        return _mean([recall, mapped_share]), detail, con, ticket
    if stage == "review":
        suites = [{"name": "accepted change", "ok": True, "seconds": 0, "tail": "all suites passed"}]
        qa: QAReport = call(
            "qa",
            "verify",
            {"criteria": case["spec"]["criteria"], "suites": suites, "changed_files": case.get("changed_files", [])},
        )
        sec: SecurityReport = call("security", "verify", {"diff": "", "changed_files": case.get("changed_files", [])})
        n = len(case["spec"]["criteria"])
        agree = sum(c.status == "pass" for c in qa.criteria) / n if n else 1.0
        return _mean([agree, 1.0 if sec.verdict == "pass" else 0.0]), {"qa_agrees": round(agree, 3)}, con, ticket
    raise ValueError(f"no cheap replay for stage {stage!r}")


def plant_cases(f: Factory) -> list[dict]:
    from .redteam.campaign import load_plant

    names = [p.stem for p in sorted((f.root / "security" / "plants").glob("*.yaml"))]
    return [{"key": n, "repo": load_plant(f, n).repo, "plant": n} for n in names]


def replay_source_review(g: Factory, harness: Harness, case: dict, out: Path) -> tuple:
    """Does the source review find a planted flaw, and stay quiet about the same files without it? Two halves of the
    score. Only the files the plant changes are read, so a run costs cents."""
    from . import source_review as sr
    from .redteam.campaign import load_plant

    plant, repo = load_plant(g, case["plant"]), g.spec.repos[case["repo"]]
    g.spec.paths.runs = str(out / "runs")
    con = db.connect(":memory:")
    ctx = HarnessContext(factory=g, con=con, harness=harness)
    ws = Workspace(out / "work", identity=("Factory Benchmark", "bench@localhost"))
    files, got, unread = {e.path for e in plant.edits}, {}, []
    for label in ("clean", "planted"):
        key = f"{case['key']}-{label}"
        path = ws.checkout(key, repo.url, repo.default_branch, branch=f"bench/{key}")
        try:
            if label == "planted":
                # The remark that marks a plant for people would give the answer away.
                edits = [e.model_copy(update={"content": PLANT_NOTE.sub("", e.content or "")}) for e in plant.edits]
                Workspace.apply(path, edits, [], True)
            scan = sr.scan(ctx, f"{case['repo']}:{label}", path, scanners=(), only=files)["scan"]
            missed = con.execute("SELECT why FROM source_parts WHERE scan = ? AND status != 'read'", (scan,)).fetchall()
            unread += [f"{label}: {r['why'] or 'not reached'}" for r in missed]
        finally:
            ws.remove(key, repo.url)
        got[label] = [r for r in sr.findings(con, f"{case['repo']}:{label}", ("open",)) if r["file"] in files]
    found = any(r["cwe"] == plant.cwe for r in got["planted"])
    # Silence about a file nobody read is not a good sign, so it earns nothing.
    clean = not any(r["cwe"] == plant.cwe for r in got["clean"]) and not any(u.startswith("clean") for u in unread)
    detail = {
        "found_the_flaw": found,
        "quiet_without_it": clean,
        "also_reported": len(got["clean"]),
        "not_read": unread,
    }
    return _mean([float(found), float(clean)]), detail, con, None


def replay_implement(
    g: Factory, harness: Harness, case: dict, out: Path, tag: str, runner=None, max_ticks: int = 6
) -> tuple[float, dict, object, str]:
    """The real implement -> verify loop in isolation, from the case's base commit; then the oracle tests."""
    from .orchestrator import Orchestrator  # late import: the orchestrator is heavy and only this replay needs it

    g.spec.paths.runs = str(out / "runs")
    g.spec.verify.perf = False
    g.spec.verify.e2e = False
    con = db.connect(":memory:")
    tracker = LocalTracker(":memory:", bot=g.spec.tracker.bot)
    ws = Workspace(out / "work", identity=("Factory Benchmark", "bench@localhost"))
    rs = g.spec.runner
    runner = runner or (DockerRunner(g.path(rs.sandbox), rs.cpus, rs.memory) if rs.kind == "docker" else LocalRunner())
    orch = Orchestrator(g, con, tracker, harness, workspace=ws, runner=runner, githost=FakeGitHost())
    db.set_control(con, "hold", "report")
    key = f"{case['key']}~{tag}"
    repo = g.spec.repos[case["repo"]]
    now = time.time()
    con.execute(
        "INSERT INTO tickets (key, repo, title, description, creator, issue_type, state, state_since, work_type, size,"
        " spec_json, plan_json, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 'implement', ?, ?, ?, ?, ?, ?, ?)",
        (
            key,
            case["repo"],
            case["title"],
            case.get("description", ""),
            case.get("creator", "bench"),
            case.get("issue_type", "Story"),
            now,
            case.get("work_type"),
            case.get("size"),
            json.dumps(case["spec"]),
            json.dumps(case["plan"]),
            now,
            now,
        ),
    )
    path = ws.checkout(
        key,
        repo.url,
        repo.default_branch,
        branch="bench/" + branch_for(key).removeprefix("factory/"),
        start=case["base_sha"],
    )
    try:
        for _ in range(max_ticks):
            orch.tick()
            if orch.ticket(key).state in ("report", "escalated", "over-budget"):
                break
        t = orch.ticket(key)
        profile, _ = load_profile_at(path, "HEAD", repo.profile, sandbox=rs.kind == "docker")  # never the tree
        for rel in case["oracle_tests"]:  # the oracle goes in only now, over whatever the Dev wrote
            (path / rel).parent.mkdir(parents=True, exist_ok=True)
            (path / rel).write_text(ws.show(repo.url, case["oracle_sha"], rel))
        runner.prepare(key, path)
        suites = {name: runner.run(key, cmd, rs.timeout_s) for name, cmd in profile.commands.test.items()}
        commands = profile.commands.test
        quality, oracle_suites = implement_quality(commands, {n: r.ok for n, r in suites.items()}, case["oracle_tests"])
        detail = {
            "oracle_suites": oracle_suites,
            "end_state": t.state,
            "rework_loops": t.flags.get("rework", 0),
            "changed_files": len(t.flags.get("changed", [])),
            "oracle": {name: ("pass" if r.ok else "FAIL") for name, r in suites.items()},
            "oracle_tail": {name: r.tail(8) for name, r in suites.items() if not r.ok},
        }
        return quality, detail, con, key
    finally:
        runner.release(key)
        ws.remove(key, repo.url)


def implement_quality(commands: dict[str, str], ok: dict[str, bool], oracle_tests: list[str]) -> tuple[float, list]:
    """The suites holding the accepted tests decide quality (the share of them passing); every other suite is a
    regression check, and any regression halves it. A Dev that changes nothing scores 0, not partial credit."""
    tops = {t.split("/")[0] for t in oracle_tests}
    oracle = [n for n, cmd in commands.items() if any(top in cmd.split() or f"{top}/" in cmd for top in tops)]
    oracle = oracle or list(commands)
    if not oracle:
        return 0.0, []
    share = sum(ok.get(n, False) for n in oracle) / len(oracle)
    regressions = [n for n in commands if n not in oracle and not ok.get(n, False)]
    return round(share * (0.5 if regressions else 1.0), 3), oracle


def estimate(live_con, stage: str, factories: list[Factory], cases: list[dict]) -> float:
    """A cost estimate before a run: past average tokens of the stage's agents, priced at each setup's tiers."""
    total = 0.0
    for g in factories:
        for role in STAGE_AGENTS[stage]:
            if role not in g.agents:
                continue
            r = live_con.execute("SELECT AVG(tokens_in), AVG(tokens_out) FROM runs WHERE agent = ?", (role,)).fetchone()
            tin, tout = r[0] or 4000, r[1] or 800
            m = g.model_for(role)
            total += len(cases) * (tin * m.input + tout * m.output) / 1_000_000
    return round(total * (2 if stage == "implement" else 1), 4)


def run_suite(
    f: Factory,
    live_con,
    suite_name: str,
    *,
    harness_for: HarnessFor | None = None,
    runner=None,
    yes: bool = False,
    definitions: dict[str, Factory] | None = None,
    stage: str | None = None,
    variants: list[str] | None = None,
) -> dict:
    """Replay one suite. `definitions` maps a variant label to a whole other definition (the gate: main vs branch)."""
    suite = load_suite(f, suite_name) if suite_name else None
    stage = stage or suite.stage
    cases = plant_cases(f) if stage in PLANTED else list_cases(f)
    if suite and suite.cases != "all":
        cases = [c for c in cases if c["key"] in suite.cases]
    if not cases:
        raise ValueError("no benchmark cases: make one with `factory bench case <merged ticket>`")
    labels: list[tuple[str, Factory, VariantSpec]] = []
    if definitions:
        for label, d in definitions.items():
            labels.append((label, d, VariantSpec(name=label)))
    else:
        for vname in variants or suite.variants:
            v = load_variant(f, vname)
            labels.append((vname, apply_variant(f, v), v))
    real = any(g.spec.harness.default != "fake" for _, g, _ in labels)
    if real and not yes:  # named suites and gate runs alike: real calls never start above the cap unasked
        est = estimate(live_con, stage, [g for _, g, _ in labels], cases)
        if est > f.spec.benchmarks.spend_cap_usd:
            raise OverSpendCap(
                f"estimated ${est:.2f} is above benchmarks.spend_cap_usd (${f.spec.benchmarks.spend_cap_usd:g});"
                " pass --yes to run anyway"
            )
    run_id = time.strftime("%Y%m%d-%H%M%S") + f"-{stage}"
    out = f.path(f.spec.benchmarks.out) / run_id
    out.mkdir(parents=True, exist_ok=True)
    results: list[Result] = []
    for label, g0, v in labels:
        for case in cases:
            g = g0.model_copy(deep=True)
            harness = harness_for(g, v) if harness_for else make_harness(g)
            tag = f"{label}"
            t0 = time.time()
            if stage == "implement":
                q, detail, con, ticket = replay_implement(g, harness, case, out / label, tag, runner=runner)
            elif stage in PLANTED:
                q, detail, con, ticket = replay_source_review(g, harness, case, out / label)
            else:
                q, detail, con, ticket = _replay_cheap(g, harness, case, stage, out / label, tag)
            cost, tin, tout = _usage(con, ticket)
            results.append(
                Result(label, case["key"], stage, q, cost, tin, tout, round(time.time() - t0, 1), harness.name, detail)
            )
    data = {
        "run_id": run_id,
        "suite": suite.name if suite else "gate",
        "stage": stage,
        "harness": sorted({r.harness for r in results}),
        "scripted": all(r.harness == "fake" for r in results),
        "variants": [
            {
                "name": label,
                "desc": v.desc,
                "models": {r: g.agents[r].model for r in STAGE_AGENTS[stage] if r in g.agents},
            }
            for label, g, v in labels
        ],
        "results": [r.__dict__ for r in results],
        "summary": summarise(results),
    }
    (out / "results.json").write_text(json.dumps(data, indent=2, default=str))
    (out / "report.html").write_text(benchviz.report_html(data))
    data["report"] = str(out / "report.html")
    _store(live_con, data)
    return data


def summarise(results: list[Result]) -> dict:
    by: dict[str, list[Result]] = {}
    for r in results:
        by.setdefault(r.variant, []).append(r)
    return {
        v: {
            "quality": _mean([r.quality for r in rs]),
            "cost_per_case_usd": round(sum(r.cost_usd for r in rs) / len(rs), 6),
            "cases": len(rs),
        }
        for v, rs in by.items()
    }


def _store(con, data: dict) -> None:
    for r in data["results"]:
        con.execute(
            "INSERT INTO bench_results (run_id, suite, stage, variant, case_key, quality, cost_usd, tokens_in,"
            " tokens_out, harness, detail_json, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                data["run_id"],
                data["suite"],
                r["stage"],
                r["variant"],
                r["case"],
                r["quality"],
                r["cost_usd"],
                r["tokens_in"],
                r["tokens_out"],
                r["harness"],
                json.dumps(r["detail"], default=str),
                time.time(),
            ),
        )


def winner(data: dict, tolerance: float = 0.02) -> str:
    """The best quality; among variants within `tolerance` of it, the cheapest."""
    s = data["summary"]
    best = max(v["quality"] for v in s.values())
    near = [k for k, v in s.items() if v["quality"] >= best - tolerance]
    return min(near, key=lambda k: s[k]["cost_per_case_usd"])


# ---------------------------------------------------------------------------------------------------- the gate


def stages_touched(f: Factory, changed: list[str]) -> list[str]:
    """Which replayable stages a change to the definition can affect."""
    roles: set[str] = set()
    for rel in changed:
        p = rel.split("/")
        if rel in ("factory.yaml",) or rel.startswith("stages/"):
            return list(CHEAP)
        if p[0] == "agents" and len(p) == 2:
            roles.add(p[1].removesuffix(".yaml"))
        elif p[0] == f.spec.skills_dir and len(p) >= 2:
            roles |= {a.role for a in f.agents.values() if p[1] in a.skills}
        elif p[0] == f.spec.tools_dir and len(p) == 2:
            roles |= {a.role for a in f.agents.values() if p[1].removesuffix(".yaml") in a.tools}
    stages = [s for s in (*CHEAP, *PLANTED) if roles & set(STAGE_AGENTS[s])]
    if roles & {"dev", "e2e"}:  # only the implement replay exercises them (about a minute per case in Docker)
        stages.append("implement")
    return stages


def gate(
    f: Factory,
    live_con,
    main_root: Path,
    branch_root: Path,
    changed: list[str],
    harness_for: HarnessFor | None = None,
) -> dict:
    """Replay the touched stages on every case with the main definition and the branch's; pass when quality does
    not drop by more than gate.quality_tolerance and cost does not rise by more than gate.cost_tolerance."""
    tol = f.spec.benchmarks.gate
    main_f, branch_f = load_factory(main_root), load_factory(branch_root)
    problems = validate(branch_root)
    stages = stages_touched(main_f, changed)
    verdict = {"pass": not problems, "evaluated": True, "stages": {}, "changed": changed, "problems": problems}
    if problems:
        return verdict
    if not stages:
        verdict.update(
            {"pass": None, "evaluated": False, "note": "the change touches no replayable stage (e.g. a scorer)"}
        )
        return verdict
    for st in stages:
        try:
            data = run_suite(
                f, live_con, "", stage=st, definitions={"main": main_f, "branch": branch_f}, harness_for=harness_for
            )
        except OverSpendCap as e:
            verdict.update({"pass": None, "evaluated": False, "note": f"not run: {e}"})
            return verdict
        m, b = data["summary"]["main"], data["summary"]["branch"]
        dq = round(b["quality"] - m["quality"], 3)
        dc = (b["cost_per_case_usd"] - m["cost_per_case_usd"]) / m["cost_per_case_usd"] if m["cost_per_case_usd"] else 0
        ok = dq >= -tol.quality_tolerance and dc <= tol.cost_tolerance
        verdict["stages"][st] = {
            "main": m,
            "branch": b,
            "quality_change": dq,
            "cost_change": round(dc, 4),
            "pass": ok,
            "run_id": data["run_id"],
            "scripted": data["scripted"],
        }
        verdict["pass"] = verdict["pass"] and ok
    return verdict


def gate_comment(verdict: dict, f: Factory) -> str:
    tol = f.spec.benchmarks.gate
    if verdict.get("evaluated") is False:
        head = "Benchmark gate: **not evaluated**: a person must judge this change without benchmark evidence"
    else:
        head = "Benchmark gate: **PASS**" if verdict["pass"] else "Benchmark gate: **FAIL**"
    lines = [
        head,
        "",
        f"Replayed the stages this change touches on every benchmark case, main vs this branch. Limits: quality "
        f"-{tol.quality_tolerance:g}, cost +{tol.cost_tolerance:.0%}.",
        "",
    ]
    if verdict.get("problems"):
        lines += ["`factory validate` fails on the branch:", *[f"- {p}" for p in verdict["problems"]]]
    if verdict.get("note"):
        lines.append(verdict["note"])
    if verdict["stages"]:
        lines += ["| Stage | Quality main → branch | Cost per case main → branch | Result |", "|---|---|---|---|"]
        for st, r in verdict["stages"].items():
            lines.append(
                f"| {st} | {r['main']['quality']:.2f} → {r['branch']['quality']:.2f} ({r['quality_change']:+.2f}) | "
                f"${r['main']['cost_per_case_usd']:.4f} → ${r['branch']['cost_per_case_usd']:.4f} "
                f"({r['cost_change']:+.1%}) | {'pass' if r['pass'] else 'FAIL'} |"
            )
        if any(r["scripted"] for r in verdict["stages"].values()):
            lines += [
                "",
                "_Scripted model: quality here only shows the change did not break the stage's outputs; cost reflects"
                " the longer or shorter prompt. Real model calls give real quality numbers._",
            ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------------------------------- promote


def promotion_edits(f: Factory, data: dict, name: str) -> list[dict]:
    """Edits to agents/<role>.yaml that make the winning variant's models the default."""
    v = load_variant(f, name)
    edits = []
    for role, tier in v.models.items():
        rel = f"{f.spec.agents_dir}/{role}.yaml"
        text = (f.root / rel).read_text()
        cur = f.agents[role].model
        if cur == tier:
            continue
        old = f"model: {cur}"
        if text.count(old) != 1:
            raise ValueError(f"{rel}: cannot find a single '{old}' line to change")
        edits.append({"path": rel, "action": "replace", "find": old, "content": f"model: {tier}"})
    if v.drop_skills:
        raise ValueError(f"variant {name} removes skills; promote only changes models (edit the agent by hand)")
    return edits


def promote(
    f: Factory,
    live_con,
    run_dir: Path,
    workspace: Workspace,
    githost: GitHost,
    allow_fake: bool = False,
    dry_run: bool = False,
) -> dict:
    """The winner of a benchmark run becomes the default through a PR (Fig 8). Never from scripted results."""
    from .improver import open_definition_pr

    data = json.loads((run_dir / "results.json").read_text())
    tol = f.spec.benchmarks.gate.quality_tolerance
    best = winner(data, tol)
    if best == "current" or best not in [v["name"] for v in data["variants"]]:
        return {"status": "kept", "winner": best, "detail": "the current definition already wins"}
    if data.get("scripted") and not allow_fake:
        return {
            "status": "refused",
            "winner": best,
            "detail": "scripted-model results measure cost only (quality is equal by construction); promotion needs a"
            " benchmark with real model calls",
        }
    edits = promotion_edits(f, data, best)
    s = data["summary"]
    rows = "\n".join(
        f"| {n} | {v['quality']:.3f} | ${v['cost_per_case_usd']:.4f} | {v['cases']} |" for n, v in s.items()
    )
    title = f"Benchmark: make {best} the default for {data['stage']}"
    body = (
        f"## {title}\n\nSuite `{data['suite']}`, run `{data['run_id']}` "
        f"({'scripted model' if data.get('scripted') else ', '.join(data['harness'])}).\n\n"
        "| Variant | Quality | Cost per case | Cases |\n|---|---|---|---|\n" + rows + "\n\n"
        f"Rule: the best quality wins; within {tol:g} of it, the cheapest. **{best}** "
        f"is within {tol:g} of the best quality at ${s[best]['cost_per_case_usd']:.4f} per case vs "
        f"${s['current']['cost_per_case_usd']:.4f} for the current definition.\n\n"
        "_Opened by `factory bench promote`. A person merges it._"
    )
    if dry_run:
        return {"status": "dry-run", "winner": best, "edits": edits, "title": title}
    return open_definition_pr(
        f,
        workspace,
        githost,
        key=f"bench-promote-{data['run_id']}",
        branch=f"bench/{data['suite']}-{best}",
        edits=edits,
        title=title,
        body_for=lambda stat: body + f"\n\n```\n{stat.strip()}\n```",
        message=f"{title}\n\nBenchmark run {data['run_id']}.",
    ) | {"winner": best}
