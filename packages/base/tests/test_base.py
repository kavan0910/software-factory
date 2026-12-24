import ast
import sqlite3
from pathlib import Path

import pytest
from swf_base import masking, redaction, sqlite

PACKAGES = Path(__file__).parents[2]


def test_a_package_never_imports_the_factory_or_another_part():
    """What makes a part separate. It may use the shared base and the records, and nothing else of ours."""
    for package in (p for p in PACKAGES.iterdir() if (p / "pyproject.toml").exists()):
        own = {d.name for d in (package / "src").iterdir()}
        for file in package.rglob("src/**/*.py"):
            for node in ast.walk(ast.parse(file.read_text())):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else []
                if isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module or ""]
                for top in {n.split(".")[0] for n in names}:
                    ours = top == "swfactory" or top.startswith("swf_")
                    assert not ours or top in own | {"swf_base", "swf_records"}, f"{file}: {top}"


def con():
    c = sqlite3.connect(":memory:", isolation_level=None)
    c.row_factory = sqlite3.Row
    for statement in sqlite.TABLES:
        c.execute(statement)
    return c


def test_the_shared_tables_are_enough_for_events_settings_and_leases():
    c = con()
    sqlite.event(c, None, "seen", 1.0, n=2)
    assert c.execute("SELECT detail FROM events").fetchone()["detail"] == '{"n": 2}'
    assert sqlite.acquire_lease(c, "sync", "a", now=0) is None
    assert sqlite.acquire_lease(c, "sync", "b", now=1) == "a"
    sqlite.release_lease(c, "sync", "a")
    assert sqlite.acquire_lease(c, "sync", "b", now=1) is None


def test_a_transaction_that_fails_leaves_nothing():
    c = con()
    with pytest.raises(RuntimeError), sqlite.transaction(c):
        sqlite.set_control(c, "k", "v")
        raise RuntimeError
    assert sqlite.get_control(c, "k") == ""


def test_secrets_and_personal_data_are_masked_without_the_factory():
    key = "gh" + "p_" + "a" * 36
    assert redaction.redact(f"token {key}") == "token [redacted]"
    m = masking.Masker(masking.ALL_KINDS, [])
    assert "ann@example.com" not in m.mask("write to ann@example.com")
