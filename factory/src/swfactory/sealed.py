"""Sealed acceptance scenarios (R6.4).

QA writes scenarios from the approved spec before the Dev starts. They are stored outside the worktree, in
runs/<ticket>/sealed/, with a sha256 manifest, and the digest is recorded on the ticket. The Dev's context never
includes them: its inputs are built from the spec, the plan and worktree files, and the scenarios are not in the
worktree. At verify they are re-hashed (a mismatch fails closed), copied into the repo's sealed dir (kept out of
every diff and commit), run beside the visible tests, and removed again.

What flows back is pass/fail per scenario and its criterion. Never the scenario text or the runner's output tail
(test runners print the assertion source); those stay in runs/<ticket>/sealed/ for people.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path

MANIFEST = "manifest.json"


@dataclass(frozen=True)
class Scenario:
    """A file to seal that belongs to no criterion (QA's setup check)."""

    name: str
    content: str
    criterion: int = 0


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def spec_sha(spec_json: str) -> str:
    return _sha(spec_json or "")


def digest_of(files: list[dict], run: dict) -> str:
    """Covers every file and how they run (dir + command), so editing the repo's profile can't switch them off."""
    return _sha(json.dumps([sorted((f["name"], f["sha256"]) for f in files), run.get("dir"), run.get("command")]))


def set_aside(store: Path, why: str, at: float) -> Path | None:
    """Keep an old store for audit (a re-spec or a failed integrity check) and free the name for a fresh seal."""
    if not store.exists():
        return None
    dst = store.with_name(f"{store.name}-{why}-{int(at)}")
    store.rename(dst)
    return dst


def seal(store: Path, scenarios: list, at: float, run: dict, by: str = "qa") -> dict:
    """Write each scenario and the manifest. Returns the manifest (names, criteria, hashes, digest; no content).
    `run` is the profile's {dir, command} at seal time: verify runs from this snapshot, not from the worktree."""
    store.mkdir(parents=True, exist_ok=True)
    files, seen = [], set()
    for s in scenarios:
        if s.name in seen or s.name == MANIFEST:
            continue
        seen.add(s.name)
        (store / s.name).write_text(s.content)
        files.append({"name": s.name, "criterion": s.criterion, "sha256": _sha(s.content)})
    run = {"dir": run["dir"].rstrip("/"), "command": run["command"]}
    manifest = {"files": files, "run": run, "digest": digest_of(files, run), "sealed_at": at, "by": by}
    (store / MANIFEST).write_text(json.dumps(manifest, indent=2))
    return manifest


def command_for(command: str, rel_dir: str, name: str) -> str:
    """The sealed command for one scenario file: {path}, {name} and {dir} filled in, in that order."""
    return command.replace("{path}", f"{rel_dir}/{name}").replace("{name}", name).replace("{dir}", rel_dir)


def check(store: Path, digest: str) -> tuple[dict | None, str]:
    """Re-hash every sealed file against the manifest and the digest recorded on the ticket. ('' = intact.)"""
    mf = store / MANIFEST
    if not mf.exists():
        return None, "the sealed manifest is missing"
    manifest = json.loads(mf.read_text())
    if manifest.get("digest") != digest or digest_of(manifest["files"], manifest.get("run") or {}) != digest:
        return None, "the sealed manifest does not match the digest recorded when the scenarios were sealed"
    for f in manifest["files"]:
        p = store / f["name"]
        if not p.exists() or _sha(p.read_text()) != f["sha256"]:
            return None, f"sealed scenario {f['name']} was changed after sealing"
    return manifest, ""


class Staged:
    """Copies the sealed files into the worktree for one verify run, then removes exactly what it wrote."""

    def __init__(self, worktree: Path, rel_dir: str, store: Path, manifest: dict):
        self.dir = (worktree / rel_dir).resolve()
        if worktree.resolve() not in self.dir.parents:
            raise ValueError(f"sealed dir {rel_dir!r} must be inside the repo")
        self.store, self.manifest = store, manifest
        self.created_dir = False
        self.written: list[Path] = []

    def __enter__(self) -> Staged:
        if not self.dir.exists():
            self.dir.mkdir(parents=True)
            self.created_dir = True
        names = [f["name"] for f in self.manifest["files"]]
        extra = (
            ["__init__.py"] if any(n.endswith(".py") for n in names) and not (self.dir / "__init__.py").exists() else []
        )
        for n in names:
            shutil.copyfile(self.store / n, self.dir / n)
            self.written.append(self.dir / n)
        for n in extra:  # so `unittest`/`pytest` can import the scenarios as a package
            (self.dir / n).write_text("")
            self.written.append(self.dir / n)
        return self

    def __exit__(self, *exc) -> None:
        if self.created_dir:
            shutil.rmtree(self.dir, ignore_errors=True)
            return
        for p in self.written:
            p.unlink(missing_ok=True)
        shutil.rmtree(self.dir / "__pycache__", ignore_errors=True)
