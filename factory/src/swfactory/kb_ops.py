"""The `kb_...` actions of `service.Operator`: swf_knowledge.ops, with this factory's projects, events and sync.

When the knowledge part is not installed the actions are not there either, and asking for one says why."""

from __future__ import annotations

from . import confluence, db, knowledge_part, projects

try:
    from swf_knowledge.ops import KnowledgeOps as _Ops
except ModuleNotFoundError as e:
    if e.name != "swf_knowledge":
        raise

    class _Ops:  # type: ignore[no-redef]
        def __getattr__(self, name: str):
            if name.startswith("kb_") or name == "kb":
                raise knowledge_part.KnowledgeOff("the knowledge part is not installed (swf-knowledge)")
            raise AttributeError(name)


class KnowledgeOps(_Ops):
    """Mixed into service.Operator, which has `f`, `con` and `clock`."""

    @property
    def knowledge(self):
        projects.seed_default(self.con, self.f.spec)  # a factory used from the command line first has none yet
        return knowledge_part.builtin(self.f, self.con, self.clock)

    def note(self, kind: str, **detail) -> None:
        db.event(self.con, None, kind, self.clock(), **detail)

    def start_sync(self, project: str) -> None:
        confluence.start_sync(self.f, project)
