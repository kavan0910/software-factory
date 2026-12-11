# The factory

The Software Factory engine: a ticket-to-pull-request line defined as code (layer 00), with the spine from the
plan's Phase 1 built and tested. Plan: [`../docs/software-factory-plan.html`](../docs/software-factory-plan.html).

## Status

| Phase | Built | Not yet |
|---|---|---|
| 0 · Setup | Factory-as-code tree, pydantic schemas and `factory validate`; sandbox image + egress proxy ([`sandbox/`](sandbox/README.md), selftest 13/13); graphify on the host; pilot app repo | Jira project, Anthropic key, Firecrawl key (need accounts) |
| 1 · Spine | Blueprint engine (enforced, resumable, pausable); tracker interface with a local stand-in and a Jira Cloud adapter; harness interface (fake, Agent SDK, Claude Code headless); run recording; usage telemetry and the $15/$30 budget guard; PM + TPM clarify loop with sealed predictions; spec and `/approve`; trust-gated plan approval (L0–L2) | Real model calls (off by design until approved); live Jira |
| 2+ | States are declared in the blueprint and hold the ticket | Agent team to PR, scorers, benchmarks, console, … |

## Run it

```bash
cd factory
uv sync                                   # Python 3.12; the venv lives in .venv.nosync (see below)
uv run factory validate
uv run factory tracker create --title "Filter tasks by status" --reporter alice --assign
uv run factory tick                       # or: uv run factory run   (polls every 3 min)
uv run factory tracker show FACT-1        # the thread, as the creator sees it
uv run factory tracker comment FACT-1 --author alice "1. ...\n2. ..."
uv run factory status FACT-1              # transitions, agent runs with cost, sealed predictions
uv run pytest                             # 55 tests
```

`factory pause | resume [KEY] | stop`, `factory trust show | set USER L0|L1|L2`.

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
| `src/swfactory/` | the engine: `config`, `db`, `orchestrator`, `brevity`, `trust`, `schemas`, `tracker/`, `harness/`, `cli` |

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

## Why `.nosync`

This repo lives in iCloud-synced `~/Documents`. iCloud marks files inside a `.venv` as hidden, and Python 3.12 then
skips hidden `.pth` files, so the package can't be imported. It would also sync a live SQLite file. The virtualenv
(`.venv` → `.venv.nosync`), the state databases and `runs.nosync/` therefore live in folders iCloud ignores.
