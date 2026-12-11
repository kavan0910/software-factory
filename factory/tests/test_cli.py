"""The `factory` CLI against a private copy of the factory (local tracker, fake model)."""

from swfactory.cli import main


def run(root, *args, capsys=None):
    code = main(["--root", str(root), *args])
    out = capsys.readouterr().out if capsys else ""
    return code, out


def test_cli_drives_a_ticket_from_creation_to_plan(factory_root, capsys):
    code, out = run(
        factory_root,
        "tracker",
        "create",
        "--title",
        "Filter tasks by status",
        "--reporter",
        "alice",
        "--assign",
        capsys=capsys,
    )
    assert code == 0 and out.strip() == "FACT-1"
    assert run(factory_root, "tick", capsys=capsys)[0] == 0
    code, out = run(factory_root, "tracker", "show", "FACT-1", capsys=capsys)
    assert "status: Awaiting creator" in out and "1. " in out
    run(
        factory_root,
        "tracker",
        "comment",
        "FACT-1",
        "--author",
        "alice",
        "1. a count of matches\n2. status and priority\n3. members of the project",
        capsys=capsys,
    )
    run(factory_root, "tick", capsys=capsys)
    run(factory_root, "tracker", "comment", "FACT-1", "--author", "alice", "/approve", capsys=capsys)
    run(factory_root, "tick", capsys=capsys)
    code, out = run(factory_root, "status", capsys=capsys)
    assert "FACT-1" in out and "awaiting-plan-approval" in out and "line: running" in out
    code, out = run(factory_root, "status", "FACT-1", capsys=capsys)
    assert "sealed predictions (never posted)" in out and "lead  plan" in out
    code, out = run(factory_root, "tracker", "list", capsys=capsys)
    assert "FACT-1" in out and "Awaiting approval" in out


def test_cli_pause_resume_stop_and_trust(factory_root, capsys):
    assert "line paused" in run(factory_root, "pause", capsys=capsys)[1]
    assert run(factory_root, "tick", capsys=capsys)[1].strip() == '{"paused": true}'
    assert "line resumed" in run(factory_root, "resume", capsys=capsys)[1]
    assert "stop requested" in run(factory_root, "stop", capsys=capsys)[1]
    code, out = run(factory_root, "trust", "set", "alice", "L2", capsys=capsys)
    assert code == 1 and "L2 needs L1" in out
    code, out = run(factory_root, "trust", "set", "alice", "L1", capsys=capsys)
    assert code == 0 and "L1" in out
    assert "alice" in run(factory_root, "trust", "show", capsys=capsys)[1]


def test_cli_reports_an_invalid_definition(factory_root, capsys):
    (factory_root / "factory.yaml").write_text("name: x\n")
    assert main(["--root", str(factory_root), "validate"]) == 1
    assert main(["--root", str(factory_root), "tick"]) == 2
