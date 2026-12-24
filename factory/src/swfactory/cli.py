"""`factory` command line.

factory validate                                  check every file in the factory definition
factory tracker create --title T [--desc D] [--reporter R] [--type Story] [--assign]
factory tracker comment KEY --author R "text"     reply on a ticket as a person (local tracker)
factory tracker show KEY | list                   read the local tracker
factory tick                                      one poll + advance cycle
factory run [--interval MIN]                      the poller loop (default: tracker.poll_minutes)
factory status [KEY]                              tickets, or one ticket's history, runs and cost
factory pause [KEY] | resume [KEY] | stop         control the line
factory trust show | set USER LEVEL [--repo R]    per user × repo plan-approval trust
factory score KEY | --backfill [--scorer S]       run the scorers on one run, or re-score every past run
factory metrics [--json]                          delivery, clarification, scorer and learning metrics
factory lessons list [--status S] | approve ID | retire ID
factory retro KEY                                 run the Lead's retro on a ticket now
factory improve [--dry-run] [--scorer S]          open improver PRs against the factory repo from low scores
factory clarify-level [CREATOR REPO TYPE LEVEL] [--unpin]   show or pin clarification levels (C0/C1/C2)
factory bench case KEY | list | run SUITE [--yes] | gate --pr N [--no-comment] | promote RUN [--dry-run]
factory start KEY | --title T [--desc D] [--reporter R]    start a ticket (assign it to the bot)
factory steer KEY "note"                          a note the ticket's next agent reads
factory handoff KEY · factory resume KEY --handoff   hand a ticket to your own Claude Code session and back
factory report KEY                                the ticket's final report
factory kb add FILE... | list | search "TEXT" | rm N | assign N | reindex   a project's documents (--project ID)
factory kb space [KEY | --off] | sync              a project's Confluence space, and reading it now
factory console [--port 8787] [--run]             the local console (and, with --run, the runner)
factory mcp                                       the MCP server over stdio (see ../.mcp.json)
factory map [--project P] [--refresh] [--who "GET /x"] [--json]   what the repos serve and who calls whom
factory decision [list] | add --title T --context C | activate ID | retire ID [--project P]   what the team decided
factory knowledge-mcp --project P                 the project's map, decisions and documents over MCP, on their own
factory security scan [--repo R] [--no-review] [--max-usd N] [--fail-on S] | findings | dismiss ID --reason R |
                file ID | export [--format md|json|sarif]   source review and scanners
factory redteam run [--plant P] [--no-file] | verify FINDING | status   red team on an isolated staging replica
factory redteam browser --api URL --frontend URL   cross-site scripting proofs in a real browser (localhost only)
factory mission KEY [--recheck | --refile CHILD]  a mission's milestones and children; re-run checks or refile a child
factory charter [list] | beat NAME | pause NAME | resume NAME   charter managers (standing goals on a heartbeat)
factory ready [REPO...]                            is a repo ready for the factory, and what is missing
factory sentry add "TITLE" [--culprit C] | list    the local Sentry stand-in (no Sentry project yet)
factory demo init | seed | merge KEY | rehearse [--runs 2]   the isolated demo instance (FACTORY_INSTANCE)
factory recipe [list] | run NAME | retire NAME | enable NAME   automation recipes (the chore lane)
factory comment KEY KIND VERSION "text" [--line N] [--type change|question|blocker]   comment on an artifact
factory exec STATION --ticket KEY [--state DB] [--runs DIR]   run one station headless (CI-native mode)
factory release [list] | exercise [--plant P]      releases and incidents; a canary drill on staging
factory hooks [list [KEY]] | retry KEY | note KEY "rollout, backfill, rollback"   policy hooks and blocked moves
"""

from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import time
from pathlib import Path

from swf_records import KINDS, dump

from . import alerts, bench, clarify, db, improver, kb_cli, scoring, trust
from . import metrics as M
from .config import FactoryConfigError, load_factory, validate
from .githost import GhCli
from .harness import DailyBudgetExceeded, HarnessContext, make_harness
from .lessons import Lessons
from .orchestrator import Orchestrator
from .tracker import LocalTracker, make_tracker


def _root(args) -> Path:
    return Path(args.root).resolve()


def _setup(args):
    f = load_factory(_root(args))
    con = db.connect(f.path(f.spec.paths.state_db))
    return f, con


def _orch(args) -> Orchestrator:
    f, con = _setup(args)
    return Orchestrator(f, con, make_tracker(f), make_harness(f), notify=alerts.Alerts(f))


def _runner_orch(args) -> Orchestrator:
    return with_workers(_orch(args))


def with_workers(orch: Orchestrator) -> Orchestrator:
    """Let the runner spawn worker Orchestrators (own DB connection and tracker, shared model harness) when
    `concurrency` > 1 (SCL-1)."""
    f, harness = orch.f, orch.ctx.harness

    def spawn() -> Orchestrator:
        return Orchestrator(f, db.connect(f.path(f.spec.paths.state_db)), make_tracker(f), harness, notify=orch.notify)

    orch.spawn = spawn
    return orch


def cmd_validate(args) -> int:
    problems = validate(_root(args))
    if not problems:
        problems = bench.check_definitions(load_factory(_root(args)))
    if problems:
        print(f"factory validate: {len(problems)} problem(s)")
        for p in problems:
            print(f"  - {p}")
        return 1
    f = load_factory(_root(args))
    print(
        f"factory validate: OK ({len(f.blueprint.states)} states, {len(f.blueprint.transitions)} transitions,"
        f" {len(f.agents)} agents, {len(f.tools)} tools, {len(f.skills)} skills)"
    )
    return 0


def _local(args) -> LocalTracker:
    f = load_factory(_root(args))
    if f.spec.tracker.kind != "local":
        sys.exit("factory tracker works on the local stand-in tracker only (tracker.kind is not 'local')")
    return LocalTracker(f.path(f.spec.paths.tracker_db), bot=f.spec.tracker.bot)


def cmd_tracker(args) -> int:
    tr = _local(args)
    if args.tcmd == "create":
        f = load_factory(_root(args))
        issue = tr.create(
            args.project or f.spec.tracker.projects[0],
            args.title,
            args.desc or "",
            args.reporter,
            args.type,
            assignee=tr.bot if args.assign else None,
        )
        print(issue.key)
    elif args.tcmd == "comment":
        c = tr.add_comment(args.key, args.text, author=args.author)
        print(f"{args.key} comment {c.id}")
    elif args.tcmd == "assign":
        tr.assign(args.key, tr.bot)
        print(f"{args.key} assigned to {tr.bot}")
    elif args.tcmd == "show":
        i = tr.get_issue(args.key)
        print(
            f"{i.key} [{i.issue_type}] {i.title}\nstatus: {i.status} · reporter: {i.reporter} · assignee: "
            f"{i.assignee}\n\n{i.description}\n"
        )
        for c in tr.comments(args.key):
            print(f"--- {c.author} · {time.strftime('%Y-%m-%d %H:%M', time.localtime(c.created))}\n{c.body}\n")
    elif args.tcmd == "list":
        for i in tr.all_issues():
            print(f"{i.key:<10} {i.status:<22} {i.assignee or '-':<12} {i.title}")
    return 0


def cmd_tick(args) -> int:
    print(json.dumps(_runner_orch(args).tick()))
    return 0


def run_loop(orch: Orchestrator, interval_s: float, stopping: dict, log=print) -> None:
    """The one runner: tick, then sleep until the interval passes or someone sets `wake` (a new ticket, a reply
    from the console or MCP, a steering note). Writes a heartbeat the console and MCP status show."""
    db.set_control(orch.con, "stop", "0")
    while not stopping["now"] and db.get_control(orch.con, "stop") != "1":
        db.set_control(orch.con, "wake", "0")
        db.set_control(orch.con, "runner_heartbeat", str(time.time()))
        log(time.strftime("%H:%M:%S"), json.dumps(orch.tick()))
        deadline = time.time() + interval_s
        while time.time() < deadline and not stopping["now"] and db.get_control(orch.con, "stop") != "1":
            db.set_control(orch.con, "runner_heartbeat", str(time.time()))
            if db.get_control(orch.con, "wake") == "1":
                break
            time.sleep(1)


