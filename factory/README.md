# The factory

The Software Factory engine: a ticket-to-pull-request line defined as code (layer 00), with the spine from the
plan's Phase 1 built and tested. Plan: [`../docs/software-factory-plan.html`](../docs/software-factory-plan.html).

## Status

| Phase | Built | Not yet |
|---|---|---|
| 0 · Setup | Factory-as-code tree, pydantic schemas and `factory validate`; sandbox image + egress proxy ([`sandbox/`](sandbox/README.md), selftest 13/13); graphify on the host; pilot app repo | Jira project, Anthropic key, Firecrawl key (need accounts) |
| 1 · Spine | Blueprint engine (enforced, resumable, pausable); tracker interface with a local stand-in and a Jira Cloud adapter; harness interface (fake, Agent SDK, Claude Code headless); run recording; usage telemetry and the $15/$30 budget guard; PM + TPM clarify loop with sealed predictions; spec and `/approve`; trust-gated plan approval (L0–L2) | Real model calls (off by design until approved); live Jira |
| 2 · Build & verify | Per-ticket git worktree + Docker sandbox; Dev edits from the agent-ready index and patterns (path-checked, sensitive paths gated); verify = the repo's suites + Playwright + Perf vs main (+10% limit) + QA per criterion + Security review; rework with failing evidence only (≤3), then a draft PR + escalation; the Lead's report (Markdown + JSON from the run store); PR via gh; ticket comment with the link + 3-line summary; review changes loop back | Real Dev reasoning (scripted demo edits until real calls are approved); parallel verifiers (sequential for now, 16 GB) |
| 3+ | States are declared in the blueprint and hold the ticket | Scorers, lessons, improver, benchmarks, console, … |

## Run it

```bash
cd factory
uv sync                                   # Python 3.12
uv run factory validate
uv run factory tracker create --title "Filter tasks by status" --reporter alice --assign
uv run factory tick                       # or: uv run factory run   (polls every 3 min)
uv run factory tracker show FACT-1        # the thread, as the creator sees it
uv run factory tracker comment FACT-1 --author alice "1. ...\n2. ..."
uv run factory status FACT-1              # transitions, agent runs with cost, sealed predictions
uv run pytest                             # 64 tests
```

`factory pause | resume [KEY] | stop`, `factory hold STATE... [--release]` (stop the line at a state, for step-by-step demos), `factory trust show | set USER L0|L1|L2`.

## Layout

| Path | What it is |
|---|---|
| `factory.yaml` | the factory: tracker, harness, models and prices, budgets, paths, repos, trust and clarification settings |
| `stages/blueprint.yaml` | the declared state graph; the orchestrator rejects anything not declared here |
| `agents/*.yaml` | one file per role: model tier, stages, output schema, skills, registry tools, prompt |
| `tools/*.yaml` | the tool registry; agents get tools on demand, never every schema |
| `skills/*/SKILL.md` | skills injected into a role's prompt (brevity, lessons, tdd, self-review) |
| `scorers/ benchmarks/ automations/ runners/ self-improvement/` | declared for Phases 3, 4 and 11 |
| `sandbox/` | per-ticket Docker sandbox and egress allowlist proxy |
| `src/swfactory/` | the engine: `config`, `db`, `orchestrator` (Phase 1 handlers), `build` (Phase 2 handlers), `workspace`, `runner`, `verify`, `report`, `githost`, `profile`, `brevity`, `trust`, `schemas`, `tracker/`, `harness/`, `cli` |
| `fixtures/fake/` | scripted model outputs for known demo tickets (the fake model can't write code) |

## How the pieces behave

- **Only the orchestrator talks to the tracker.** Agents return typed JSON (`schemas.py`); comments are built by
  `brevity.py` with hard limits. Question comments are built from the question text only.
- **Sealed predictions (R5.1).** Every question is stored with PM's predicted answer and confidence, hashed and
  timestamped *before* it is posted (`predictions` table, `runs.nosync/<ticket>/clarify/round-N.sealed.json`
  holds hashes only). A question that gives away its own prediction is dropped; leading wording is flagged and
  excluded from the hit rate. Replies are compared with the predictions afterwards.
- **Clarification policy.** At most 5 numbered questions; a reminder at 24h, blocked at 72h, escalated after 3
  rounds. Any reply other than `/approve` revises the spec; the spec is at most 15 lines with Given/When/Then.
- **Trust (R4.1).** Per user × repo. L0 waits for `/approve-plan`; L1 auto-approves small/medium plans after a 2h
  veto window; L2 is informational. Large, schema, sensitive or pattern-breaking plans always wait. `/trust L1` in
  a ticket or `factory trust set` overrides; every change is logged.
- **Recording and budget.** Every agent call goes through `run_agent`, which writes `runs.nosync/<ticket>/<agent>/
  <attempt>/` (input, system prompt, transcript, output, usage), records tokens and cost, flags the $15 soft
  budget and stops the ticket at $30 (`over-budget`).
- **Resumable.** All state is in SQLite and every comment is posted idempotently, so a crash, sleep or restart
  picks up where it left off without double-posting.
- **Real model calls are off.** `harness.default: fake` runs a scripted model priced at real rates. The Agent SDK
  and `claude -p` harnesses exist but refuse to run until `harness.allow_real_calls: true` and a key is in the
  Keychain (`security add-generic-password -s factory/anthropic -a api-key -w`).
- **Going live on Jira.** Set `tracker.kind: jira`, fill `tracker.jira.site` and `email`, and store the bot's token:
  `security add-generic-password -s factory/jira -a <bot email> -w`.

## Phase 2 in one paragraph

After `/approve-plan` no person is needed until review. The orchestrator checks out a worktree on branch
`factory/<ticket>` and starts the ticket's sandbox; the Dev gets the spec, its subtasks, `patterns.toon` and the
files the plan and the agent-ready index point to, and returns edits (`write`, `replace`, `append`, `delete`) that
are applied with path checks (never outside the worktree or in `.git`; sensitive paths only on a flagged plan).
Verify installs, runs the profile's suites and lint, Playwright, and Locust on the branch and on main (fail at
+10% p95); QA maps the results to each criterion and Security reviews the diff. Any failure sends only its
evidence back to the Dev, at most 3 times; then the PR opens as a draft and the ticket escalates. Otherwise the
Lead's report (summary and risks from the Lead, every number from the run store) becomes the PR body, the branch
is pushed with host credentials, the PR is opened with `gh`, and the ticket gets the link and a 3-line summary.
Review comments that request changes go back to the Dev as evidence; a merge moves the ticket on. Build and test
artifacts are excluded from every change, and bytecode is never written during runs (stale `.pyc` files after a
same-second edit would test old code).

## Why `.nosync`

The state databases (`.factory-state.nosync/`) and `runs.nosync/` keep the `.nosync` suffix from when this repo
lived in iCloud-synced `~/Documents` (iCloud skips such folders). The repo now lives in `~/code`.
