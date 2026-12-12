# self-improvement

Learning Loop 3, built in Phase 3 (`src/swfactory/improver.py`, `factory improve`).

1. Failing scores (`scores.passed = 0`, last `self_improvement.window_days`) are grouped by scorer; runs an earlier
   improver PR already covered are skipped.
2. The `improver` agent (Opus) gets the scorer, the failures with reasons and evidence, and the definition files
   that shape that behaviour (the scorer's `improves` file, the owner agent and its skills).
3. Its edits may touch only `self_improvement.editable` (agents, skills, stages, tools, scorers, factory.yaml),
   never the engine. The branch `improver/<scorer>-<n>` must pass `factory validate`.
4. The branch is pushed and a PR opens against `self_improvement.repo_url` with the evidence table. A person
   merges it; the benchmark gate (Phase 4) will replay past tickets first.
