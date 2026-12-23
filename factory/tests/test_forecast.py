"""The forecast an approver sees: counted from finished tickets like this one, or an honest "not enough history"."""

import json

from test_build import SUB, dev, drive_to_implement

from swfactory import forecast
from swfactory.schemas import Plan


def plan(size="S", files=("calc/__init__.py",), **kw):
    return Plan(size=size, subtasks=[{"id": "1", "title": "x", "owner": "dev", "files": list(files)}], **kw)


def past(line, n, *, cost=1.0, size="S", harness="sdk", project="default", merged=True, **flags):
    """n finished tickets, each with one run and two hours of building."""
    for i in range(n):
        key = f"OLD-{line.con.execute('SELECT COUNT(*) FROM tickets').fetchone()[0] + 1}"
        fl = {"merged_at": 10.0, "changed": ["calc/__init__.py"], **flags} if merged else flags
        line.con.execute(
            "INSERT INTO tickets (key, repo, title, creator, state, state_since, work_type, size, created_at,"
            " updated_at, flags_json, project)"
            " VALUES (?, 'pilot-tasktracker', 't', 'alice', 'done', 0, 'small feature', ?, 0, 0, ?, ?)",
            (key, size, json.dumps(fl), project),
        )
        line.con.execute(
            "INSERT INTO runs (ticket, agent, stage, attempt, harness, model, cost_usd, status, path, started_at)"
            " VALUES (?, 'dev', 'implement', 1, ?, 'm', ?, 'ok', '', 0)",
            (key, harness, cost + i),
        )
        for state, at in (("implement", 0), ("awaiting-review", 7200)):
            line.con.execute("INSERT INTO transitions (ticket, to_state, at) VALUES (?, ?, ?)", (key, state, at))


def ticket(line):
    key = line.ticket()
    line.tick()
    line.con.execute("UPDATE tickets SET work_type = 'small feature' WHERE key = ?", (key,))
    return line.orch.ticket(key)


def test_the_range_comes_from_tickets_like_this_one(line):
    t = ticket(line)
    past(line, 3, cost=2.0, project=t.project)
    past(line, 4, cost=50.0, size="L", project=t.project)
    f = forecast.forecast(line.con, t, plan(), scripted=False)
    assert (f["cost_low"], f["cost_typical"], f["cost_high"]) == (2.0, 3.0, 4.0)
    assert f["based_on"] == 3 and f["hours_typical"] == 2 and f["rework"] == 0
    assert forecast.lines(f)[0].startswith("Forecast: $2.00 to $4.00, typically $3.00, about 2h")


def test_too_little_history_says_so_and_never_gives_a_number(line):
    t = ticket(line)
    past(line, 2, project=t.project)
    f = forecast.forecast(line.con, t, plan(), scripted=False)
    assert not f["enough"] and "cost_low" not in f
    assert forecast.lines(f) == ["Forecast: not enough history (2 finished here, 3 needed)."]


def test_scripted_runs_unfinished_tickets_and_other_projects_do_not_count(line):
    t = ticket(line)
    past(line, 5, harness="fake", project=t.project)
    past(line, 5, merged=False, project=t.project)
    past(line, 5, project="someone-elses")
    f = forecast.forecast(line.con, t, plan(), scripted=False)
    assert f["based_on"] == 0 and forecast.lines(f) == []
    scripted = forecast.forecast(line.con, t, plan(), scripted=True)
    assert scripted["enough"] and "the cost is not real" in forecast.lines(scripted)[0]


def test_risks_are_facts(line):
    t = ticket(line)
    past(line, 2, project=t.project)
    past(line, 2, project=t.project, failed_checks=["test:unit"])
    f = forecast.forecast(line.con, t, plan(touches_schema=True), scripted=False)
    assert f["risks"] == [
        "changes the database schema",
        "2 of 4 earlier tickets on these files needed rework or were reverted",
    ]
    assert forecast.forecast(line.con, t, plan(files=("other.py",)), scripted=False)["risks"] == []


def test_the_approver_sees_it_and_it_is_checked_against_the_real_cost(build_line):
    line = build_line({("dev", "implement"): [dev(SUB)]})
    past(line, 3, cost=0.0, harness="fake")
    line.con.execute("UPDATE tickets SET project = (SELECT id FROM projects LIMIT 1)")
    key = drive_to_implement(line)
    [comment] = [c for c in line.bot_comments(key) if c.startswith(("@alice Plan", "Plan"))]
    assert "Forecast: $0.00 to $2.00" in comment
    line.githost.prs[1]["state"] = "MERGED"
    line.tick()
    assert forecast.accuracy(line.con) == {"forecasts": 1, "inside_range": 1}
