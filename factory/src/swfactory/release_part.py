"""Which release part this factory uses.

`subsystems.release` in factory.yaml: `builtin` (packages/release), `off`, or `package.module:function` for another one
that does what swf_records.parts.Releasing says. It keeps no database: the releases are the line's.

The part puts a version up and measures it. Which commit, whether it stays, the rollback, the incident and the hot-fix
are the line's (release.py). `release.enabled` says whether this factory releases at all, and `off` says that nothing
here could: either one sends a merged ticket straight to the watch for reverts."""

from __future__ import annotations

import hashlib

from swf_records.parts import Releasing

from . import parts

FORWARDER = "factory-sandbox:0.1.0"  # already built for the sandbox


def part(f) -> Releasing | None:
    return parts.get("release", f, Releasing, _ours)


def on(f) -> bool:
    return f.spec.release.enabled and f.spec.subsystems.release != "off"


def _ours(f) -> Releasing:
    from swf_release import DockerStaging, LocalStaging

    if f.spec.release.staging == "local":
        return LocalStaging()
    return DockerStaging(instance_ns(f), f.root, FORWARDER)


def instance_ns(f) -> str:
    """A short, stable id for this factory instance (its state DB), used to namespace shared Docker names."""
    return hashlib.sha1(str(f.path(f.spec.paths.state_db).resolve()).encode()).hexdigest()[:8]
