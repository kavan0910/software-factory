"""The six records the parts of a software factory exchange. A part reads and writes these and never another part's
database, so any part can be used alone, replaced, or fed by a person's own tools.

    component  a piece of the system: what it is for, who owns it, what it needs, where it runs
    decision   a design choice and why; a temporary one says where it should go and when to look again
    plan       what was asked for, how it will be built, and who approved it
    change     a branch: what it touches, and the evidence that it works
    finding    a flaw, its proof, and whether the proof still works
    release    a version that was put live, how it did, and whether it was rolled back

Every record says its format: `"schema": "factory.change/1"`. Within a version, fields are only ever added, and a reader
keeps the ones it does not know. A change that would break a reader gets a new version, which an older reader refuses.
"""

from .io import RecordError, dump, load, read, write
from .models import (
    KINDS,
    ApiBreak,
    Change,
    Check,
    Component,
    Criterion,
    Decision,
    DecisionAnswer,
    Finding,
    Health,
    PatternBreak,
    Plan,
    Proof,
    Record,
    Release,
    Subtask,
)

__all__ = [
    "KINDS",
    "ApiBreak",
    "Change",
    "Check",
    "Component",
    "Criterion",
    "Decision",
    "DecisionAnswer",
    "Finding",
    "Health",
    "PatternBreak",
    "Plan",
    "Proof",
    "Record",
    "RecordError",
    "Release",
    "Subtask",
    "dump",
    "load",
    "read",
    "write",
]
