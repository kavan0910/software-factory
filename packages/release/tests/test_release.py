"""The release part with nothing of the factory installed."""

from __future__ import annotations

import sys

import pytest
import yaml
from swf_records import read
from swf_records.parts import Live, StagingError
from swf_records.releases import ReleaseProfile, over_budget
from swf_records.testing import APP, ReleaseContract
from swf_release import DockerStaging, LocalStaging, cli, staging


class TestLocal(ReleaseContract):
    def make(self):
        return LocalStaging()


@pytest.fixture
def repo(tmp_path):
    def make(traffic):
        (tmp_path / "app.py").write_text(APP)
        (tmp_path / ".factory").mkdir(exist_ok=True)
        release = {"start": f"{sys.executable} app.py {{port}}", "traffic": traffic}
        (tmp_path / ".factory" / "profile.yaml").write_text(yaml.safe_dump({"name": "x", "release": release}))
        return ["canary", "--tree", str(tmp_path), "--local", "--journeys", "3", "-o", str(tmp_path / "r.json")]

    return make


def test_a_good_version_passes_and_is_not_called_released(repo, tmp_path, capsys):
    assert cli.main(repo(["/a"])) == 0
    r = read(tmp_path / "r.json", "release")
    assert (r.status, r.where, r.health.requests, r.health.errors) == ("canary", "local", 3, 0)
    assert "3 requests, 0.0% failed" in capsys.readouterr().out


def test_a_bad_one_fails_and_shows_how_to_see_it(repo, tmp_path, capsys):
    assert cli.main(repo(["/a", "/bad"])) == 1
    assert read(tmp_path / "r.json", "release").status == "rolled_back"
    err = capsys.readouterr().err
    assert "curl -s -X GET '$STAGING/bad'" in err and "ERROR in bad" in err and "requests failed (budget" in err


def test_one_that_does_not_start_is_a_failure(repo, tmp_path, capsys):
    args = repo(["/a"])
    (tmp_path / "app.py").write_text("raise SystemExit('no database')")
    assert cli.main(args) == 1 and "no database" in capsys.readouterr().err
    assert read(tmp_path / "r.json", "release").status == "failed"


def test_what_is_missing_is_said(tmp_path, capsys):
    (tmp_path / "p.yaml").write_text("name: x")
    assert cli.main(["canary", "--tree", str(tmp_path), "--profile", "p.yaml"]) == 2
    assert "has no `release:`" in capsys.readouterr().err
    with pytest.raises(StagingError, match="there is none here"):
        DockerStaging().start(1, tmp_path, ReleaseProfile(docker={"dockerfile": "factory:x"}), {})


def test_a_container_whose_forwarder_fails_is_not_left_behind(tmp_path, monkeypatch):
    ran = []

    def sh(self, *args, timeout=0, check=True):
        ran.append(args)
        if "-p" in args:
            raise StagingError("no such image")

    monkeypatch.setattr(DockerStaging, "_sh", sh)
    monkeypatch.setattr(DockerStaging, "_ensure_network", lambda self: None)
    with pytest.raises(StagingError, match="no such image"):
        DockerStaging("n").start(1, tmp_path, ReleaseProfile(docker={"dockerfile": "Dockerfile"}), {})
    assert ("docker", "rm", "-f", "factory-release-n-1", "factory-release-n-1-fwd") in ran[-2:]


def test_nothing_sent_is_not_a_pass():
    assert over_budget({"requests": 0, "error_rate": 0.0, "p95_ms": 0.0}, 0.02, 100)


def test_an_address_can_stand_for_a_version_that_runs_elsewhere():
    assert Live("https://staging.example").url == "https://staging.example"
    assert Live("a-container", 8123).url == "http://127.0.0.1:8123"


def test_docker_staging_names_carry_the_instance(tmp_path, monkeypatch):
    calls = []

    class Done:
        returncode, stdout, stderr = 0, "", ""

    def fake_sh(self, *args, timeout=1200, check=True):
        calls.append(args)
        return Done()

    monkeypatch.setattr(DockerStaging, "_sh", fake_sh)
    monkeypatch.setattr(staging, "wait_healthy", lambda url, s: True)
    prof = ReleaseProfile.model_validate({"health": "/h", "docker": {"dockerfile": "Dockerfile", "port": 8000}})
    a = DockerStaging("aaaa1111").start(3, tmp_path, prof)
    b = DockerStaging("bbbb2222").start(3, tmp_path, prof)
    assert a.ref == "factory-release-aaaa1111-3" and b.ref == "factory-release-bbbb2222-3"
    removed = [c[3] for c in calls if c[:3] == ("docker", "rm", "-f")]
    assert removed == ["factory-release-aaaa1111-3", "factory-release-bbbb2222-3"]  # never the other's container
