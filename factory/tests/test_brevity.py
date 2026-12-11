from swfactory import brevity
from swfactory.schemas import Criterion, Spec


def test_leading_questions_are_detected():
    assert brevity.is_leading("Weekdays only, right?")
    assert brevity.is_leading("I assume CSV is fine?")
    assert brevity.is_leading("Should we just use the default?")
    assert not brevity.is_leading("Which days can a reminder be snoozed to?")


def test_question_that_gives_away_its_prediction():
    assert brevity.leaks_prediction("Should the export be CSV with a header row?", "CSV with a header row")
    assert not brevity.leaks_prediction("Which file format should the export use?", "CSV with a header row")


def test_answer_matching():
    assert brevity.answer_matches("status and priority", "Status and priority, please")
    assert not brevity.answer_matches("the assignee", "every project member gets an email")


def test_options_are_shuffled_deterministically_and_unranked():
    opts = ["CSV (recommended)", "JSON", "XLSX"]
    a, b = brevity.shuffled(opts, "FACT-1:1:1"), brevity.shuffled(opts, "FACT-1:1:1")
    assert a == b and sorted(a) == ["CSV", "JSON", "XLSX"]
    assert all("recommended" not in o for o in a)


def test_questions_comment_limits_and_numbering():
    body = brevity.questions_comment([("x" * 400, []), ("Which fields?", ["a", "b"])], 1)
    lines = body.splitlines()
    assert lines[1].startswith("1. ") and len(lines[1]) <= brevity.MAX_QUESTION_CHARS + 3
    assert lines[2] == "2. Which fields?" and lines[3] == "   Options: a / b"


def test_parse_numbered_variants():
    assert brevity.parse_numbered("1. yes\n2) status\nand priority\nQ3: nobody", 3) == {
        1: "yes",
        2: "status and priority",
        3: "nobody",
    }
    assert brevity.parse_numbered("just this", 1) == {1: "just this"}
    assert brevity.parse_numbered("free text", 2) == {}


def test_spec_is_fitted_to_15_lines():
    crit = [Criterion(given="g", when=f"w{i}", then="t") for i in range(8)]
    spec = Spec(summary="s", criteria=crit, assumptions=[f"a{i}" for i in range(5)], out_of_scope=["x"])
    fitted, trimmed = brevity.fit_spec(spec)
    assert trimmed and len(brevity.render_spec(fitted)) <= brevity.MAX_SPEC_LINES
    assert len(fitted.criteria) == 8  # criteria are kept; assumptions and out-of-scope go first


def test_commands():
    assert brevity.command("/approve") == "approve"
    assert brevity.command("looks good\n/approve-plan") == "approve-plan"
    assert brevity.command("/trust l1") == "trust L1"
    assert brevity.command("I approve of this") is None
