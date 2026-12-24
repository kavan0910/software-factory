"""Feature flags: a risky change ships switched off, then is turned on in steps.

A repo takes part by declaring `flags:` in its profile: a JSON file of flags ({"name": {"default": false, ...}}) and
an environment variable. A release is started with that variable set to {"name": percent}; the app turns the flag on for
that share of its users and treats a missing flag as off. The factory never edits code to switch a flag.

* Plan: on such a repo a plan that touches the schema or sensitive files must name a flag, or a person has to approve
  it without one (extras.PLAN_HOLDS).
* Verify: the flag must be in the file, off, and used by the change; no change may flip a flag's default to on. The
  repo's own suites run with it off (what everyone gets on release), the hidden acceptance tests and E2E with it on.
* Rollout: after the canary passed with the flag off, one step per look (`release.flag_steps`), each on the current
  stable release and judged by the canary's own error budget. A breach turns the flag off, not the release back, and
  opens an incident. After the fix a person starts it again (`factory flag resume`).
* Cleanup: a flag that has been fully on for `release.flag_cleanup_days` gets one ticket asking to remove it.

What it can't see: a step only judges what the profile's `release.traffic` sends. A feature that traffic never touches
is switched on without having been tried.
"""

from __future__ import annotations

import json
import math
import re
import shlex
import sqlite3
from pathlib import Path

from swf_records.releases import over_budget

from . import db, extras, release_part
from .profile import RepoProfile, load_profile, parse_profile
from .workspace import WorkspaceError, _git

NAME = re.compile(r"^[a-z][a-z0-9_-]{1,40}$")
MAX_FILE = 200_000
MIN_FLAGGED = 5  # journeys expected to meet the flag at each step: 10% of 10 journeys would prove nothing
MAX_JOURNEYS = 500


def migrate(con: sqlite3.Connection) -> None:
    """Migration 11. `step`: the next entry of release.flag_steps to try."""
    con.execute(
        "CREATE TABLE IF NOT EXISTS flags (repo TEXT NOT NULL, name TEXT NOT NULL, ticket TEXT NOT NULL,"
        " status TEXT NOT NULL CHECK (status IN ('rolling', 'on', 'off', 'held', 'cleanup', 'removed')),"
        " percent INTEGER NOT NULL DEFAULT 0, step INTEGER NOT NULL DEFAULT 0, why TEXT NOT NULL DEFAULT '',"
        " history_json TEXT NOT NULL DEFAULT '[]', on_since REAL, cleanup_ticket TEXT, updated_at REAL NOT NULL,"
        " PRIMARY KEY (repo, name))"
    )


# ---------------------------------------------------------------------------------------------- the repo's side


def parse(text: str) -> dict[str, dict]:
    """The flags file. Raises ValueError with a reason the Dev can act on."""
    if len(text) > MAX_FILE:
        raise ValueError("the flags file is too large")
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as e:
        raise ValueError(f"the flags file is not valid JSON: {e}") from e
    if not isinstance(data, dict) or not all(isinstance(v, dict) for v in data.values()):
        raise ValueError('the flags file must look like {"name": {"default": false}}')
    return data


def _at(path: Path, commit: str, rel: str, strict: bool = False) -> dict[str, dict]:
    """The flags file at a commit; {} when it isn't there. A broken one is also {} unless `strict`."""
    try:
        return parse(_git(path, "show", f"{commit}:{rel}"))
    except WorkspaceError:
        return {}
    except ValueError:
        if strict:
            raise
        return {}


def main_profile(line, t) -> tuple[RepoProfile, Path, str] | None:
    """The repo's profile as main has it, its clone, and main's ref. None when it has no profile."""
    repo = line.repo_spec(t)
    clone, ref = line.workspace.fetched_clone(repo.url, repo.default_branch), f"origin/{repo.default_branch}"
    try:
        return parse_profile(_git(clone, "show", f"{ref}:{repo.profile}")), clone, ref
    except WorkspaceError:
        return None


def state(con: sqlite3.Connection, repo: str) -> dict[str, int]:
    """{name: percent} for every flag of a repo that is at all on: what a release of it is started with."""
    return {
        r["name"]: r["percent"]
        for r in con.execute("SELECT name, percent FROM flags WHERE repo = ? AND percent > 0 ORDER BY name", (repo,))
    }


def release_env(con: sqlite3.Connection, repo: str, profile: RepoProfile) -> dict[str, str]:
    return {profile.flags.env: json.dumps(state(con, repo))} if profile.flags else {}


def with_flag_on(t, profile: RepoProfile, cmd: str) -> str:
    """The command with this ticket's own flag fully on, for the checks that ask whether the feature works."""
    name = plan_flag(t)
    if not name or not profile.flags:
        return cmd
    return f"export {profile.flags.env}={shlex.quote(json.dumps({name: 100}))}; {cmd}"


