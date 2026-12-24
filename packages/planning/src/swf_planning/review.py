"""What is wrong with a plan, whoever wrote it, before a person spends time on it. No model."""

from __future__ import annotations

from pathlib import PurePosixPath

from pydantic import ValidationError
from swf_records import Plan
from swf_records.plans import spec_of, steps_of


def problems(plan: Plan) -> list[str]:
    out = []
    for part, read in (("spec", spec_of), ("steps", steps_of)):
        try:
            read(plan)
        except ValidationError as e:
            out += [f"{part}: {'.'.join(map(str, p['loc']))}: {p['msg']}" for p in e.errors()]
    n = len(plan.criteria)
    served = {c for s in plan.subtasks for c in s.criteria}
    out += [f"criterion {i} has no step that serves it" for i in range(1, n + 1) if plan.subtasks and i not in served]
    seen: set[str] = set()
    for s in plan.subtasks:
        if s.id in seen:
            out.append(f"step {s.id}: there are two with this id")
        seen.add(s.id)
        out += [f"step {s.id}: there is no criterion {c}" for c in s.criteria if not 1 <= c <= n]
        if not s.files:
            out.append(f"step {s.id}: it names no file")
        for f in s.files:
            p = PurePosixPath(f)
            if p.is_absolute() or ".." in p.parts or "\\" in f:
                out.append(f"step {s.id}: {f} is not a path inside the repo")
    return out
