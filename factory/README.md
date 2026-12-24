# The factory

Overview and quick start: the [repo README](../README.md).

The Software Factory engine: a ticket-to-pull-request line defined as code (layer 00), built and tested through
the plan's Phase 11, with Phase 6 (demo readiness) done last, as the plan says. Plan: [`../docs/software-factory-plan.html`](../docs/software-factory-plan.html).

## Status

| Phase | Built | Not yet |
|---|---|---|
| 0 · Setup | Factory-as-code tree, pydantic schemas and `factory validate`; sandbox image + egress proxy ([`sandbox/`](sandbox/README.md), selftest 13/13); graphify on the host; pilot app repo | Jira project, Anthropic key, Firecrawl key (need accounts) |
| 1 · Spine | Blueprint engine (enforced, resumable, pausable); tracker interface with a local stand-in and a Jira Cloud adapter; harness interface (fake, Agent SDK, Claude Code headless); run recording; usage telemetry and the $15/$30 budget guard; PM + TPM clarify loop with sealed predictions; spec and `/approve`; trust-gated plan approval (L0–L2) | Real model calls (off by design until approved); live Jira |
| 2 · Build & verify | Per-ticket git worktree + Docker sandbox; Dev edits from the agent-ready index and patterns (path-checked, sensitive paths gated); verify = the repo's suites + Playwright + Perf vs main (+10% limit) + QA per criterion + Security review; rework with failing evidence only (≤3), then a draft PR + escalation; the Lead's report (Markdown + JSON from the run store); PR via gh; ticket comment with the link + 3-line summary; review changes loop back | Real Dev reasoning (scripted demo edits until real calls are approved); parallel verifiers (sequential for now, 16 GB) |
| 3 · Improvement loop | 8 scorers (`scorers/*.yaml`: code checks + a Haiku judge, thresholds, backfill, own cost); metrics from the run store; Lead retro → lessons (pending → live → retired) served top-k into PM and Lead; learned clarification C0–C2 with hard triggers, step-downs and pins; 14-day monitor (reverts, linked bugs); improver PRs against this repo | A real Haiku judge and Opus improver (scripted until real calls are approved); the benchmark gate (Phase 4) |
| 4 · Benchmarks & inference | Cases from merged tickets (pinned before the merge, accepted tests as the oracle); isolated replays of implement (the real loop, in the sandbox) and of clarify, spec, plan and review; variants and Default Model Selection suites per stage; cost vs quality scatter; promotion through a PR; the benchmark gate on improver PRs; `claude -p` harness checked against a stub | Real quality numbers (the scripted model is tier-blind, so runs measure cost only and promotion refuses them); more cases (one merged ticket so far) |
| 5 · Access & console | Local console (FastAPI + React, 127.0.0.1 only): the line (live blueprint), Runs (thread, agents, artifacts, steering), Dashboard, Scorers, Benchmarks, read-only Definition; factory MCP server (`../.mcp.json`); steering notes injected at the next agent turn; pause/resume; handoff to your own Claude Code session and back; one runner (tick lease) that wakes on new work; PR-ready notifications | Saying it live from a Claude Code session (tested through the MCP client, not a live session); Jira start-by-key goes through Jira assignment |
| 6 · Demo readiness | An isolated demo instance (`FACTORY_INSTANCE`: own state, tracker, runs and worktrees; a bare copy of the pilot as origin; PRs in a file-backed local host; `factory demo init/seed/merge/rehearse`); seeded history (3 merged changes released through the canary, a blocked, a rejected, a mission awaiting approval, a charter fix); the golden ticket "Export a project's tasks as CSV" with a built-in sealed catch (verified against pilot main); 2 clean timed rehearsals (3–4.5 min) plus a clean recorded run; the fallback video; the demo script ([demo/SCRIPT.md](demo/SCRIPT.md)) | Jira (the demo uses the local tracker); real model calls (scripted demo code); a live mission run to the end (its children have no scripted code) |
| 7 · Red team | Staging replica (Docker, internal network, no internet); rules of engagement in `security/scope.yaml`; recon, exploit and triage agents; access control proven by declarative proofs (attack + a control on the same build, enforced by the probe guard; one finding per route, write-only flaws included); re-verify on a fresh target and an unplanted control; `redteam verify` with three outcomes (reproduced, blocked, inconclusive); auto-filed bugs (Critical) with a notification; `redteam verify` for fixes and regressions; metrics ([security/](security/README.md)) | semgrep, trivy, gitleaks, nuclei, ZAP in the toolbox; console view of findings |
| 8 · Verification & policy | Sealed acceptance scenarios: QA writes them from the approved spec at the top of implement, before the Dev's first call; stored in `runs/<ticket>/sealed/` with a sha256 manifest; re-hashed at verify (fail closed; the seal is then set aside so a resumed ticket is sealed afresh) together with the run command snapshotted at seal time, staged into the repo's sealed dir (git-excluded), run beside the visible suites, removed; the Dev learns only which criterion failed, never the scenario or its output, and may not edit `.factory/` or the sealed dir; a new spec is sealed again; first-try sealed pass rate in metrics. Hooks: commands in `factory.yaml` (factory level and `repos.<name>.hooks`) on transitions and on agent edits; a blocking failure keeps the ticket where it is with the pending move (no re-run of the agent) until `/tpm-note`, `factory hooks retry` or the console clears it; every run recorded; moves into global states never blocked. Shipped hooks: `no-secrets` (edits), `migration-needs-tpm-note` (into verify) | Sealed scenarios written by a real QA model (scripted for the demo ticket); trust levels using the sealed pass rate; hooks on runner commands (agents have no shell today) |
| 9 · Missions & charters | Missions: an oversized ticket goes clarify → `mission-plan` (Lead: child tickets with dependencies, ordered milestones; the graph is checked in code) → `/approve-mission` (QA seals each milestone's scenarios) → `mission`: children are filed lazily as their dependencies land, run the normal line with no questions and pre-approved spec/plan (a person still merges each PR), and a milestone closes, in order, only when its sealed scenarios (and every earlier milestone's) pass on a fresh checkout of main; re-checked when main moves. Charters (`charters/*.yaml`): objectives measured in code (Sentry query, a command on main, a factory metric) on a heartbeat inside the runner's tick; the manager (no tools, no worktree) only files tickets, deduplicated by evidence and capped, owner as creator, plan gate at L0; pauses after 3 rejections in a row or an over-budget beat; wiki + progress under `runs/charters/<name>/`; Dashboard → Charters | The live pilot mission (needs a person to merge three PRs in turn); a real Sentry project (a local stand-in table for now; the API adapter is tested against a mock); the shipped `sentry-clean` charter is disabled |
| 10 · Past the merge | Release lane: merged → `deploy` (main at the merge, built and started on staging: Docker on 127.0.0.1, read-only, no capabilities; or a local process) → `canary` (the repo profile's journeys, n times; 5xx share vs the error budget and p95) → `released` (stable; the previous release is stopped) or rolled back (staging stays on stable). A rollback raises an alert (Sentry stand-in), opens an incident and files a hot-fix with the failing requests as curl lines and the server's log tail; the hot-fix asks nothing, its spec and plan are pre-approved, its budget is smaller, a person still merges it, and its release resolves the incident (MTTR) and gets a Lead postmortem. Outcome metrics: autonomy ratio, code shelf life, MTTR, time to mitigate, signal-to-release, spend by stage/model/agent (Dashboard → Outcomes). `factory release exercise --plant bad-summary` drills it live on the pilot | A real staging host (local Docker stands in); Sentry alerts from production; metrics feeding the benchmark gate |
| 11 · Everyday operations | Recipes (`automations/`, all disabled by default): dependency-bump, lint-autofix and docs-sync (agent) change recipes, secret-scan and api-contract-drift checks. A change recipe dry-runs on main and files a chore only when something changes; the chore lane asks nothing, is pre-approved, has its own budget, makes the change with the recipe's commands in the sandbox and keeps the PR review; a check files a ticket on failure; a recipe whose PRs are closed 3 times in a row retires. Commentable artifacts: spec, plan, report and postmortem are versioned; typed line comments (question/change/blocker) reach the owning agent at its next turn and a change/blocker revises a waiting spec or plan (console Artifacts tab, `factory comment`, MCP). CI-native: `factory exec STATION --ticket KEY` runs one station headless; `/factory fix this` in a PR thread (not `@factory`, a real GitHub org) sends the comment through implement → verify and pushes to the same PR with a reply | The Actions template needs the state DB hand-off (not built); comments don't train the Verbosity/Human Feedback scorers yet |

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
uv run factory score FACT-1               # the 8 scorers on one run (--backfill re-scores every run)
uv run factory metrics                    # cost per merged PR, revert rate, cycle times, scorer pass rates
uv run factory improve --dry-run          # what the improver would change, from failing scores
uv run factory bench case FACT-2          # a merged ticket becomes a benchmark case
uv run factory bench run implement-models # replay; writes the cost vs quality scatter
uv run factory console --run              # http://127.0.0.1:8787/ (landing) and /console/; this process is the runner
uv run factory start --title "Export tasks as CSV" --reporter alice
uv run factory steer FACT-4 "Keep the columns in list order"
uv run factory handoff FACT-4             # then: factory resume FACT-4 --handoff
uv run factory redteam run --plant idor-tasks   # a red-team exercise on an isolated staging replica
uv run factory mission FACT-12            # a mission's milestones and children
uv run factory sentry add "ZeroDivisionError" --culprit calc.div   # raise an issue in the local Sentry stand-in
uv run factory charter                    # charters: objectives met, heartbeats, tickets filed
uv run factory recipe run dependency-bump  # a chore now (dry run on main; files a chore if the lock changes)
uv run factory comment FACT-4 plan 1 "Split the tests out" --line 3   # reaches the Lead at its next turn
uv run factory exec verify --ticket FACT-4  # one station, headless (CI-native mode)
uv run factory release exercise --plant bad-summary   # a canary drill on Docker staging (rolls back)
uv run factory release                    # releases (canary results) and incidents (MTTR)
uv run factory design add FACT-1 mock.png # put a design picture on a ticket (used when design.images is on)
uv run factory flag list                  # feature flags and how far each is rolled out; `flag resume` after a fix
uv run factory hooks                      # declared hooks, recent runs, tickets a hook is holding
uv run factory hooks note FACT-4 "Migrate first; no backfill; drop the column to roll back"   # TPM note + retry
uv run pytest                             # 240 tests
```

`factory pause | resume [KEY] | stop`, `factory hold STATE... [--release]` (stop the line at a state, for step-by-step demos), `factory trust show | set USER L0|L1|L2`,
`factory lessons list | approve ID | retire ID`, `factory retro KEY`,
`factory clarify-level [CREATOR REPO TYPE C0|C1|C2] [--unpin]`.

## Layout

| Path | What it is |
|---|---|
| `factory.yaml` | the factory: tracker, harness, models and prices, budgets, paths, repos, trust and clarification settings |
| `stages/blueprint.yaml` | the declared state graph; the orchestrator rejects anything not declared here |
| `agents/*.yaml` | one file per role: model tier, stages, output schema, skills, registry tools, prompt |
| `tools/*.yaml` | the tool registry; agents get tools on demand, never every schema |
| `skills/*/SKILL.md` | skills injected into a role's prompt (brevity, lessons, tdd, self-review) |
| `scorers/*.yaml` | the 8 online evals: kind (code / hybrid), threshold, owner agent, the file a fix usually lands in, the judge's rubric |
| `benchmarks/` | cases, variants and suites ([README](benchmarks/README.md)) |
| `automations/ runners/` | declared for Phase 11 |
| `sandbox/` | per-ticket Docker sandbox and egress allowlist proxy |
| `src/swfactory/` | the engine: `config`, `db`, `orchestrator` (Phase 1 handlers), `build` (Phase 2 handlers), `workspace`, `runner`, `verify`, `report`, `githost`, `profile`, `brevity`, `trust`, `schemas`, `scoring`, `metrics`, `lessons`, `clarify`, `alerts`, `integrations`, `improver`, `bench`, `benchviz`, `tracker/`, `harness/`, `cli` |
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
- **Errors wait, then ask.** A step that fails is tried again at once, then after 1, 5 and 30 minutes. After five
  failures in a row the ticket is held with the reason shown, until Retry on its page or `factory resume KEY`. No
  network or no working key never holds a ticket: it is tried every five minutes.
- **A person is told once.** When a ticket stops at a gate (answers, spec, plan, mission) or needs help, an alert goes
  to macOS and, if it is set up under Settings > Integrations, to Slack with a link to the ticket. A gate the ticket
  passes on its own is silent. Sending happens off the line (`alerts.py`): a failure is an `alert_failed` event, no more.
- **Hidden tests are proven first.** QA sends a setup check with its sealed scenarios. It must pass on the code as it
  is today; if it doesn't, QA gets the output and one more try, and the Dev is never judged by a test that can't run.
- **The change, beside its checks.** A ticket's Changes tab shows every file the branch changed next to the acceptance
  criteria, the check results and the security notes.
- **Is a repo ready?** `factory ready [REPO]`, or the project's page, reads the default branch (it runs nothing there)
  and lists what is missing, why it matters and how to fix it. A repo with no profile gets a starting one to edit.
- **It knows who calls whom.** The runner reads each repo's default branch when it moves (git objects only, nothing in
  the repo runs) and keeps a map: routes, calls, owner, purpose. The TPM and the Lead get the part near the ticket, the
  Lead with the repo's file list. See [the system map](#the-system-map-decisions-and-the-check-for-known-callers).
- **Nothing is cut in silence.** A file the Dev sees only part of is named in `partial_files`, and writing it whole is
  refused until it has been shown in full. Security reads a long diff in parts.
- **Real model calls are opt-in.** `harness.default: fake` runs a scripted model priced at real rates. The Gemini
  harness (`gemini`: each Claude tier mapped to a Gemini model under `harness.gemini`, key in Keychain
  `factory/gemini`), the Agent SDK and `claude -p` refuse to run until `harness.allow_real_calls: true`. Full setup:
  [`../docs/SETUP.md`](../docs/SETUP.md).
- **Going live on Jira.** Set `tracker.kind: jira`, fill `tracker.jira.site` and `email`, and store the bot's token:
  `security add-generic-password -s factory/jira -a <bot email> -w`.
- **Or on GitHub Issues.** Settings → Integrations → GitHub Issues maps each repo to a prefix (`PAY=acme/payments-api`
  makes issue #12 the ticket PAY-12). Someone with write access adds the label `factory` and the issue becomes a
  ticket; only its author and people with write access are heard. **On a public repo the factory's questions, spec and
  cost comments are public.** Details: [`../docs/SETUP.md`](../docs/SETUP.md#github-issues).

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

## A pull request that waits, and what a plan will cost

While a PR waits, every poll asks git (in memory, in the host's own clone) whether main still merges cleanly
(`catchup.py`, `catch_up:` in `factory.yaml`). On a conflict, main is merged into the ticket's worktree and the Dev gets
the conflicted files whole; if main only changed the same files, the ticket is verified again without the Dev. Either way
the change is judged against the main that was merged, and lands on the same PR as a merge commit. A file with conflict
markers left in it is never committed. A person is asked when a file was deleted on one side, when someone else pushed to
the branch, or after `max_updates`. An approved PR is touched only when it conflicts.

Every plan carries a forecast (`forecast.py`): cost range, hours to a PR and how many needed rework, from at least three
finished tickets in the same project and repo, plus facts worth a look (schema, sensitive files, files with a history of
rework). Scripted-model tickets never mix with real ones. `factory metrics` shows how often the real cost landed inside
the range.

## Feature flags

A repo opts in from its profile (`flags.py`):

```yaml
flags:
  file: app/flags.json         # {"new-export": {"default": false}}
  env: APP_FEATURE_FLAGS       # the app reads {"new-export": 10} from it: on for 10% of users; missing means off
```

A plan that touches the schema or sensitive files must then name a flag, or a person approves it without one. Verify
checks that the flag is declared, off and used by the change, runs the repo's suites with it off, and the hidden
acceptance tests and E2E with it on. The canary judges the release with the flag off. Then the flag goes up in
`release.flag_steps`, each step sending the profile's `release.traffic` under the same error budget. A breach switches
the flag off, keeps the release and files a hot-fix; `factory flag resume <repo> <name>` starts again. After
`flag_cleanup_days` fully on, a ticket asks for the flag to be removed. A step only judges what `release.traffic`
sends, so add the new feature to it. This works on staging releases; the factory does not deploy to production.

## Design input

**Pictures on tickets** (`design.images`, off by default; `design.py`). Images linked in the text, Jira attachments, Figma
frame links and files added with `factory design add FACT-1 mock.png` go to the PM and the Dev with their call. They are
fetched over https from `design.hosts` only, redirects included, with no token attached; size and type are checked from
the bytes. One that can't be used is named to the PM with the reason. A Figma token (read-only) goes in Keychain service
`factory/figma`, account `api-key`. The Agent SDK and Gemini harnesses send pictures; `claude -p` can't and tells the
agent so. Tested against mocks only: no real Figma, Jira or model call with pictures has been made yet.

**The page check** (the repo profile's `visual:`). When a change touches the UI, verify opens these pages in the sandbox
on main and on the branch:

```yaml
visual:
  start: npm --prefix web run build && npm --prefix web run preview -- --port {port}
  pages: [/, /login]
```

A new serious or critical accessibility problem (axe-core) or a page that no longer opens goes back to the Dev. Problems
main already has don't block. Pages that look different are shown before and after on the Changes tab; a person judges
them. Pages are opened signed out, so what sits behind a login is not covered.

## Phase 3 in one paragraph

When a PR opens, and again at merge, every scorer grades the run. The run is first condensed from the run store
(`runs.nosync/<ticket>/condensed.json`, a fraction of the raw transcripts); code checks give a score and evidence
(undeclared transitions, question length and leading wording, duplicated tests, unplanned files, criteria without
passing evidence, corrected assumptions), and hybrid scorers add the `scorer` agent's judgement: the lower score
wins, so a judge can't excuse a broken rule. Scores, evidence and the judge's own cost land in `scores`; the
judge's spend never counts against the ticket. At merge the Lead's retro writes lessons as `pending` (answers the
creator gave, recurring review points, checks that failed); a lesson goes live after helping 2 tickets or
`factory lessons approve`, is retired after 5 unhelpful servings, and the top-k (≤1k tokens) reach the PM and Lead
on the next ticket. Clarification is learned per creator × repo × work type: C0 asks, C1 asks only low-confidence
blockers, C2 skips the question round through the declared `clarify → spec` transition with cited assumptions.
Sensitive paths, new modules or work types and low-confidence points bring questions back; a corrected
assumption, traced review rework, a revert, a falling hit rate or a 60-day gap steps the level down. Merged tickets
are watched for 14 days: a revert demotes trust and clarification and feeds the retro. `factory improve` groups
failing scores by scorer and has the `improver` agent edit only the definition (agents, skills, stages, tools,
scorers, `factory.yaml`); the branch must pass `factory validate` before the PR opens with the evidence. A person
merges it.

## Phase 5 in one paragraph

One process ticks the line: `factory run`, or `factory console --run`. A lease in the state DB stops a second
runner from running an agent twice. The CLI, the MCP server and the console never tick. They write to the tracker
and the state DB and set a `wake` flag, so the runner moves new work within a second; `--step-delay` paces moves
for a stage demo. The MCP server (`factory mcp`, registered for this repo in `../.mcp.json`) has `start_ticket`,
`status`, `steer`, `pause`, `resume`, `report`, `answer`, `metrics` and `run_benchmark`. A steering note is stored,
handed to the ticket's next agent as `operator_notes` and marked read; it never reaches the tracker. `factory
handoff` parks a ticket in the global `handed-off` state with `.factory-handoff/HANDOFF.md` in its worktree (excluded
from every commit). `factory resume --handoff` sends the person's changes to verify and their notes to the next
agent. The console binds to 127.0.0.1, refuses writes without `X-Factory: 1` from its own origin, and serves files
only from runs/ and the definition. The overview (`/`) and the console (`/console/`) are one app, built from
`console-web/` into `src/swfactory/console/static`, so running it needs no Node.

## Why `.nosync`

The state databases (`.factory-state.nosync/`) and `runs.nosync/` keep the `.nosync` suffix from when this repo
lived in iCloud-synced `~/Documents` (iCloud skips such folders). The repo now lives in `~/code`.

## The system map, decisions and the check for known callers

Code: [`packages/knowledge`](../packages/knowledge), which also works without the factory; `knowledge_part.py` loads it and `knowledge_line.py` asks it. Setup: [`../docs/SETUP.md`](../docs/SETUP.md#the-system-map-and-decisions).

**The map** (`system_map:` in `factory.yaml`, on by default; `factory map`, or the System page). Every fact says
`detected` or `declared` and at which commit. It reads FastAPI, Flask and Express routes, OpenAPI files, calls made with
fetch, axios, httpx, requests and small wrappers around them, package manifests and CODEOWNERS. A repo corrects it with
`.factory/system.yaml`. What it cannot read (another framework or language, an address built at run time) is listed
under "not known", so "no callers" is never more than "no known callers".

**Decisions** (`factory decision`, or the System page). Anyone may propose one; a project manager or an admin makes it
active. A temporary one has a goal and a review date or condition. A plan whose files touch an active temporary decision
always waits for a person, whatever the trust level or lane, with the question spelled out: the code does this today,
the goal is that, continue or refactor? The files are matched in code; the Lead's answer is shown as its advice.

**Known callers** (a check during verify). A route that is gone, asks for more or answers with less goes back to the Dev
when a known call reaches it. To break one on purpose the plan lists it in `breaks`, and a person approves it knowing
who calls it. If a calling repo's profile has a `contract` command, it runs against this repo as it was and as the
ticket leaves it: only "passed before, fails now" counts.

**One project at a time.** A repo can be in several projects. A caller, dependency or decision from outside the
ticket's project is never named; a break that reaches one says "a caller outside this project" and waits for a person.

**For other tools.** `factory knowledge-mcp --project P` serves the map, the decisions and the documents of one project
over MCP, with no tracker, blueprint or tickets. It searches that project's documents and the shared ones, never another project's.

## Input guardrails and the knowledge base

**Guardrails** (`guardrails:` in `factory.yaml`, on by default). Every agent call passes through one mask in
`run_agent`, so the ticket, creator replies, steering notes and retrieved passages reach a model with personal data
replaced by stable placeholders (`[EMAIL_1]`, `[PHONE_2]`). Covers email, phone, SSN, card numbers (Luhn-checked), IBAN,
IP, date of birth, credentials in URLs, passwords and tokens, and (best effort, cue-based) names and street addresses.
Code-carrying inputs (`files`, `diff`, ...) are skipped so edits still anchor. Only counts are logged (`pii_masked`
event), never values. Preview with `factory guard "text"` or the Knowledge page. **Pictures are the exception:** nothing masks
them, so they reach a model only when `design.images` is switched on (see Design input).

**Knowledge base** (`rag:`). Documents belong to a project. The PM, TPM and Lead get the passages closest to a ticket
from **its own project's** documents, as a `knowledge` input; no other project's agents, people or searches reach them.
When a repo is in several projects, the ticket's project decides.

- **Adding.** Upload `.md .txt .rst .csv .json .yaml .html .docx` (`.pdf` with `pypdf` installed) on the console's
  Knowledge page or with `factory kb add FILE... --project ID` (the project can be left out when there is only one).
  Pipeline: extract, mask, chunk (heading-aware, 1200 chars, 150 overlap), embed, store in the state SQLite DB.
- **Who.** Everyone in a project can list and search its documents, and its managers add and remove them. Only an admin
  can **share** a document with every project, or say whose an **unassigned** one is. An unassigned document (from
  before projects when there were several, or left by a deleted project) is served to nobody until then.
- **Commands.** `factory kb list|search|rm|assign|reindex|space|sync`. A search always names one project: there is no
  way to search all of them.
- **By word or by meaning.** The default `hash` embedder is local and deterministic (no network, no spend) but matches
  words, not meaning. For meaning, stop the console and the runner (they read `factory.yaml` only when they
  start), run `uv sync --extra semantic`, set `rag.embedder: fastembed`, run `factory kb reindex` and start them again.
  That downloads a 64 MB model once; indexing and searching then run on this computer, for free,
  and a search never goes to the network. After a change of embedder a document is left out of the search until it is
  re-embedded, and one old document no longer switches off the search for the rest.
- **How good it is.** On ten questions worded differently from the passage that answers them (eight short documents),
  `hash` put the right one first once and showed none of the ten; `fastembed` put it first nine times and showed all
  ten. It is less good at saying nothing: four of ten questions about something else still got a passage. The scores of
  right and wrong passages overlap, so each embedder has its own lowest score (0.12 and 0.56), chosen on that same small
  set; `rag.min_score` overrides it. The model reads English.
- **Confluence.** A project can have a Confluence Cloud space, read on an interval into its documents (`confluence.py`,
  setup in [`docs/SETUP.md`](../docs/SETUP.md#confluence)). Read only, and tested against a stand-in site, not yet a
  live one.

Search is brute-force cosine, fine to tens of thousands of passages.