def plan_flag(t) -> str:
    return (json.loads(t.plan_json or "{}").get("flag") or "").strip()


# ---------------------------------------------------------------------------------------------- plan and verify


def plan_context(line, t, role: str, stage: str, inputs: dict) -> dict:
    if (role, stage) == ("lead", "plan"):
        found = main_profile(line, t)
        if not found or not found[0].flags:
            return {}
        profile, clone, ref = found
        return {
            "feature_flags": {
                "file": profile.flags.file,
                "existing": sorted(_at(clone, ref, profile.flags.file))[:100],
                "rule": "This repo ships risky changes behind a flag that is off by default. For a change to the "
                "schema or sensitive files, or one you would want to switch off quickly, set `flag` to a new "
                "lower-case name and give the Dev the flags file to edit.",
            }
        }
    if role in ("dev", "e2e") and plan_flag(t):
        found = main_profile(line, t)
        if found and found[0].flags:
            f = found[0].flags
            return {
                "feature_flag": {
                    "name": plan_flag(t),
                    "file": f.file,
                    "rule": f'Add the flag to {f.file} with "default": false and put the new behaviour behind it, the '
                    "way the repo already reads flags. With it off nothing may change. In a run, "
                    f"{f.env} holds the share of users it is on for, such as {json.dumps({plan_flag(t): 100})}. "
                    + (
                        "Your tests run with it on here and off in the repo's own CI: skip them when it is off."
                        if role == "e2e"
                        else "Test both; the repo's suites run with it off, so a test of the new behaviour sets it."
                    ),
                }
            }
    return {}


def plan_hold(line, t, plan) -> list[str]:
    risky = plan.touches_schema or plan.touches_sensitive
    name = plan.flag.strip()
    if not name and not risky:
        return []
    found = main_profile(line, t)
    if not found or not found[0].flags:
        return [f"the plan names a flag ({name[:40]}), but this repo declares no feature flags"] if name else []
    if not name:
        return ["this is a risky change with no feature flag, so it reaches everyone at once when it is released"]
    if not NAME.match(name):
        return [f"the flag name {name[:40]!r} is not usable: lower-case letters, digits, - and _ only"]
    row = line.con.execute(
        "SELECT * FROM flags WHERE repo = ? AND name = ? AND ticket != ?", (t.repo, name, t.key)
    ).fetchone()
    if row and row["percent"] > 0:
        return [f"the flag {name} is already on for {row['percent']}% of users, so it would not hold this change back"]
    if _at(found[1], found[2], found[0].flags.file).get(name, {}).get("default") is True:
        return [f"the flag {name} is already on by default, so it would not hold this change back"]
    return []


def feature_flag(line, t, ctx: extras.VerifyContext) -> extras.Check | None:
    spec, name = ctx.profile.flags, plan_flag(t)
    if not spec:
        return None

    def fail(why: str) -> extras.Check:
        return extras.Check("feature flag", "fail", why, evidence=[{"check": "feature flag", "output_tail": why}])

    before = _at(ctx.path, line.ticket(t.key).flags["profile_base"], spec.file)
    p = ctx.path / spec.file
    if not p.is_file() or not p.resolve().is_relative_to(ctx.path.resolve()):
        if name:
            return fail(f"{spec.file} is missing, so the flag {name} is not declared")
        return fail(f"{spec.file} was removed") if before else None
    try:
        with p.open(encoding="utf-8", errors="replace") as fh:
            now = parse(fh.read(MAX_FILE + 1))
    except ValueError as e:
        return fail(f"{spec.file}: {e}")
    flipped = [k for k, v in now.items() if v.get("default") is not False and before.get(k, {}).get("default") is False]
    if flipped:
        return fail(f"{', '.join(flipped)}: a flag is switched on by its rollout, never by changing its default")
    if not name:
        return None
    if name not in now:
        return fail(f"the flag {name} is not in {spec.file}")
    if now[name].get("default") is not False:
        return fail(f'the flag {name} must have "default": false in {spec.file}')
    code = [f for f in _changed(line, t, ctx) if f != spec.file and not TEST_FILE.search(f)]
    if not any(_mentions(ctx.path / f, name) for f in code):  # a test alone does not guard anything
        return fail(f"nothing in the change reads the flag {name}, so switching it off would do nothing")
    return extras.Check("feature flag", "pass", f"ships behind {name}, off until it is rolled out", data={"flag": name})


def _changed(line, t, ctx) -> list[str]:
    """Every file of the ticket so far, not only this turn's: the flag may have been wired in an earlier loop."""
    return sorted(set(ctx.changed) | set(line.ticket(t.key).flags.get("changed") or []))


TEST_FILE = re.compile(r"(^|/)(tests?|e2e|__tests__)/|(^|/)test_[^/]*$|[._]test\.[^/]*$|\.spec\.[^/]*$")


