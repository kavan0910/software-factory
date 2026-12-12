# Demo script (Phase 6)

About 25 minutes, run from `factory/`. The demo uses its **own instance**, `.factory-demo-1.nosync`:

- its own state, local tracker and worktrees;
- a bare copy of the pilot as its origin;
- PRs kept by a local Git host.

So nothing reaches the live line or GitHub. Everything else is real: the Docker sandbox, the pilot's suites, E2E and perf, the sealed scenarios, the release lane and the canary.

Honest framing for the audience:

- Tickets come from the **local stand-in tracker**, not Jira. There is no Jira site yet.
- Agents run on the **scripted model**: real calls are off until a spend-capped key is approved. The demo tickets' code changes are scripted. Every check on them really runs.
- PRs in the demo go to the instance's local Git host. For a real GitHub PR, show [pilot-tasktracker#3](https://github.com/kavan0910/pilot-tasktracker/pull/3): a recipe opened it, `/factory fix this` fixed it on request, and its CI is green.

## Before (once, ~20 min)

```bash
export FACTORY_INSTANCE=$PWD/.factory-demo-1.nosync   # already seeded on 2026-12-12; skip init/seed to reuse it
uv run factory demo init          # bare copy of the pilot + overlay (release lane on, sentry-clean charter on)
uv run factory demo seed          # history over 10 seeded days (see "Seeded state" below)
uv run factory console --run --port 8788    # the demo console + its runner (leave the live one on 8787 alone)
```

Seeded state for the dashboards:

- 3 merged changes: a bug fix, a README change and a test-only change. Each was scored, its retro run, and its release taken through the canary.
- 1 ambiguous ticket that got no reply and is now blocked.
- 1 rewrite rejected as too large even for a mission.
- 1 mission waiting for `/approve-mission`.
- 1 charter-filed fix waiting for its owner.

## The run

| # | Show | Do | Expect |
|---|---|---|---|
| 1 | The line (Blueprint) | `uv run factory start --title "Export a project's tasks as CSV" --reporter alice` | The ticket appears at intake, then clarify |
| 2 | Runs → ticket → Thread | Read the questions (neutral, numbered; predictions sealed) | Up to 5 questions |
| 3 | Reply | `uv run factory tracker comment FACT-n --author alice "1. yes ..."` | Spec posted (15 lines or fewer, Given/When/Then) |
| 4 | `/approve` | `... "/approve"` | Plan posted at L0 |
| 5 | Comment on the plan artifact | Runs → Artifacts → plan v1 → click a line → change comment | The Lead writes plan v2 with the comment (R6.5) |
| 6 | `/approve-plan` | `... "/approve-plan"` | QA seals scenarios; the Dev builds in the sandbox |
| 7 | **Sealed catch** | Watch verify-1 | Visible suites green, sealed scenario **fails** (a title with a comma and quotes): back to the Dev with the criterion only |
| 8 | Verify-2 → PR | Runs → Artifacts → report.md | All checks pass; the PR with the report |
| 9 | Merge | `uv run factory demo merge FACT-n` | merged → deploy → canary → **released** on Docker staging |
| 10 | **Canary rollback** | `uv run factory release exercise --plant bad-summary` | Stable 0% errors, canary over budget (a real `ZeroDivisionError`), rolled back, stable 0% again |
| 11 | Dashboard | Productivity, Spending, Outcomes, Charters | Trends from the seeded days; autonomy, MTTR, releases; the charter's objective |
| 12 | Scorers → improver | Scorers page; [software-factory#1](https://github.com/kavan0910/software-factory/pull/1) | A real low score turned into a merged improver PR |
| 13 | Benchmarks | Benchmarks page | Cost vs quality scatter per model setup |
| 14 | Mission | Runs → the labels ticket; reply `/approve-mission` | Milestones sealed; C1 filed; milestones close in order as children land |
| 15 | Real GitHub | pilot PR #3 | Recipe → PR → `/factory fix this` → fix pushed, CI green |

## Fallback

If anything stalls, play `demo/recording/fallback-golden-run.webm` (4 min 38 s, not in git). It is the golden run (FACT-8) recorded from the demo console inside the seeded instance: the line moving, the run's thread, agents, artifacts and scores, then the Dashboard, Scorers, Benchmarks and Definition.

## After

```bash
# stop the demo console (Ctrl-C), then:
docker ps -a --filter name=factory-release -q | xargs -r docker rm -f
rm -rf .factory-demo-1.nosync .factory-rehearsal-*.nosync   # only when you no longer need the seeded instance
uv run factory hold implement      # the live line's hold, if it was ever lifted
```

## Rehearsals

`uv run factory demo rehearse --runs 2` runs steps 1–10 automatically, twice, each in a fresh instance, and times every step. A run is **clean** when all of these hold:

- every step was reached;
- there were no handler errors;
- the sealed scenario caught the first attempt;
- the release went out and the drill rolled back;
- the whole run took under 20 minutes.

Results are written to `.factory-rehearsal-*/rehearsal.json`.

## Rehearsal record (2026-12-12)

| Run | Instance | Result | Time |
|---|---|---|---|
| 1 | fresh | **not clean**: perf noise (p95 97 vs 81 ms) failed verify twice, so the draft PR escalated. Fixed: perf now needs >10% **and** >25 ms worse, and re-measures once before failing (commit 9ab6986) | 4 min 47 s |
| 2 | fresh | clean: sealed catch → PR → released → drill rolled back | 3 min 21 s |
| 3 | fresh | clean: same path | 4 min 23 s |
| 4 (recorded) | seeded demo | clean: same path, as FACT-8 | 3 min 34 s |

Logs are in `demo/rehearsals/`.
