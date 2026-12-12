# benchmarks

Measure the factory on its own tickets (Phase 4, `src/swfactory/bench.py`, Fig 8 in the plan).

| Folder | What it holds |
|---|---|
| `cases/` | one file per merged ticket (`factory bench case FACT-2`): the approved spec, plan and the creator's answers, `base_sha` (the commit the work started from, before the merge) and `oracle_tests` (the accepted tests, read at `oracle_sha`) |
| `variants/` | overlays on the definition: a model tier per agent, a removed skill, another harness. `current` is the baseline |
| `suites/` | a stage to replay, the variants to compare, the cases to use (Default Model Selection per stage, skill ablation) |

- **implement** replays the real implement → verify loop in an isolated line from `base_sha` (own state, tracker,
  Git host and work folder; no scoring, lessons or PRs; perf and e2e off) and stops at `report`. Then the oracle
  tests are copied over whatever the Dev wrote and run. Quality: the share of suites holding the accepted tests
  that pass, halved by any regression in the other suites. A Dev that changes nothing scores 0.
- **clarify, spec, plan, review** call the stage's agents directly and grade the output against the case: question
  Verbosity and sealed-prediction hits on the creator's real answers; recall of the approved criteria and the
  15-line limit; recall of the files the accepted change touched and criteria mapped to subtasks; QA agreeing with
  the accepted change.
- Every run writes `runs.nosync/_bench/<run>/results.json` and `report.html` (the cost vs quality scatter), and
  rows in the `bench_results` table.
- `factory bench promote RUN`: the best quality wins; within `gate.quality_tolerance` of it, the cheapest. The
  winner becomes the default through a PR. It refuses scripted-model results: the fake model returns the same
  output at every tier, so those runs measure cost only.
- **The improver gate:** every improver PR replays the stages its change touches (an agent's stages, or the stages
  of the agents using a changed skill or tool), main vs the branch, on every case. It passes when quality drops by
  no more than `gate.quality_tolerance` and cost rises by no more than `gate.cost_tolerance`; the verdict is posted
  on the PR. Dev and E2E changes also replay implement. A change that touches no replayable stage (a scorer, say)
  is reported as **not evaluated**, never PASS. Real-harness gate runs respect `spend_cap_usd`.
  `factory bench gate --pr N` runs it by hand, comparing against the PR's base commit.