def cmd_run(args) -> int:
    orch = _runner_orch(args)
    interval = (args.interval or orch.f.spec.tracker.poll_minutes) * 60
    db.set_control(orch.con, "step_delay", str(args.step_delay or 0))  # every start sets it: pacing never sticks
    stopping = {"now": False}
    signal.signal(signal.SIGINT, lambda *_: stopping.update(now=True))
    signal.signal(signal.SIGTERM, lambda *_: stopping.update(now=True))
    print(f"factory run: polling every {interval / 60:g} min, waking at once on new work (Ctrl-C to stop)")
    run_loop(orch, interval, stopping, log=lambda *a: print(*a, flush=True))
    print("factory run: stopped")
    return 0


def cmd_status(args) -> int:
    f, con = _setup(args)
    if not args.key:
        rows = con.execute("SELECT key, state, round, work_type, size, title FROM tickets ORDER BY created_at")
        for r in rows:
            cost = db.spent_usd(con, r["key"])
            print(f"{r['key']:<10} {r['state']:<24} ${cost:6.3f}  {r['work_type'] or '':<14} {r['title']}")
        paused = db.get_control(con, "paused") == "1"
        print(f"\nline: {'PAUSED' if paused else 'running'}")
        return 0
    t = con.execute("SELECT * FROM tickets WHERE key = ?", (args.key,)).fetchone()
    if t is None:
        print(f"no ticket {args.key}")
        return 1
    print(
        f"{t['key']} · {t['state']} · {t['work_type']} {t['size']} · round {t['round']}"
        f" · ${db.spent_usd(con, t['key']):.4f}"
    )
    print("\ntransitions:")
    for r in con.execute("SELECT * FROM transitions WHERE ticket = ? ORDER BY id", (args.key,)):
        print(
            f"  {time.strftime('%m-%d %H:%M:%S', time.localtime(r['at']))}  {r['from_state'] or '·':<22} -> "
            f"{r['to_state']:<22} {r['why']}"
        )
    print("\nruns:")
    for r in con.execute("SELECT * FROM runs WHERE ticket = ? ORDER BY id", (args.key,)):
        print(
            f"  {r['agent']:<5} {r['stage']:<8} #{r['attempt']} {r['model']:<18} in {r['tokens_in']:>6} out "
            f"{r['tokens_out']:>5} cached {r['tokens_cached']:>5}  ${r['cost_usd']:.4f}  {r['status']}"
        )
    preds = con.execute("SELECT * FROM predictions WHERE ticket = ? ORDER BY round, qno", (args.key,)).fetchall()
    if preds:
        print("\nsealed predictions (never posted):")
        for p in preds:
            res = "-" if p["matched"] is None else ("match" if p["matched"] else "miss")
            print(
                f"  r{p['round']}q{p['qno']} conf {p['confidence']:.2f} {res:<5} {'LEADING ' if p['leading'] else ''}"
                f"{p['question']}\n           predicted: {p['predicted']}"
                + (f"\n           actual:    {p['actual']}" if p["actual"] else "")
            )
    return 0


def cmd_control(args) -> int:
    f, con = _setup(args)
    if args.cmd == "stop":
        db.set_control(con, "stop", "1")
        print("stop requested: `factory run` exits after the current tick")
    elif args.key and args.cmd == "pause":
        con.execute("UPDATE tickets SET paused = 1 WHERE key = ?", (args.key,))
        print(f"{args.key} paused")
    elif args.key and args.cmd == "resume" and getattr(args, "handoff", False):
        print(f"{args.key} back from the handoff, now in {_orch(args).resume_handoff(args.key)}")
        db.set_control(con, "wake", "1")
    elif args.key and args.cmd == "resume":
        print(f"{args.key} resumed in state {_orch(args).resume(args.key, here=getattr(args, 'here', False))}")
        db.set_control(con, "wake", "1")
    else:
        db.set_control(con, "paused", "1" if args.cmd == "pause" else "0")
        print(f"line {'paused' if args.cmd == 'pause' else 'resumed'}")
    return 0


def cmd_budget(args) -> int:
    """Raise a ticket's hard budget (then `factory resume KEY`), or set the daily cap over every agent call."""
    f, con = _setup(args)
    if args.daily is not None:
        db.set_control(con, "budget_daily", str(args.daily))
        db.event(con, None, "budget_daily_set", time.time(), daily=args.daily)
        print(f"daily cap set to ${args.daily:g} (factory.yaml says ${f.spec.budget_usd.get('daily', 0):g})")
    if args.key:
        orch = _orch(args)
        t = orch.ticket(args.key)
        hard = float(t.flags.get("budget_hard") or f.spec.budget_usd["hard"]) + (args.add or 0)
        orch.set_flags(t, budget_hard=hard)
        db.event(con, args.key, "budget_raised", time.time(), hard=hard)
        print(f"{args.key}: hard budget ${hard:g}, spent ${db.spent_usd(con, args.key):.2f}")
    if args.daily is None and not args.key:
        spent = con.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM runs WHERE started_at >= ?", (time.time() - 86400,))
        cap = db.get_control(con, "budget_daily") or f.spec.budget_usd.get("daily")
        print(f"last 24h: ${spent.fetchone()[0]:.2f} of a ${float(cap or 0):g} daily cap")
    return 0


def cmd_runs(args) -> int:
    """`factory runs prune`: old run folders, as a dry run unless --apply (OPS-1)."""
    from .retention import prune

    f, con = _setup(args)
    days = args.days if args.days is not None else f.spec.runs_retention_days
    out = prune(con, f.path(f.spec.paths.runs), f.root, days, time.time(), apply=args.apply)
    verb = "removed" if out["applied"] else "would remove (dry run; --apply to delete)"
    print(
        f"{verb}: {out['runs']} run folders older than {days:g} days, {out['bytes'] / 1e6:.1f} MB;"
        f" kept {out['protected']} that benchmark cases or open improver PRs use"
    )
    return 0