def _mentions(p: Path, name: str) -> bool:
    if p.is_symlink() or not p.is_file():
        return False
    with p.open(encoding="utf-8", errors="replace") as fh:
        return name in fh.read(2_000_000)


extras.CONTEXT.append(plan_context)
extras.PLAN_HOLDS.append(plan_hold)
extras.CHECKS.append(feature_flag)


# ---------------------------------------------------------------------------------------------- rollout


def start(line, t) -> None:
    """The release is healthy with the flag off: put the flag on its way."""
    name = plan_flag(t)
    if not name or not line.f.spec.release.flag_steps:
        return
    row = line.con.execute("SELECT * FROM flags WHERE repo = ? AND name = ?", (t.repo, name)).fetchone()
    if row and row["status"] in ("rolling", "on", "cleanup"):
        return
    line.con.execute(
        "INSERT INTO flags (repo, name, ticket, status, updated_at) VALUES (?, ?, ?, 'rolling', ?)"
        " ON CONFLICT (repo, name) DO UPDATE SET ticket = excluded.ticket, status = 'rolling', percent = 0, step = 0,"
        " why = '', updated_at = excluded.updated_at",
        (t.repo, name, t.key, line.clock()),
    )
    db.event(line.con, t.key, "flag_rollout", line.clock(), flag=name, steps=line.f.spec.release.flag_steps)


def _set(line, row, note: dict, **cols) -> None:
    now = line.clock()
    history = [*json.loads(row["history_json"]), {"at": now, **note}][-50:]
    cols = {**cols, "history_json": json.dumps(history), "updated_at": now}
    line.con.execute(
        f"UPDATE flags SET {', '.join(f'{k} = ?' for k in cols)} WHERE repo = ? AND name = ?",
        (*cols.values(), row["repo"], row["name"]),
    )


def journeys_for(percent: int, least: int) -> int:
    return min(MAX_JOURNEYS, max(least, math.ceil(MIN_FLAGGED * 100 / percent)))


def tick(line) -> None:
    """One look at every flag on its way. A problem with one is recorded on it and never stops the line."""
    if not release_part.on(line.f):
        return
    for row in line.con.execute("SELECT * FROM flags WHERE status IN ('rolling', 'on', 'cleanup')").fetchall():
        try:
            if row["status"] == "rolling":
                _step(line, row)
            else:
                _retire(line, row)
        except Exception as e:  # noqa: BLE001 - this flag waits for a person; the others and the line go on
            why = f"{type(e).__name__}: {e}"[:300]
            _set(line, row, {"what": "held", "why": why}, status="held", why=why)
            db.event(line.con, row["ticket"], "flag_held", line.clock(), flag=row["name"], error=why)
            if line.notify:
                line.notify(f"Factory: the rollout of {row['name']} stopped", why, ticket=row["ticket"])


def _step(line, row) -> None:
    spec, repo = line.f.spec.release, line.f.spec.repos[row["repo"]]
    if row["step"] and line.clock() - row["updated_at"] < spec.flag_step_hours * 3600:
        return
    if _gone(line, row):
        return
    busy = line.con.execute(
        "SELECT 1 FROM releases WHERE repo = ? AND status IN ('deploying', 'canary')"
        " AND ticket IN (SELECT key FROM tickets WHERE state IN ('deploy', 'canary'))",
        (row["repo"],),
    ).fetchone()
    stable = line.stable(row["repo"])
    if busy or stable is None:
        return  # a step must measure one known thing
    t = line.ticket(row["ticket"])
    folder = line.workspace.detached(repo.url, stable["sha"], f"release-{stable['id']}")
    profile = load_profile(folder, repo.profile)
    if not profile.flags or not profile.release:
        raise RuntimeError("the release on staging does not read feature flags")
    percent = spec.flag_steps[row["step"]]

    def restart(to: int):
        """The stable release again, told the new share. Recorded first, so a crash never leaves a flag on unseen."""
        line.con.execute(
            "UPDATE flags SET percent = ? WHERE repo = ? AND name = ?", (to, row["repo"], row["name"])
        )
        old = line.stable(row["repo"])
        line.staging.stop(line._instance(old))
        env = release_env(line.con, row["repo"], profile)
        inst = line.staging.start(stable["id"], folder, profile.release, env)
        line.con.execute("UPDATE releases SET ref = ?, port = ? WHERE id = ?", (inst.ref, inst.port, stable["id"]))
        return inst

    try:
        inst = restart(percent)
        n = journeys_for(percent, spec.journeys)
        res = line.staging.canary(inst, profile.release, n, tag=f"f{stable['id']}-{percent}-", budget=spec.error_budget)
        breach = over_budget(res, spec.error_budget, spec.p95_ms)
        logs = line.staging.logs(inst) if breach else ""
    except Exception:
        restart(0)
        raise
    seen = {k: res[k] for k in ("requests", "errors", "error_rate", "p95_ms")}
    if breach:
        restart(0)
        why = "; ".join(breach)
        _set(line, row, {"what": "off", "percent": percent, "why": why, **seen}, status="off", percent=0, why=why)
        db.event(line.con, t.key, "flag_off", line.clock(), flag=row["name"], percent=percent, breach=breach, **seen)
        evidence = {**res, "breach": breach, "mitigation": f"The flag {row['name']} was switched off at {percent}%."}
        _, note = line.incident_for_rollback(t, line.stable(row["repo"]), evidence, logs)
        line.post(
            t,
            f"flag-off:{row['name']}:{len(json.loads(row['history_json']))}",
            f"Switched {row['name']} off again at {percent}%: {why}. The release stays, without the feature. {note} "
            f"When it is fixed, start again with: factory flag resume {row['repo']} {row['name']}",
            mention=False,
        )
        if line.notify:
            line.notify(f"Factory: {row['name']} switched off ({t.key})", why, ticket=t.key)
        return
    last = row["step"] + 1 >= len(spec.flag_steps)
    _set(
        line, row, {"what": "step", "percent": percent, **seen}, percent=percent, step=row["step"] + 1,
        **({"status": "on", "on_since": line.clock()} if last else {}),
    )  # fmt: skip
    db.event(line.con, t.key, "flag_step", line.clock(), flag=row["name"], percent=percent, **seen)
    if last:
        line.post(
            t,
            f"flag-on:{row['name']}:{len(json.loads(row['history_json']))}",
            f"{row['name']} is on for everyone on staging: {len(spec.flag_steps)} steps, all inside the error budget.",
            mention=False,
        )


