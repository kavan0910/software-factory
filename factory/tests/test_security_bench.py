"""The source-review benchmark: a planted flaw, and the same files without it."""

import pytest
import yaml

from swfactory import bench
from swfactory.harness.fake import FakeHarness

PLANT = {
    "name": "calc-open", "repo": "pilot-tasktracker", "cwe": "CWE-639",
    "edits": [{"path": "calc/__init__.py", "action": "append",
               "content": "\n\ndef peek(records, i):\n    return records[i]  # PLANTED for a drill\n"}],
}  # fmt: skip

pytestmark = pytest.mark.usefixtures("secures")


def reviewer(planted: bool, clean: bool):
    def report(call):
        code = "".join(call.inputs["files"].values())
        assert "PLANTED" not in code  # the answer is not given away
        quote = "return records[i]" if "def peek" in code and planted else "def add(a, b):" if clean else None
        found = {"severity": "high", "cwe": "CWE-639", "title": "Any record can be read", "quote": quote, "why": "w"}
        return {"findings": [found] if quote else []}

    return FakeHarness(
        {
            ("source-review", "source-review"): report,
            ("source-judge", "source-judge"): lambda c: {"verdict": "confirmed", "reason": "Seen in the code."},
        }
    )


def only_plant(root):
    plants = root / "security" / "plants"
    for p in plants.glob("*.yaml"):
        p.unlink()
    (plants / "calc-open.yaml").write_text(yaml.safe_dump(PLANT))


@pytest.mark.parametrize(
    ("planted", "clean", "quality"), [(True, False, 1.0), (False, False, 0.5), (True, True, 0.5)],
    ids=["good", "misses-it", "cries-wolf"],
)  # fmt: skip
def test_a_review_is_scored_on_the_flaw_and_on_staying_quiet(line, planted, clean, quality):
    only_plant(line.f.root)
    data = bench.run_suite(
        line.f,
        line.con,
        "source-review-models",
        harness_for=lambda g, v: reviewer(planted, clean),
        variants=["current"],
    )
    [r] = data["results"]
    assert r["quality"] == quality and r["case"] == "calc-open"
    assert r["detail"]["found_the_flaw"] is planted and r["detail"]["quiet_without_it"] is not clean


def test_changing_a_review_agent_brings_the_gate_in(line):
    assert bench.stages_touched(line.f, ["agents/source-judge.yaml"]) == ["source-review"]


def test_the_gate_replays_the_planted_flaws_and_stops_a_review_that_got_worse(line):
    root = line.f.root
    only_plant(root)
    models = {"main": reviewer(True, False), "branch": reviewer(False, False)}
    v = bench.gate(line.f, line.con, root, root, ["agents/source-judge.yaml"], harness_for=lambda g, v: models[v.name])
    st = v["stages"]["source-review"]
    assert (st["main"]["quality"], st["branch"]["quality"], v["pass"]) == (1.0, 0.5, False)


def test_a_model_that_declines_is_asked_once_and_earns_nothing(line):
    only_plant(line.f.root)
    h = FakeHarness({("source-review", "source-review"): lambda c: {"_unparseable": "", "_finish": "SAFETY"}})
    data = bench.run_suite(line.f, line.con, "source-review-models", harness_for=lambda *a: h, variants=["current"])
    [r] = data["results"]
    assert r["quality"] == 0 and len(r["detail"]["not_read"]) == 2 and "declined" in r["detail"]["not_read"][0]
    assert len(h.calls) == 2  # one for each copy of the file, no paid retry


def test_a_frontend_plant_note_is_removed_too():
    from swfactory.bench import PLANT_NOTE

    jsx = '  {/* PLANTED for a drill */}\n  <p dangerouslySetInnerHTML={{ __html: body }} />'
    ts = "  // PLANTED for a drill\n  el.innerHTML = body;"
    for code in (jsx, ts):
        left = PLANT_NOTE.sub("", code)
        assert "PLANTED" not in left and ("innerHTML" in left or "dangerouslySetInnerHTML" in left)