def cmd_backup(args) -> int:
    """Copy the state and tracker databases with SQLite's online backup (safe while the runner writes) (OPS-2)."""
    import sqlite3

    f, _ = _setup(args)
    dest = Path(args.to or f.path(".factory-backups.nosync")) / time.strftime("%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("state_db", "tracker_db"):
        src = f.path(getattr(f.spec.paths, name))
        if not src.exists():
            continue
        with sqlite3.connect(str(src)) as a, sqlite3.connect(str(dest / src.name)) as b:
            a.backup(b)
        print(f"{name}: {dest / src.name}")
    if args.keep:
        old = sorted((p for p in dest.parent.iterdir() if p.is_dir()), reverse=True)[args.keep :]
        for p in old:
            for x in p.iterdir():
                x.unlink()
            p.rmdir()
    print(f"run records are files: copy {f.path(f.spec.paths.runs)} with your usual backup tool")
    return 0


def cmd_hold(args) -> int:
    f, con = _setup(args)
    held = {x for x in db.get_control(con, "hold").split(",") if x}
    for st in args.states:
        if st not in f.blueprint.states:
            print(f"no state {st!r} in the blueprint")
            return 1
    held = (held - set(args.states)) if args.release else (held | set(args.states))
    db.set_control(con, "hold", ",".join(sorted(held)))
    print("held states: " + (", ".join(sorted(held)) or "none"))
    return 0


def cmd_trust(args) -> int:
    f, con = _setup(args)
    if args.tcmd == "set":
        repo = args.repo or next(iter(f.spec.repos))
        refusal = trust.override(con, args.user, repo, args.level, time.time(), f.spec.trust, by="operator")
        print(refusal or f"{args.user} on {repo}: {args.level}")
        return 1 if refusal else 0
    for r in con.execute("SELECT * FROM trust ORDER BY user, repo"):
        print(f"{r['user']:<16} {r['repo']:<20} {r['level']}  streak {r['streak']}  L1 tickets {r['l1_tickets']}")
    for r in con.execute("SELECT * FROM trust_log ORDER BY id DESC LIMIT 10"):
        print(f"  log: {r['user']} {r['repo']} {r['from_level']} -> {r['to_level']} ({r['why']})")
    return 0


def _ctx(args) -> tuple[Orchestrator, HarnessContext]:
    orch = _orch(args)
    return orch, orch.ctx


def _fmt(score) -> str:
    return "  n/a" if score is None else f"{score:5.2f}"


def cmd_score(args) -> int:
    orch, ctx = _ctx(args)
    only = [args.scorer] if args.scorer else None
    if args.backfill:
        results = scoring.backfill(ctx, orch.tracker, only)
    elif args.key:
        results = {args.key: scoring.score_ticket(ctx, orch.tracker, args.key, only)}
    else:
        print("give a ticket key or --backfill")
        return 1
    for key, rows in results.items():
        print(key)
        for r in rows:
            mark = "-" if r["passed"] is None else ("pass" if r["passed"] else "FAIL")
            print(f"  {r['scorer']:<20} {_fmt(r['score'])}  {mark:<4}  {(r.get('reason') or '')[:90]}")
    return 0


def cmd_metrics(args) -> int:
    f, con = _setup(args)
    m = M.compute(con)
    if args.json:
        print(json.dumps(m, indent=2, default=str))
        return 0
    per = m.pop("per_ticket")
    for k in (
        "tickets",
        "merged",
        "cost_per_merged_pr_usd",
        "revert_rate",
        "human_touches_per_pr",
        "clarification_rounds_per_ticket",
        "rework_loops_per_ticket",
        "questions_per_ticket",
        "time_to_spec_h",
        "assumption_correction_rate",
        "scorer_cost_usd",
    ):
        print(f"{k:<34} {m[k]}")
    print("cycle time (median hours):")
    for k, v in m["cycle_time_h"].items():
        print(f"  {k:<32} {v}")
    print("scorers:")
    for name, s in m["scorers"].items():
        print(f"  {name:<20} pass {s['pass_rate']:.0%}  mean {s['mean_score']:.2f}  runs {s['runs']}  ${s['cost_usd']}")
    print(f"lessons: {m['lessons']}")
    for pr in m["improver_prs"]:
        print(f"improver: [{pr['status']}] {pr['scorer']}: {pr['title']} {pr['pr_url'] or ''}")
    print(f"({len(per)} tickets; --json for every ticket)")
    return 0


def cmd_lessons(args) -> int:
    f, con = _setup(args)
    ls = Lessons(con, f.spec.lessons)
    if args.lcmd in ("approve", "retire"):
        status = "live" if args.lcmd == "approve" else "retired"
        if not con.execute("SELECT 1 FROM lessons WHERE id = ?", (args.id,)).fetchone():
            print(f"no lesson {args.id}")
            return 1
        if args.lcmd == "approve":
            ls.approve(args.id, "operator", time.time())
        else:
            ls.set_status(args.id, status, "retired by the operator", time.time())
        print(f"lesson L{args.id}: {status}")
        return 0
    q = "SELECT * FROM lessons" + (" WHERE status = ?" if args.status else "") + " ORDER BY id"
    for r in con.execute(q, (args.status,) if args.status else ()):
        scope = r["creator"] or r["repo"] or "global"
        print(
            f"L{r['id']:<4} {r['status']:<8} {r['kind']:<9} {scope:<14} helped {r['helped']} used {r['used']}  "
            f"{r['text'][:80]}"
        )
    print(f"counts: {ls.counts()}")
    return 0


def cmd_retro(args) -> int:
    orch = _orch(args)
    print(json.dumps(orch.retro(orch.ticket(args.key))))
    return 0


def cmd_improve(args) -> int:
    orch, ctx = _ctx(args)
    results = improver.improve(ctx, orch.workspace, GhCli(), dry_run=args.dry_run, only=args.scorer)
    if not results:
        print("nothing to improve: no new failing scores in the window")
    for r in results:
        print(f"[{r['status']}] {r['scorer']}: {r['title']} ({', '.join(r['tickets'])}) {r.get('pr_url') or ''}")
        if r.get("detail"):
            print(f"  {r['detail']}")
    return 0


def cmd_clarify_level(args) -> int:
    f, con = _setup(args)
    spec = f.spec.clarification
    if args.creator:
        if not (args.repo and args.type and args.level):
            print("usage: factory clarify-level CREATOR REPO TYPE C0|C1|C2 [--unpin]")
            return 1
        clarify.set_level(
            con,
            args.creator,
            args.repo,
            args.type,
            args.level,
            "pinned by the operator",
            time.time(),
            spec,
            pin=not args.unpin,
        )
        print(f"{args.creator} · {args.repo} · {args.type}: {args.level}{'' if args.unpin else ' (pinned)'}")
        return 0
    for r in con.execute("SELECT * FROM clarify_profile ORDER BY creator, repo, work_type"):
        rate = f"{r['window_hits']}/{r['window_total']}" if r["window_total"] else "-"
        print(
            f"{r['creator']:<14} {r['repo']:<18} {r['work_type']:<15} {r['level']}{' pinned' if r['pinned'] else ''}"
            f"  hits {rate}  corrected {r['corrected']}  clean@C1 {r['c1_clean']}"
        )
    for r in con.execute("SELECT * FROM clarify_log ORDER BY id DESC LIMIT 10"):
        print(f"  log: {r['creator']} {r['work_type']} {r['from_level']} -> {r['to_level']} ({r['why']})")
    return 0


def cmd_bench(args) -> int:
    orch = _orch(args)
    f, con = orch.f, orch.con
    gh = GhCli()
    if args.bcmd == "case":
        case = bench.build_case(f, con, gh, orch.workspace, args.key)
        print(
            f"{bench.save_case(f, case)}: base {case['base_sha'][:10]}, oracle {len(case['oracle_tests'])} test file(s)"
        )
        return 0
    if args.bcmd == "list":
        for c in bench.list_cases(f):
            print(f"case  {c['key']:<10} {c['title']}  (oracle: {', '.join(c['oracle_tests'])})")
        for p in sorted((bench.bench_dir(f) / "suites").glob("*.yaml")):
            s = bench.load_suite(f, p.stem)
            print(f"suite {s.name:<18} stage {s.stage:<9} variants {', '.join(s.variants)}")
        return 0
    if args.bcmd == "run":
        data = bench.run_suite(f, con, args.suite, yes=args.yes)
        for n, v in data["summary"].items():
            print(f"{n:<14} quality {v['quality']:.3f}  ${v['cost_per_case_usd']:.4f}/case  ({v['cases']} cases)")
        print(f"winner (best quality, then cheapest): {bench.winner(data)}")
        if data["scripted"]:
            print("scripted model: quality is equal by construction; this run measures cost only")
        print(data["report"])
        return 0
    if args.bcmd == "gate":
        si = f.spec.self_improvement
        shas = gh.pr_shas(si.repo_url, args.pr)
        key = f"gate-{args.pr}"
        wt = orch.workspace.checkout(key, si.repo_url, si.base, branch=f"bench/{key}", start=shas["head_sha"])
        main_wt = orch.workspace.checkout(  # the PR's base, not today's main: later merges must not leak in
            f"{key}-main", si.repo_url, si.base, branch=f"bench/{key}-main", start=shas["base_sha"]
        )
        try:
            prefix = si.subdir.rstrip("/") + "/"
            changed = [
                x.removeprefix(prefix)
                for x in orch.workspace.files_between(si.repo_url, shas["base_sha"], shas["head_sha"])
                if x.startswith(prefix)
            ]
            verdict = bench.gate(f, con, main_wt / si.subdir, wt / si.subdir, changed)
        finally:
            orch.workspace.remove(key, si.repo_url)
            orch.workspace.remove(f"{key}-main", si.repo_url)
        body = bench.gate_comment(verdict, f)
        print(body)
        if not args.no_comment:
            gh.comment(si.repo_url, args.pr, body)
        return 0 if verdict["pass"] is not False else 1
    if args.bcmd == "promote":
        run_dir = Path(args.run) if Path(args.run).exists() else f.path(f.spec.benchmarks.out) / args.run
        res = bench.promote(f, con, run_dir, orch.workspace, gh, allow_fake=args.allow_fake, dry_run=args.dry_run)
        print(json.dumps(res, indent=2, default=str))
        return 0 if res["status"] in ("open", "kept", "dry-run") else 1
    return 1


def _ops(args):
    from .service import Operator

    return Operator(load_factory(_root(args)))


def cmd_start(args) -> int:
    r = _ops(args).start_ticket(
        key=args.key, title=args.title, description=args.desc or "", reporter=args.reporter, source="cli"
    )
    print(json.dumps(r, indent=2))
    return 0 if r["ok"] else 1


def cmd_steer(args) -> int:
    print(json.dumps(_ops(args).steer(args.key, args.note, by=args.by), indent=2))
    return 0


def cmd_guard(args) -> int:
    text = sys.stdin.read() if args.text == "-" else args.text
    r = _ops(args).guard_preview(text)
    print(r["masked"])
    print(f"-- masked: {r['counts'] or 'nothing'}", file=sys.stderr)
    return 0


def cmd_ready(args) -> int:
    """Check whether repos are ready for the factory (reads the default branch, runs nothing in it)."""
    from . import projects, readiness

    f, con = _setup(args)
    projects.apply_repos(f, con)
    unknown = [r for r in args.repo if r not in f.spec.repos]
    if unknown:
        sys.exit(f"no repo called {', '.join(unknown)}; the factory knows {', '.join(f.spec.repos) or 'none'}")
    worst = 0
    for name in args.repo or f.spec.repos:
        r = readiness.run(f, con, name)
        word = {"ready": "ready", "gaps": "ready, with gaps", "blocked": "NOT READY", "unknown": "unknown"}[r["level"]]
        print(f"{name}: {word} ({r['passed']} of {r['total']})" if r["total"] else f"{name}: {r['error']}")
        for i in r["items"]:
            print(f"  [{'x' if i['ok'] else ' '}] {i['title']}" + ("" if i["ok"] else f": {i['why']} {i['fix']}"))
        if r["suggested_profile"]:
            print(f"\nA starting .factory/profile.yaml (check it before you commit it):\n\n{r['suggested_profile']}")
        worst = max(worst, r["level"] in ("blocked", "unknown"))
    return worst


def cmd_hooks(args) -> int:
    ops = _ops(args)
    if args.hcmd == "retry":
        print(json.dumps(ops.retry_hooks(args.key, by=args.by), indent=2))
        return 0
    if args.hcmd == "note":
        print(json.dumps(ops.tpm_note(args.key, args.note, by=args.by), indent=2))
        return 0
    view = ops.hooks(getattr(args, "key", None))
    for h in view["declared"]:
        mode = "blocking" if h["blocking"] else "advisory"
        print(f"{h['scope']:<26} {h['name']:<28} {mode:<9} {json.dumps(h['trigger'])} {','.join(h['paths'])}")
    for b in view["held"]:
        print(f"HELD {b['key']} at {b['from']} -> {b['to']}: {b['reason']}")
    for r in view["runs"][:20]:
        where = r["detail"].get("path") or f"{r['detail'].get('from')} -> {r['detail'].get('to')}"
        print(f"  {r['ticket']:<9} {r['hook']:<28} {'pass' if r['ok'] else 'FAIL'}  {where}")
    return 0


def cmd_mission(args) -> int:
    if args.refile:
        print(json.dumps(_ops(args).mission_refile(args.key, args.refile), indent=2))
        return 0
    if args.recheck:
        print(_orch(args).recheck_mission(args.key))
        return 0
    v = _ops(args).mission(args.key)
    if "milestones" not in v:
        print(v["error"])
        return 1
    for m in v["milestones"]:
        print(f"{m['id']}  {m['status']:<8} {m['title']}  (sealed: {m['sealed'].get('status', '-')})")
        for c in v["children"]:
            if c["milestone"] == m["id"]:
                after = f" after {','.join(c['depends_on'])}" if c["depends_on"] else ""
                print(
                    f"    {c['id']}  {c['ticket'] or '(not filed)':<9} {c['state'] or c['status']:<16}"
                    f" {c['title']}{after}"
                )
    return 0


def cmd_charter(args) -> int:
    ops = _ops(args)
    if args.ccmd in ("pause", "resume"):
        print(json.dumps(ops.charter_set(args.name, args.ccmd == "resume"), indent=2))
        return 0
    if args.ccmd == "beat":
        orch = _orch(args)
        with orch.lease() as holder:
            if holder:
                print(f"the line is busy ({holder}); the runner beats due charters itself")
                return 1
            print(json.dumps(orch.charter_beat(args.name), indent=2))
        return 0
    for c in ops.charters():
        met = sum(1 for o in c["objectives"] if o.get("met"))
        print(
            f"{c['name']:<20} {c['status']:<10} every {c['heartbeat_min']}m  {met}/{len(c['objectives'])} met"
            f"  beats={c['beats']}  tickets={len(c['tickets'])}  {c['title']}"
        )
        if c["paused_reason"]:
            print(f"    paused: {c['paused_reason']}")
    return 0


def cmd_sentry(args) -> int:
    from .sentry import make_sentry

    if args.scmd == "add":
        print(json.dumps(_ops(args).sentry_add(args.title, args.culprit), indent=2))
        return 0
    f, con = _setup(args)
    for i in make_sentry(f, con, time.time).issues(args.query):
        print(f"{i['id']:>5}  {i['count']:>4}x  {i['title']}  ({i['culprit']})")
    return 0


def cmd_demo(args) -> int:
    from . import demo
    from .config import instance_dir, load_factory
    from .tracker import make_tracker

    root = Path(_root(args)).resolve()
    source = "https://github.com/kavan0910/pilot-tasktracker"
    if args.dcmd == "rehearse":
        results = []
        for i in range(args.runs):
            inst = (
                Path(args.instance).resolve()
                if args.instance
                else (root / f".factory-rehearsal-{int(time.time())}-{i + 1}.nosync")
            )
            results.append(demo.rehearse(root, inst, source))
        print(
            json.dumps(
                [{k: r[k] for k in ("instance", "ticket", "clean", "total_s", "sealed_caught")} for r in results],
                indent=2,
            )
        )
        return 0 if all(r["clean"] for r in results) else 1
    inst = instance_dir()
    if inst is None:
        print("set FACTORY_INSTANCE to the demo directory (e.g. FACTORY_INSTANCE=.factory-demo.nosync)")
        return 2
    if args.dcmd == "init":
        print(json.dumps(demo.init(inst, source), indent=2))
        return 0
    f = load_factory(root)
    con = db.connect(f.path(f.spec.paths.state_db))
    if args.dcmd == "merge":
        print(json.dumps(demo.merge(f, con, args.key), indent=2))
        return 0
    offset = {"s": 0.0}
    start = time.time() - 10 * 86400
    clock = lambda: start + offset["s"]  # noqa: E731  (seeded days: the dashboards show history)
    orch = Orchestrator(f, con, make_tracker(f, clock=clock), make_harness(f), clock=clock)
    print(json.dumps(demo.seed(orch, offset), indent=2))
    return 0


def cmd_recipe(args) -> int:
    if args.rc in ("retire", "enable"):
        print(json.dumps(_ops(args).recipe_set(args.name, args.rc == "enable"), indent=2))
        return 0
    if args.rc == "run":
        orch = _orch(args)
        with orch.lease() as holder:
            if holder:
                print(f"the line is busy ({holder}); try again in a moment")
                return 1
            print(json.dumps(orch.run_recipe(args.name), indent=2))
        db.set_control(orch.con, "wake", "1")  # the runner picks up a filed chore now, not at its next poll
        return 0
    for r in _ops(args).recipes():
        last = r["runs"][0] if r["runs"] else None
        print(
            f"{r['name']:<20} {r['kind']:<7} every {r['every_h']:g}h  {r['status']:<9} "
            f"{(last['outcome'] + ' ' + (last['ticket'] or '')) if last else 'never run'}"
        )
    return 0


def cmd_comment(args) -> int:
    print(
        json.dumps(
            _ops(args).comment_artifact(args.key, args.kind, args.version, args.line, args.type, args.text, by=args.by),
            indent=2,
        )
    )
    return 0


def cmd_exec(args) -> int:
    """CI-native mode: run one station for one ticket, headless, recording to the given (or usual) run store."""
    from .config import load_factory

    f = load_factory(_root(args))
    if args.state:
        f.spec.paths.state_db = args.state
    if args.runs:
        f.spec.paths.runs = args.runs
    con = db.connect(f.path(f.spec.paths.state_db))
    orch = Orchestrator(f, con, make_tracker(f), make_harness(f))
    t = orch.ticket(args.ticket)
    if t.state != args.station:
        print(json.dumps({"ok": False, "error": f"{args.ticket} is at {t.state}, not {args.station}"}))
        return 2
    with orch.lease() as holder:
        if holder:
            print(json.dumps({"ok": False, "error": f"the line is busy ({holder})"}))
            return 1
        db.event(
            con, args.ticket, "exec", time.time(), station=args.station, source=os.environ.get("CI") and "ci" or "cli"
        )
        orch.step(args.ticket)
    after = orch.ticket(args.ticket)
    print(
        json.dumps(
            {
                "ok": True,
                "ticket": args.ticket,
                "from": args.station,
                "to": after.state,
                "verify": after.flags.get("verify") if args.station == "verify" else None,
            },
            default=str,
        )
    )
    return 0


def cmd_release(args) -> int:
    if args.rcmd == "exercise":
        from .release import exercise

        orch = _orch(args)
        print(json.dumps(exercise(orch.f, orch.workspace, args.plant, args.journeys), indent=2, default=str))
        return 0
    ops = _ops(args)
    for r in ops.releases():
        rate = f"{r['error_rate']:.1%}" if r["error_rate"] is not None else "-"
        print(
            f"release {r['id']:<4} {r['status']:<12} {r['ticket']:<9} {r['sha'][:8]}  errors {rate:<6}"
            f" p95 {r['p95_ms'] or '-'} ms  {'; '.join(r['breach'])}"
        )
    for i in ops.incidents():
        mttr = f"MTTR {i['mttr_h'] * 60:.0f} min" if i["mttr_h"] is not None else ""
        print(
            f"incident #{i['id']:<3} {i['status']:<9} {i['title']}  cause {i['cause_ticket']}  fix {i['hotfix_ticket']}"
            f"  {mttr}"
        )
    return 0


def cmd_design(args) -> int:
    from . import design

    f, con = _setup(args)
    if con.execute("SELECT 1 FROM tickets WHERE key = ?", (args.key,)).fetchone() is None:
        print(f"no ticket {args.key}", file=sys.stderr)
        return 1
    try:
        index = design.add(f, args.key, [Path(p) for p in args.files])
    except (design.DesignError, OSError) as e:
        print(e, file=sys.stderr)
        return 1
    for i in index["images"]:
        print(f"{i['type']:<11} {i['from']}")
    if not f.spec.design.images:
        print("Stored, but not used: set design.images to true in factory.yaml.")
        print("A picture is not masked for personal data before a model sees it.")
    return 0


def cmd_flag(args) -> int:
    ops = _ops(args)
    if args.fcmd == "resume":
        try:
            print(json.dumps(ops.resume_flag(args.repo, args.name, by="cli"), indent=2))
        except (KeyError, ValueError) as e:
            print(e.args[0], file=sys.stderr)
            return 1
        return 0
    rows = ops.feature_flags()
    for r in rows:
        print(f"{r['repo']}  {r['name']:<28} {r['status']:<8} {r['percent']:>3}%  {r['ticket']:<9} {r['why']}".rstrip())
    if not rows:
        print("No feature flags yet.")
    return 0


def cmd_report(args) -> int:
    r = _ops(args).report(args.key)
    print(r["report"] or json.dumps(r, indent=2, default=str))
    return 0


def cmd_handoff(args) -> int:
    path = _orch(args).handoff(args.key, by=args.by)
    print(f"{args.key} handed off. Work in its worktree with your own Claude Code session:\n\n  cd {path} && claude\n")
    print(f"Read .factory-handoff/HANDOFF.md there; when done: factory resume {args.key} --handoff")
    return 0


def cmd_mcp(args) -> int:  # pragma: no cover - stdio loop
    from .mcp_server import main as serve

    serve(_root(args))
    return 0


def cmd_map(args) -> int:
    """What the project's repos serve and who calls whom. --refresh reads their default branches now."""
    from . import projects
    from .knowledge import system_map as sm

    f, con = _setup(args)
    projects.apply_repos(f, con)
    names = projects.project_repo_names(con, args.project)
    if not con.execute("SELECT 1 FROM projects WHERE id = ?", (args.project,)).fetchone():
        sys.exit(f"no project called {args.project}")
    if args.refresh:
        for n in names:
            if n in f.spec.repos:
                spec = f.spec.repos[n]
                sm.refresh(con, n, spec.url, spec.default_branch, sm.stores_of(f), time.time())
    scope = sm.Scope(con, args.project)
    if args.who:
        view = scope.who_uses(args.who)
        print(json.dumps(view, indent=2))
        return 0
    view = scope.view()
    if args.json:
        print(json.dumps(view, indent=2))
        return 0
    for c in view["components"]:
        print(f"{c['repo']} ({c['kind'] or 'unknown kind'}, at {(c['sha'] or 'never read')[:12]}): {c['purpose']}")
        for r in c["routes"]:
            print(f"  {r['op']:<48} {r['source']}{'' if r['exact'] else ', address is a guess'}")
    for u in view["uses"]:
        if u["caller"] != u["provider"]:
            print(f"{u['caller']} -> {u['provider']}: {u['op']} ({u['source']})")
    for x in view["not_known"]:
        print(f"not known: {x}")
    return 0


def cmd_records(args) -> int:
    """What the factory knows, as records another tool can read. Findings are private: they go to you, and nowhere."""
    from . import projects, records

    f, con = _setup(args)
    projects.apply_repos(f, con)
    if not con.execute("SELECT 1 FROM projects WHERE id = ?", (args.project,)).fetchone():
        sys.exit(f"no project called {args.project}")
    repos = projects.project_repo_names(con, args.project)
    if args.kind == "component":
        out = records.components(con, args.project)
    elif args.kind == "decision":
        out = records.decisions(con, args.project, time.time())
    elif args.kind == "finding":
        out = records.findings(con, repos)
    elif args.kind == "release":
        out = records.releases(con, ticket=args.ticket, repos=repos)
    else:
        q = "SELECT key, repo, project FROM tickets WHERE ? IS NULL OR key = ? ORDER BY key"
        rows = con.execute(q, (args.ticket, args.ticket))
        mine = [r for r in rows if r["project"] == args.project]
        if args.kind == "plan":
            made = [records.plan(con, r["key"]) for r in mine]
        else:
            base = {n: s.default_branch for n, s in f.spec.repos.items()}
            made = [records.change(con, r["key"], base.get(r["repo"], "main")) for r in mine]
        out = [r for r in made if r is not None]
    print(json.dumps([dump(r) for r in out], indent=2))
    return 0


def cmd_decision(args) -> int:
    """Decision records of a project. Making one active, or ending one, is a person's act: this command is one."""
    from .knowledge import decisions as d

    _, con = _setup(args)
    now = time.time()
    try:
        if args.dcmd == "add":
            made = d.propose(
                con, args.project, title=args.title, context=args.context, repo=args.repo or "", by=args.by, now=now,
                temporary=bool(args.target), target=args.target, review_by=args.review_by, review_when=args.review_when,
                paths=args.path, supersedes=args.supersedes,
            )  # fmt: skip
            print(f"decision {made['id']} proposed; make it active: factory decision activate {made['id']}")
        elif args.dcmd == "activate":
            print(f"decision {d.activate(con, args.project, args.id, args.by, now)['id']} is active")
        elif args.dcmd == "retire":
            print(f"decision {d.retire(con, args.project, args.id, args.by, now, args.why)['id']} is retired")
        else:
            for x in d.listed(con, args.project, now):
                word = "active, OVERDUE" if x["overdue"] else x["status"]
                print(f"{x['id']:>4} {word:<16} {x['repo'] or 'every repo'}: {x['title']}")
                if x["temporary"]:
                    print(f"     goal: {x['target']}")
    except d.DecisionError as e:
        sys.exit(str(e))
    return 0


def cmd_knowledge_mcp(args) -> int:  # pragma: no cover - stdio loop, started for real in test_knowledge_mcp.py
    from .knowledge.mcp import main as serve

    serve(_root(args), args.project)
    return 0


def cmd_admin_create(args) -> int:
    """Make an account without the browser (the first admin, or a locked-out one). With no --password a strong one is
    generated and printed once, and never stored anywhere else."""
    import getpass
    import secrets

    from . import auth

    f = load_factory(_root(args))
    con = db.connect(f.path(f.spec.paths.state_db))
    auth.ensure(con)
    password, shown = args.password, False
    if password is None and args.prompt:
        password = getpass.getpass("Password (10+ characters): ")
    if password is None:
        password, shown = secrets.token_urlsafe(15), True
    try:
        user = auth.create_user(con, args.email, args.name or "", password, args.role)
    except auth.AuthError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"Created {user['role']} {user['email']}")
    if shown:
        print(f"Password (shown once, change it under Users > Reset password): {password}")
    return 0


