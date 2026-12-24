"""Our execution part (swf_records.parts.Building): one developer agent, told what was approved and what failed."""

from __future__ import annotations

from swf_records.parts import Ask, Job
from swf_records.plans import spec_of, steps_of
from swf_records.replies import Change


class Builder:
    def build(self, ask: Ask, job: Job) -> Change:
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
        if job.evidence:
            inputs["failing_evidence"] = job.evidence  # only what failed, never the whole reports
        if job.partial:
            inputs["partial_files"] = job.partial
        if job.so_far:  # its own work so far, so it can fix a file it created and not undo what already passes
            inputs["your_diff"] = job.so_far
            if job.so_far_cut:
                inputs["your_diff_note"] = job.so_far_cut
        if job.chore:
            inputs["recipe"] = job.chore
        return ask("dev", "implement", inputs)
