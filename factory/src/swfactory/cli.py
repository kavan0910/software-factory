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
"""

from __future__ import annotations

import argparse
import json
import signal
import sys
import time
from pathlib import Path

from . import db, trust
from .config import FactoryConfigError, load_factory, validate
from .harness import make_harness
from .orchestrator import Orchestrator, notify_macos
from .tracker import LocalTracker, make_tracker


def _root(args) -> Path:
    return Path(args.root).resolve()


def _setup(args):
    f = load_factory(_root(args))
    con = db.connect(f.path(f.spec.paths.state_db))
    return f, con


def _orch(args) -> Orchestrator:
    f, con = _setup(args)
    return Orchestrator(f, con, make_tracker(f), make_harness(f), notify=notify_macos)


def cmd_validate(args) -> int:
    problems = validate(_root(args))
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
    print(json.dumps(_orch(args).tick()))
    return 0


def cmd_run(args) -> int:
    orch = _orch(args)
    interval = (args.interval or orch.f.spec.tracker.poll_minutes) * 60
    db.set_control(orch.con, "stop", "0")
    stopping = {"now": False}
    signal.signal(signal.SIGINT, lambda *_: stopping.update(now=True))
    signal.signal(signal.SIGTERM, lambda *_: stopping.update(now=True))
    print(f"factory run: polling every {interval / 60:g} min (Ctrl-C to stop)")
    while not stopping["now"] and db.get_control(orch.con, "stop") != "1":
        print(time.strftime("%H:%M:%S"), json.dumps(orch.tick()), flush=True)
        deadline = time.time() + interval
        while time.time() < deadline and not stopping["now"] and db.get_control(orch.con, "stop") != "1":
            time.sleep(1)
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
    elif args.key and args.cmd == "resume":
        print(f"{args.key} resumed in state {_orch(args).resume(args.key)}")
    else:
        db.set_control(con, "paused", "1" if args.cmd == "pause" else "0")
        print(f"line {'paused' if args.cmd == 'pause' else 'resumed'}")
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
    r.set_defaults(fn=cmd_run)
    st = sub.add_parser("status")
    st.add_argument("key", nargs="?")
    st.set_defaults(fn=cmd_status)
    for name in ("pause", "resume"):
        x = sub.add_parser(name)
        x.add_argument("key", nargs="?")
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

    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except FactoryConfigError as e:
        print("factory: invalid factory definition (run `factory validate`)\n" + str(e), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