def cmd_console(args) -> int:  # pragma: no cover - server loop
    from .console.app import serve

    serve(_root(args), port=args.port, run=args.run, step_delay=args.step_delay, public_url=args.public_url)
    return 0


def cmd_security(args) -> int:
    from . import source_review as sr

    orch = _orch(args)
    f, con = orch.f, orch.con
    if args.scmd in ("dismiss", "fixed", "file"):
        try:
            if args.scmd == "dismiss":
                sr.dismiss(con, args.finding, args.reason, by="operator")
                print(f"finding {args.finding} dismissed")
            elif args.scmd == "fixed":
                sr.mark_fixed(con, args.finding, args.reason, by="operator")
                print(f"finding {args.finding} marked as fixed")
            else:
                print(sr.file_ticket(f, con, orch.tracker, args.finding))
        except (KeyError, ValueError) as e:
            print(e.args[0], file=sys.stderr)
            return 2
        return 0
    repo = args.repo or next(iter(f.spec.repos))
    if repo not in f.spec.repos:
        print(f"unknown repo {repo!r}: {', '.join(f.spec.repos)}", file=sys.stderr)
        return 2
    if args.scmd == "export":
        print(sr.export(sr.findings(con, repo), args.format))
        return 0
    if args.scmd == "scan":
        spec = f.spec.repos[repo]
        tree = orch.workspace.base_checkout(spec.url, spec.default_branch, name=f"_scan-{repo}")
        res = sr.scan(orch.ctx, repo, tree, review=not args.no_review, max_usd=args.max_usd)
        print(json.dumps(res, indent=2))
    rows = sr.findings(con, repo)
    for r in rows:
        where = f"{r['file']}:{r['line']}" if r["line"] else r["file"]
        print(f"#{r['id']:<4} {r['severity']:<8} {r['status']:<8} {r['source']:<8} {where}  {r['title']}")
    if args.scmd == "scan" and args.fail_on:
        if res["gaps"]:  # a check that did not run must not turn a CI job green
            return 3
        return 1 if sr.failing(rows, args.fail_on) else 0
    return 0


LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


def _redteam_browser(args, scope: dict) -> int:
    """Run the scope's browser proofs (cross-site scripting) against a local staging copy's frontend and API.

    Only loopback addresses are accepted: the HTTP campaign builds its own staging target, but these URLs come from
    the caller, so the rule that the red team attacks staging copies only is kept here, in code."""
    from urllib.parse import urlsplit

    from .redteam import browser as rb

    for url in (args.api, args.frontend):
        if urlsplit(url).hostname not in LOCAL_HOSTS:
            print(f"refused: {url} is not a local staging copy; browser proofs run only against localhost")
            return 2
    proofs = scope.get("browser_proofs") or []
    if not proofs:
        print("this scope has no browser proofs")
        return 1
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("browser proofs need the `browser` extra: install swfactory[browser], then `playwright install chromium`")
        return 2
    results = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        try:
            for proof in proofs:  # one broken proof is reported as inconclusive; the others still run
                what = {k: proof.get(k) for k in ("class", "mode", "op", "cwe")} if isinstance(proof, dict) else {}
                try:
                    r = rb.run_browser_proof(b, args.api, args.frontend, scope, proof)
                except Exception as e:  # noqa: BLE001 - a malformed proof or a browser failure: nothing was learned
                    r = {"outcome": "inconclusive", "control_ok": False, "reason": f"{type(e).__name__}: {e}"[:300]}
                results.append({**what, **{k: r[k] for k in ("outcome", "control_ok", "reason")}})
        finally:
            b.close()
    print(json.dumps(results, indent=2))
    return 0 if all(r["outcome"] != "inconclusive" for r in results) else 1


