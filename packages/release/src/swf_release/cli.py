"""release: try a version before anybody uses it.

    release canary --tree .                  build it, start it, send it the declared journeys, take it down again
    release canary --tree . -o release.json  and leave what happened as a record

How it is started and what it is sent come from `release:` in the repo's .factory/profile.yaml. It runs on this
computer only, in a container with no way out, and no command takes an address. Exit code 1: over a budget, or it did
not come up."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

import yaml
from pydantic import ValidationError
from swf_records import Health, Release, write
from swf_records.parts import StagingError
from swf_records.releases import ReleaseProfile, curl, over_budget

from .staging import DockerStaging, LocalStaging


def _declared(tree: Path, profile: str) -> ReleaseProfile:
    said = (yaml.safe_load((tree / profile).read_text(encoding="utf-8")) or {}).get("release")
    if not said:
        raise ValueError(f"{profile} has no `release:`, so nobody knows how this repo is started")
    return ReleaseProfile.model_validate(said)


def _commit(tree: Path) -> str:
    p = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tree, capture_output=True, text=True)
    return p.stdout.strip() if p.returncode == 0 else ""


def cmd_canary(a) -> int:
    tree = a.tree.resolve()
    how = _declared(tree, a.profile)
    here = LocalStaging() if a.local else DockerStaging(f"alone-{os.getpid()}", None, a.forwarder)
    began, rid = time.time(), int(time.time())
    said = {"id": str(rid), "repo": tree.name, "commit": _commit(tree), "where": here.kind, "started_at": began}
    live, res, breach = None, None, []
    try:
        live = here.start(rid, tree, how, dict(e.split("=", 1) for e in a.env))
        res = here.canary(live, how, a.journeys, tag="r", budget=a.error_budget)
        breach = over_budget(res, a.error_budget, a.p95_ms)
        if breach:
            print(here.logs(live)[-2000:], file=sys.stderr)
    except StagingError as e:
        breach = [str(e)]
    finally:
        if live:
            here.stop(live)
    if res:
        print(f"{res['requests']} requests, {res['error_rate']:.1%} failed, p95 {res['p95_ms']:.0f} ms")
        for f in res["failures"]:
            print(curl("$STAGING", f), file=sys.stderr)
    for b in breach:
        print(b, file=sys.stderr)
    if a.out:
        health = Health(**{k: res[k] for k in ("requests", "errors", "error_rate", "p95_ms")}) if res else Health()
        # A version that did well was tried, and nobody has released it.
        status = "failed" if not res else "rolled_back" if breach else "canary"
        write(a.out, Release(**said, status=status, health=health, decided_at=time.time()))
    return 1 if breach else 0


def _pair(text: str) -> str:
    if "=" not in text:
        raise argparse.ArgumentTypeError("NAME=value")
    return text


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="release", description="Try a version before anybody uses it")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("canary", help="start this version, send it traffic, and say how it did")
    c.add_argument("--tree", type=Path, default=Path("."), help="a checkout of the version")
    c.add_argument("--profile", default=".factory/profile.yaml")
    c.add_argument("--local", action="store_true", help="a process on this computer, with your rights, and no Docker")
    c.add_argument("--journeys", type=int, default=10)
    c.add_argument("--error-budget", type=float, default=0.02, help="the share of requests that may fail")
    c.add_argument("--p95-ms", type=float, default=1500)
    c.add_argument("--env", action="append", type=_pair, default=[], metavar="NAME=value")
    c.add_argument("--forwarder", default="python:3.12-alpine", help="an image with python3, to reach the container")
    c.add_argument("-o", "--out", type=Path)
    c.set_defaults(fn=cmd_canary)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    try:
        return a.fn(a)
    except ValidationError as e:
        print("; ".join(f"{'.'.join(map(str, p['loc']))}: {p['msg']}" for p in e.errors()[:5]), file=sys.stderr)
    except (ValueError, OSError, yaml.YAMLError) as e:
        print(e, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