def _gone(line, row) -> bool:
    """The release on staging no longer has the flag: it was cleaned up, or its change was reverted. Rolling out a flag
    the app doesn't know would pass every step and prove nothing."""
    stable, repo = line.stable(row["repo"]), line.f.spec.repos[row["repo"]]
    if stable is None:
        return False
    clone = line.workspace.ensure_commit(repo.url, stable["sha"])
    profile = parse_profile(_git(clone, "show", f"{stable['sha']}:{repo.profile}"))
    if profile.flags and row["name"] in _at(clone, stable["sha"], profile.flags.file, strict=True):
        return False
    _set(line, row, {"what": "removed"}, status="removed", percent=0)
    db.event(line.con, row["ticket"], "flag_removed", line.clock(), flag=row["name"])
    return True


def _retire(line, row) -> None:
    """Ask once for a fully-on flag to be taken out, and close its record when main no longer has it."""
    if _gone(line, row) or row["status"] == "cleanup":
        return
    spec, t = line.f.spec.release, line.ticket(row["ticket"])
    if line.clock() - (row["on_since"] or row["updated_at"]) < spec.flag_cleanup_days * 86400:
        return
    issue = line.tracker.create(
        t.key.split("-")[0],
        f"Remove the feature flag {row['name']}",
        f"{row['name']} (from {t.key}) has been on for everyone for {spec.flag_cleanup_days:g} days. Keep the new "
        "behaviour, delete the old path and the flag, and remove it from the flags file.",
        t.creator,
        "Task",
    )
    _set(line, row, {"what": "cleanup", "ticket": issue.key}, status="cleanup", cleanup_ticket=issue.key)
    db.event(line.con, t.key, "flag_cleanup_filed", line.clock(), flag=row["name"], ticket=issue.key)


# ---------------------------------------------------------------------------------------------- for people


def listing(con: sqlite3.Connection, repos: set[str] | None = None) -> list[dict]:
    out = []
    for r in con.execute("SELECT * FROM flags ORDER BY updated_at DESC"):
        if repos is None or r["repo"] in repos:
            d = dict(r)
            d["history"] = json.loads(d.pop("history_json"))
            out.append(d)
    return out


def resume(con: sqlite3.Connection, repo: str, name: str, now: float, by: str) -> dict:
    """Start a stopped rollout again from the first step (after a fix)."""
    row = con.execute("SELECT * FROM flags WHERE repo = ? AND name = ?", (repo, name)).fetchone()
    if row is None:
        raise KeyError(f"no flag {name} in {repo}")
    if row["status"] not in ("off", "held"):
        raise ValueError(f"{name} is {row['status']}: only one that stopped can be started again")
    con.execute(
        "UPDATE flags SET status = 'rolling', percent = 0, step = 0, why = '', updated_at = ? WHERE repo = ?"
        " AND name = ?",
        (now, repo, name),
    )
    db.event(con, row["ticket"], "flag_resumed", now, flag=name, by=by)
    return {"ok": True, "flag": name, "repo": repo}