def cmd_redteam(args) -> int:
    from .redteam import campaign as rt
    from .redteam import surface

    orch = _orch(args)
    f, con = orch.f, orch.con
    if args.rcmd == "status":
        print(json.dumps(rt.metrics(con), indent=2))
        for r in con.execute("SELECT * FROM redteam_campaigns ORDER BY started_at DESC LIMIT 5"):
            print(
                f"campaign {r['id']}  {r['status']}  plants={r['plants'] or '-'}  ops={r['operations']}"
                f"  requests={r['requests']}  first compromise={r['first_compromise_s']}s"
            )
        for r in con.execute("SELECT * FROM redteam_findings ORDER BY id DESC LIMIT 10"):
            print(
                f"finding #{r['id']}  {r['severity']:<8} {r['status']:<10} verified={bool(r['verified'])}"
                f"  ticket={r['ticket'] or '-'}  {r['title']}"
            )
        return 0
    if args.rcmd == "coverage":
        cov = surface.coverage(con)
        if cov is None:
            print("no campaign has recorded its coverage yet")
            return 1
        print(f"{cov['campaign']} ({cov['status']}): {cov['answered']} of {len(cov['ops'])} operations answered")
        for o in cov["ops"]:
            print(f"  {o['status']:<13} {o['op']}  {o['why']}")
        for g in cov["gaps"]:
            print(f"  not covered: {g}")
        return 0
    if args.rcmd == "browser":
        return _redteam_browser(args, rt.load_scope(f, getattr(args, "repo", None)))
    cid = time.strftime("rt-%Y%m%d-%H%M%S")
    staging = rt.DockerStaging(f, orch.workspace, cid, rt.load_scope(f, getattr(args, "repo", None)))
    if args.rcmd == "verify":
        print(json.dumps(rt.verify_fixed(f, con, staging, args.finding), indent=2))
        return 0
    res = rt.run_campaign(
        orch.ctx,
        orch.tracker,
        staging,
        args.plant or [],
        file=not args.no_file,
        notify=orch.notify,
        campaign=cid,
        repo=args.repo,
        scanners=args.scanners,
    )
    print(json.dumps(res, indent=2, default=str))
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="factory", description="Software Factory")
    p.add_argument("--root", default=".", help="factory repo root (where factory.yaml is)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate").set_defaults(fn=cmd_validate)

    tr = sub.add_parser("tracker")
    tsub = tr.add_subparsers(dest="tcmd", required=True)
    c = tsub.add_parser("create")
    c.add_argument("--title", required=True)
    c.add_argument("--desc")
    c.add_argument("--reporter", default="creator")
    c.add_argument("--type", default="Story")
    c.add_argument("--project")
    c.add_argument("--assign", action="store_true", help="assign to the Factory Bot right away")
    cm = tsub.add_parser("comment")
    cm.add_argument("key")
    cm.add_argument("text")
    cm.add_argument("--author", default="creator")
    for name in ("show", "assign"):
        tsub.add_parser(name).add_argument("key")
    tsub.add_parser("list")
    tr.set_defaults(fn=cmd_tracker)

    sub.add_parser("tick").set_defaults(fn=cmd_tick)
    r = sub.add_parser("run")
    r.add_argument("--interval", type=float, help="minutes between polls")
    r.add_argument("--step-delay", type=float, default=0, help="seconds between state changes (demo pacing; 0 = off)")
    r.set_defaults(fn=cmd_run)
    st = sub.add_parser("status")
    st.add_argument("key", nargs="?")
    st.set_defaults(fn=cmd_status)
    for name in ("pause", "resume"):
        x = sub.add_parser(name)
        x.add_argument("key", nargs="?")
        if name == "resume":
            x.add_argument(
                "--handoff", action="store_true", help="resume from the handoff files (after factory handoff)"
            )
            x.add_argument("--here", action="store_true", help="resume an escalated ticket where it stopped")
        x.set_defaults(fn=cmd_control)
    sub.add_parser("stop").set_defaults(fn=cmd_control, key=None)

    h = sub.add_parser("hold", help="stop the line at these states (e.g. implement), or --release them")
    h.add_argument("states", nargs="*")
    h.add_argument("--release", action="store_true")
    h.set_defaults(fn=cmd_hold)

    tu = sub.add_parser("trust")
    tusub = tu.add_subparsers(dest="tcmd", required=True)
    tusub.add_parser("show")
    ts = tusub.add_parser("set")
    ts.add_argument("user")
    ts.add_argument("level", choices=["L0", "L1", "L2"])
    ts.add_argument("--repo")
    tu.set_defaults(fn=cmd_trust)

    sc = sub.add_parser("score", help="run the scorers on a run, or --backfill every past run")
    sc.add_argument("key", nargs="?")
    sc.add_argument("--backfill", action="store_true")
    sc.add_argument("--scorer")
    sc.set_defaults(fn=cmd_score)
    me = sub.add_parser("metrics")
    me.add_argument("--json", action="store_true")
    me.set_defaults(fn=cmd_metrics)
    le = sub.add_parser("lessons")
    lsub = le.add_subparsers(dest="lcmd", required=True)
    ll = lsub.add_parser("list")
    ll.add_argument("--status", choices=["pending", "live", "retired"])
    for name in ("approve", "retire"):
        lsub.add_parser(name).add_argument("id", type=int)
    le.set_defaults(fn=cmd_lessons)
    rt = sub.add_parser("retro")
    rt.add_argument("key")
    rt.set_defaults(fn=cmd_retro)
    im = sub.add_parser("improve", help="open improver PRs against the factory repo from failing scores")
    im.add_argument("--dry-run", action="store_true")
    im.add_argument("--scorer")
    im.set_defaults(fn=cmd_improve)
    cl = sub.add_parser("clarify-level", help="show clarification profiles, or pin one")
    for a in ("creator", "repo", "type"):
        cl.add_argument(a, nargs="?")
    cl.add_argument("level", nargs="?", choices=["C0", "C1", "C2"])
    cl.add_argument("--unpin", action="store_true")
    cl.set_defaults(fn=cmd_clarify_level)

    be = sub.add_parser("bench", help="benchmark cases, replays, the improver gate and promotion")
    bsub = be.add_subparsers(dest="bcmd", required=True)
    bsub.add_parser("case").add_argument("key")
    bsub.add_parser("list")
    br = bsub.add_parser("run")
    br.add_argument("suite")
    br.add_argument("--yes", action="store_true", help="run even above benchmarks.spend_cap_usd (real harness)")
    bg = bsub.add_parser("gate")
    bg.add_argument("--pr", type=int, required=True)
    bg.add_argument("--no-comment", action="store_true")
    bp = bsub.add_parser("promote")
    bp.add_argument("run", help="a run id under benchmarks.out, or its folder")
    bp.add_argument("--dry-run", action="store_true")
    bp.add_argument("--allow-fake", action="store_true", help="tests only: promote from scripted results")
    be.set_defaults(fn=cmd_bench)

    so = sub.add_parser("start", help="start a ticket: assign it to the Factory Bot, or create one with --title")
    so.add_argument("key", nargs="?")
    so.add_argument("--title")
    so.add_argument("--desc")
    so.add_argument("--reporter", default="creator")
    so.set_defaults(fn=cmd_start)
    se = sub.add_parser("steer", help="a note the ticket's next agent reads")
    se.add_argument("key")
    se.add_argument("note")
    se.add_argument("--by", default="operator")
    se.set_defaults(fn=cmd_steer)
    kb_cli.register(sub, _ops)
    gd = sub.add_parser("guard", help="show what the input guardrail would send a model for this text ('-': stdin)")
    gd.add_argument("text")
    gd.set_defaults(fn=cmd_guard)
    rd = sub.add_parser("ready", help="is a repo ready for the factory? (exit 1: tickets on it would fail)")
    rd.add_argument("repo", nargs="*", help="repo names; none: every repo")
    rd.set_defaults(fn=cmd_ready)
    rp = sub.add_parser("report")
    rp.add_argument("key")
    rp.set_defaults(fn=cmd_report)
    ho = sub.add_parser("handoff", help="hand a ticket to your own Claude Code session in its worktree")
    ho.add_argument("key")
    ho.add_argument("--by", default="operator")
    ho.set_defaults(fn=cmd_handoff)
    sub.add_parser("mcp", help="the factory MCP server over stdio").set_defaults(fn=cmd_mcp)
    km = sub.add_parser("knowledge-mcp", help="a project's map, decisions and documents over MCP (stdio)")
    km.add_argument("--project", required=True)
    km.set_defaults(fn=cmd_knowledge_mcp)
    mp = sub.add_parser("map", help="what a project's repos serve and who calls whom")
    mp.add_argument("--project", default="default")
    mp.add_argument("--refresh", action="store_true", help="read the default branches now")
    mp.add_argument("--who", metavar="ROUTE", help='who calls it, such as "GET /api/tasks/{id}"')
    mp.add_argument("--json", action="store_true")
    mp.set_defaults(fn=cmd_map)
    rc = sub.add_parser("records", help="what the factory knows, in the formats its parts exchange (JSON)")
    rc.add_argument("kind", choices=list(KINDS))
    rc.add_argument("--project", default="default")
    rc.add_argument("--ticket", metavar="KEY", help="plan, change, release: only this ticket's")
    rc.set_defaults(fn=cmd_records)
    de = sub.add_parser("decision", help="what the team decided about the code, and temporary designs")
    de.add_argument("--project", default="default")
    de.add_argument("--by", default=os.environ.get("USER", "operator"))
    de.set_defaults(fn=cmd_decision)
    dsub = de.add_subparsers(dest="dcmd")
    dsub.add_parser("list")
    da = dsub.add_parser("add")
    da.add_argument("--title", required=True)
    da.add_argument("--context", required=True, help="what the code does today, and why")
    da.add_argument("--repo", help="only this repo (default: every repo of the project)")
    da.add_argument("--path", action="append", help="a glob in the repo, such as src/auth/** (may be given again)")
    da.add_argument("--target", default="", help="makes it temporary: the design that should replace it")
    da.add_argument("--review-by", default="", metavar="2027-03-31")
    da.add_argument("--review-when", default="", help="a condition to look at it again")
    da.add_argument("--supersedes", type=int, metavar="ID")
    dsub.add_parser("activate").add_argument("id", type=int)
    dr = dsub.add_parser("retire")
    dr.add_argument("id", type=int)
    dr.add_argument("--why", default="")
    se = sub.add_parser("security", help="source review and scanners over a repo's whole code")
    sesub = se.add_subparsers(dest="scmd", required=True)
    ss = sesub.add_parser("scan")
    ss.add_argument("--repo")
    ss.add_argument("--no-review", action="store_true", help="scanners only: no model calls")
    ss.add_argument("--max-usd", type=float, default=5.0, help="stop the review at this spend; run again to go on")
    ss.add_argument(
        "--fail-on",
        choices=["critical", "high", "medium", "low"],
        help="exit 1 at this severity or over; 3 when part of the scan did not run",
    )
    sesub.add_parser("findings").add_argument("--repo")
    sd = sesub.add_parser("dismiss")
    sd.add_argument("finding", type=int)
    sd.add_argument("--reason", required=True)
    sx = sesub.add_parser("fixed", help="the flaw was real and is fixed (a dismissal means it never was one)")
    sx.add_argument("finding", type=int)
    sx.add_argument("--reason", required=True)
    sesub.add_parser("file", help="make a finding a ticket").add_argument("finding", type=int)
    sx = sesub.add_parser("export")
    sx.add_argument("--repo")
    sx.add_argument("--format", choices=["md", "json", "sarif"], default="md")
    se.set_defaults(fn=cmd_security)
    rt = sub.add_parser("redteam", help="red-team campaigns against an isolated staging replica")
    rtsub = rt.add_subparsers(dest="rcmd", required=True)
    rr = rtsub.add_parser("run")
    rr.add_argument("--plant", action="append", help="a planted vulnerability from security/plants/ (exercise)")
    rr.add_argument("--no-file", action="store_true", help="don't file bugs in the tracker")
    rr.add_argument("--repo", help="attack this repo, with its own rules in security/scopes/<repo>.yaml")
    rr.add_argument("--scanners", action="store_true", help="also run nuclei and ZAP on the running copy")
    rb = rtsub.add_parser("browser", help="cross-site scripting proofs in a real browser, on a local staging copy")
    rb.add_argument("--api", required=True, help="the staging API, e.g. http://127.0.0.1:8011 (localhost only)")
    rb.add_argument("--frontend", required=True, help="the staging frontend, e.g. http://127.0.0.1:5181")
    rb.add_argument("--repo", help="use this repo's rules in security/scopes/<repo>.yaml")
    rtsub.add_parser("coverage", help="what became of every operation in the last campaign")
    rtsub.add_parser("verify").add_argument("finding", type=int)
    rtsub.add_parser("status")
    rt.set_defaults(fn=cmd_redteam)
    dm = sub.add_parser("demo", help="the isolated demo instance: init, seed, merge, rehearse")
    dm.add_argument("dcmd", choices=["init", "seed", "merge", "rehearse"])
    dm.add_argument("key", nargs="?")
    dm.add_argument("--runs", type=int, default=2)
    dm.add_argument("--instance", help="rehearse in this (e.g. the seeded demo) instance instead of a fresh one")
    dm.set_defaults(fn=cmd_demo)
    rc = sub.add_parser("recipe", help="automation recipes (the chore lane)")
    rc.add_argument("rc", nargs="?", default="list", choices=["list", "run", "retire", "enable"])
    rc.add_argument("name", nargs="?")
    rc.set_defaults(fn=cmd_recipe)
    cm = sub.add_parser("comment", help="comment on a ticket's spec, plan, report or postmortem")
    cm.add_argument("key")
    cm.add_argument("kind", choices=["spec", "plan", "report", "postmortem"])
    cm.add_argument("version", type=int)
    cm.add_argument("text")
    cm.add_argument("--line", type=int)
    cm.add_argument("--type", default="change", choices=["question", "change", "blocker"])
    cm.add_argument("--by", default="operator")
    cm.set_defaults(fn=cmd_comment)
    ex = sub.add_parser("exec", help="run one station for one ticket, headless (CI-native mode)")
    ex.add_argument("station")
    ex.add_argument("--ticket", required=True)
    ex.add_argument("--state", help="state DB path (default: paths.state_db)")
    ex.add_argument("--runs", help="run store path (default: paths.runs)")
    ex.set_defaults(fn=cmd_exec)
    rl = sub.add_parser("release", help="releases on staging and incidents")
    rl.add_argument("rcmd", nargs="?", default="list", choices=["list", "exercise"])
    rl.add_argument("--plant", help="a planted defect from release/plants/ (exercise)")
    rl.add_argument("--journeys", type=int, help="canary journeys (default: release.journeys)")
    rl.set_defaults(fn=cmd_release)
    de = sub.add_parser("design", help="put design pictures on a ticket, for the PM and the Dev")
    de.add_argument("dcmd", choices=["add"])
    de.add_argument("key")
    de.add_argument("files", nargs="+")
    de.set_defaults(fn=cmd_design)
    fl = sub.add_parser("flag", help="feature flags: how far each one is rolled out, or start a stopped one again")
    flsub = fl.add_subparsers(dest="fcmd", required=True)
    flsub.add_parser("list")
    flr = flsub.add_parser("resume", help="after a fix: roll the flag out again from the first step")
    flr.add_argument("repo")
    flr.add_argument("name")
    fl.set_defaults(fn=cmd_flag)
    mi = sub.add_parser("mission", help="a mission's milestones and child tickets")
    mi.add_argument("key")
    mi.add_argument("--recheck", action="store_true", help="run the open milestones' sealed checks again")
    mi.add_argument("--refile", metavar="CHILD", help="file a rejected or closed child (e.g. C2) again")
    mi.set_defaults(fn=cmd_mission)
    ch = sub.add_parser("charter", help="charter managers: standing goals on a heartbeat")
    ch.set_defaults(fn=cmd_charter, ccmd="list")
    csub = ch.add_subparsers(dest="ccmd")
    csub.add_parser("list")
    for c in ("beat", "pause", "resume"):
        csub.add_parser(c).add_argument("name")
    se2 = sub.add_parser("sentry", help="the local Sentry stand-in")
    ssub = se2.add_subparsers(dest="scmd", required=True)
    sa = ssub.add_parser("add")
    sa.add_argument("title")
    sa.add_argument("--culprit", default="")
    ssub.add_parser("list").add_argument("--query", default="is:unresolved")
    se2.set_defaults(fn=cmd_sentry)
    hk = sub.add_parser("hooks", help="policy hooks: declared, recent runs, blocked moves")
    hk.set_defaults(fn=cmd_hooks, hcmd="list")
    hsub = hk.add_subparsers(dest="hcmd")
    hsub.add_parser("list").add_argument("key", nargs="?")
    hr = hsub.add_parser("retry")
    hr.add_argument("key")
    hr.add_argument("--by", default="operator")
    hn = hsub.add_parser("note", help="add a TPM note and retry the blocked move")
    hn.add_argument("key")
    hn.add_argument("note")
    hn.add_argument("--by", default="operator")
    ru = sub.add_parser("runs", help="run records: prune old ones (a dry run unless --apply)")
    rusub = ru.add_subparsers(dest="rcmd", required=True)
    rp2 = rusub.add_parser("prune")
    rp2.add_argument("--days", type=float, help="older than this (default: runs_retention_days in factory.yaml)")
    rp2.add_argument("--apply", action="store_true", help="really delete; without it, only report")
    ru.set_defaults(fn=cmd_runs)
    bk = sub.add_parser("backup", help="copy the state and tracker databases (safe while the runner writes)")
    bk.add_argument("--to", help="folder for dated backups (default .factory-backups.nosync/)")
    bk.add_argument("--keep", type=int, default=0, help="keep only the newest N backups in that folder")
    bk.set_defaults(fn=cmd_backup)
    bu = sub.add_parser("budget", help="show spend, raise a ticket's budget (KEY --add N) or set --daily N")
    bu.add_argument("key", nargs="?")
    bu.add_argument("--add", type=float, help="dollars to add to the ticket's hard budget")
    bu.add_argument("--daily", type=float, help="the cap over every agent call in 24h (overrides factory.yaml)")
    bu.set_defaults(fn=cmd_budget)
    ad = sub.add_parser("admin", help="accounts for the console")
    ads = ad.add_subparsers(dest="admin_cmd", required=True)
    ac = ads.add_parser("create", help="create an account (the first one should be an admin)")
    ac.add_argument("--email", required=True)
    ac.add_argument("--name", default="")
    ac.add_argument("--role", choices=["admin", "operator", "viewer"], default="admin")
    ac.add_argument("--password", help="avoid: it lands in your shell history. Omit to generate one")
    ac.add_argument("--prompt", action="store_true", help="type the password at a hidden prompt instead")
    ac.set_defaults(fn=cmd_admin_create)

    co = sub.add_parser("console", help="the app: landing page at http://127.0.0.1:8787/, console at /console/")
    co.add_argument("--port", type=int, default=8787)
    co.add_argument("--run", action="store_true", help="also run the line (the one runner) in this process")
    co.add_argument("--step-delay", type=float, default=0, help="seconds between state changes (demo pacing)")
    co.add_argument(
        "--public-url",
        action="append",
        help="also answer at this https address (tailscale serve or funnel); repeat it for several. Sign-in is "
        "always required there; the first admin needs the setup token printed at start",
    )
    co.set_defaults(fn=cmd_console)

    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except FactoryConfigError as e:
        print("factory: invalid factory definition (run `factory validate`)\n" + str(e), file=sys.stderr)
        return 2
    except DailyBudgetExceeded as e:  # improve, score --backfill, bench run call agents outside the tick
        print(f"factory: stopped at the daily cap: {e}. Raise it with `factory budget --daily N`.", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
