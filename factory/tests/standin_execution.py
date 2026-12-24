"""An execution part that shares nothing with ours. `make` asks the factory's Dev, so a whole line runs with it, and
that is how the tests run when swf-execution is not installed. `own` has no model at all."""

from swf_records.plans import spec_of, steps_of
from swf_records.replies import Change


class Bench:
    def build(self, ask, job):
        steps = steps_of(job.plan)
        inputs = {
            "ticket": job.ticket,
            "spec": spec_of(job.plan).model_dump(mode="json"),
            "subtasks": [s.model_dump() for s in steps.subtasks if s.owner == "dev"],
            "pattern_breaks": [b.model_dump() for b in steps.pattern_breaks],
            "patterns": job.patterns,
            "files": job.files,
            "loop": job.loop,
            "sensitive_paths": job.sensitive,
            "may_edit_sensitive": job.plan.touches_sensitive,
        }
        more = {"failing_evidence": job.evidence, "partial_files": job.partial, "your_diff": job.so_far}
        more |= {"your_diff_note": job.so_far_cut, "recipe": job.chore}
        return ask("dev", "implement", inputs | {k: v for k, v in more.items() if v})


class Own:
    def __init__(self):
        self.jobs, self.saw, self.edits = [], {}, None

    def build(self, ask, job):
        self.jobs.append(job)
        self.saw = {f: job.look.read(f) for f in [*job.look.files(), "../outside", "link.py", "tests/sealed/x.py"]}
        return Change(edits=self.edits(job), tests_added=["tests/test_sub.py"], summary="Adds sub")


def make(settings):
    return Bench()


def own(settings):
    return Own()
