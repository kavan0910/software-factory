import json
from pathlib import Path

import pytest
from swf_records import KINDS, Change, Check, Finding, Plan, RecordError, dump, load, read, write
from swf_records.cli import main
from swf_records.models import schema_of

SCHEMAS = Path(__file__).parents[1] / "schemas"
SMALLEST = {
    "component": {"name": "billing"},
    "decision": {"id": "1", "title": "Poll for now"},
    "plan": {"ticket": "A-1", "repo": "app", "title": "Export"},
    "change": {"repo": "app", "branch": "factory/a-1"},
    "finding": {"id": "review-1", "source": "review", "severity": "high", "title": "Missing owner check"},
    "release": {"id": "1", "repo": "app", "commit": "abc", "status": "canary"},
}


def doc(kind, **more):
    return {"schema": f"factory.{kind}/1", **SMALLEST[kind], **more}


@pytest.mark.parametrize("kind", KINDS)
def test_the_smallest_record_survives_a_round_trip(kind, tmp_path):
    r = load(doc(kind), kind)
    assert isinstance(r, KINDS[kind])
    assert read(write(tmp_path / "x" / "r.json", r)) == r
    assert [p.name for p in (tmp_path / "x").iterdir()] == ["r.json"]  # no half-written file left behind


@pytest.mark.parametrize("kind", KINDS)
def test_the_published_schema_is_the_model(kind):
    """Changed a model? Run `swf-records schema --out schemas` and look at the diff: only additions are allowed."""
    assert json.loads((SCHEMAS / f"{kind}-1.json").read_text()) == json.loads(json.dumps(schema_of(kind)))


def test_a_field_from_a_newer_writer_is_kept_at_every_depth():
    c = load(doc("change", colour="red", checks=[{"name": "tests", "status": "pass", "seconds": 3}]))
    out = dump(c)
    assert out["colour"] == "red" and out["checks"][0]["seconds"] == 3


@pytest.mark.parametrize(
    "bad, says",
    [
        ([], "mapping"),
        ({"repo": "app"}, "says its format"),
        ({"schema": 1}, "says its format"),
        ({"schema": "factory.ticket/1"}, "no record called"),
        ({**doc("change"), "schema": "factory.change/2"}, "version 2"),
        (doc("change", checks=[{"name": "t", "status": "probably"}]), "checks.0.status"),
        (doc("finding", private=False), "private"),
        (doc("plan", title=None), "title"),
    ],
)
def test_what_cannot_be_read_is_refused_with_the_reason(bad, says):
    with pytest.raises(RecordError, match=says):
        load(bad)


def test_the_wrong_kind_is_refused():
    with pytest.raises(RecordError, match="expected a plan"):
        load(doc("change"), "plan")


def test_a_value_set_after_loading_is_checked_before_it_is_written(tmp_path):
    c = Change(repo="app", branch="b")
    c.checks = [Check(name="t", status="pass")]
    c.ready = "maybe"
    with pytest.raises(RecordError), pytest.warns(UserWarning):
        write(tmp_path / "c.json", c)
    assert not (tmp_path / "c.json").exists()


def test_yaml_is_read_too_and_broken_files_say_so(tmp_path):
    (tmp_path / "p.yaml").write_text("schema: factory.plan/1\nticket: A-1\nrepo: app\ntitle: Export\n")
    assert isinstance(read(tmp_path / "p.yaml"), Plan)
    for name, text in (("a.json", "{"), ("b.yaml", "a: [")):
        (tmp_path / name).write_text(text)
        with pytest.raises(RecordError, match="can't be read"):
            read(tmp_path / name)


def test_a_finding_is_always_private():
    assert dump(Finding(id="1", source="review", severity="low", title="x"))["private"] is True


def test_the_command_checks_files(tmp_path, capsys):
    good, bad = tmp_path / "g.json", tmp_path / "b.json"
    good.write_text(json.dumps(doc("release")))
    bad.write_text("{}")
    assert main(["check", str(good)]) == 0
    assert main(["check", str(good), str(bad), str(tmp_path / "none.json")]) == 1
    assert "a release record" in capsys.readouterr().out
