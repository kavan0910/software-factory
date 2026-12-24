# Setting up the Software Factory on a new machine

This guide takes a fresh machine to a working factory: tickets in, agents at work in Docker sandboxes, pull requests out. It also covers running it day to day, turning on the optional lanes, and moving an existing factory from one machine to another.

All commands run from the `factory/` folder of this repo unless a step says otherwise.

---

## 1. What you are setting up

```
 your machine
 ├─ factory runner (Python)      the orchestrator: ticks the blueprint, calls agents, owns every credential
 │   ├─ state DB (SQLite)        tickets, runs, scores, lessons, trust, releases (.factory-state.nosync/)
 │   ├─ runs/                    every agent call: input, prompt, transcript, output, usage (runs.nosync/)
 │   └─ the app                  http://127.0.0.1:8787/ (landing page) and /console/ (Runs, Blueprint, Dashboard, …)
 ├─ Docker
 │   ├─ factory-sbx-<ticket>     one sandbox per ticket: the worktree mounted in, no credentials
 │   ├─ factory-egress-proxy     the only way out of a sandbox, allowlisted hosts only
 │   └─ staging / red team       release canaries and red-team targets, on internal networks
 └─ outside
     ├─ model API                Gemini or Anthropic (the key never enters a container)
     ├─ GitHub (gh)              branches and PRs on the target repo
     └─ tracker                  the local stand-in, Jira Cloud or GitHub Issues
```

Agents never talk to GitHub, Jira or the network directly. They return typed JSON, the orchestrator applies it, and every command they need runs inside the ticket's sandbox.

---

## 2. Requirements

| | Minimum | Notes |
|---|---|---|
| OS | macOS 14+ (Apple silicon or Intel) | Linux works too; see [Linux notes](#linux-notes). Windows: use WSL2 and follow the Linux notes. |
| Memory | 16 GB | `concurrency: 1` (the default) advances one ticket at a time. 32 GB lets you set 2; perf checks still run one at a time. |
| Disk | 20 GB free | The sandbox image is about 3 GB; each ticket's worktree and dependencies add a few hundred MB. |
| Network | Outbound HTTPS | Model API, GitHub, PyPI, npm. |

### Tools

| Tool | Why | macOS install |
|---|---|---|
| Docker (OrbStack or Docker Desktop) | sandboxes, staging, red team | `brew install --cask orbstack` (lighter on 16 GB) |
| uv + Python 3.12 | the factory itself | `brew install uv` then `uv python install 3.12` |
| git 2.40+ | worktrees | `brew install git` |
| gh | branches, PRs, CI status | `brew install gh` |
| Node 22 + npm | only to rebuild the console UI or run the pilot locally | `brew install node@22` |
| graphify (optional) | code graph for the TPM and Lead | `uv tool install graphifyy && graphify install` |

Check them:

```bash
docker info >/dev/null && echo docker ok
uv --version && git --version && gh --version
```

---

## 3. Get the code and install

```bash
mkdir -p ~/code && cd ~/code
gh auth login                                   # pick GitHub.com, HTTPS, and let gh be your git credential helper
gh auth refresh -s repo,workflow                # the factory pushes branches and reads CI status
gh repo clone kavan0910/software-factory
cd software-factory/factory
uv sync                                         # creates .venv with Python 3.12 and every dependency
uv run factory validate                         # -> factory validate: OK (26 states, 49 transitions, ...)
uv run pytest -q                                # optional: the whole suite, about 90 s
```

> Keep the repo **outside** iCloud Drive, Dropbox or OneDrive folders. Sync tools corrupt live SQLite files and hide virtualenv files. If it has to live in a synced folder, the state folders already end in `.nosync` (iCloud skips those).

---

## 4. Build the sandbox

Every command an agent runs happens inside a per-ticket container that can reach only the hosts in `sandbox/proxy/allowlist.txt`.

```bash
cd sandbox
python3 sandbox.py build        # factory-sandbox:0.1.0 and factory-egress-proxy:0.1.0 (first build: 5-10 min)
python3 sandbox.py up           # the two networks + the egress proxy
python3 sandbox.py selftest     # expect 13/13: no credentials inside, allowlisted egress only, timeouts kill
cd ..
```

If your agents need another host (a private package index, say), add it to `sandbox/proxy/allowlist.txt` and run `python3 sandbox/sandbox.py reload`. Details: [`factory/sandbox/README.md`](../factory/sandbox/README.md).

---

## 5. Pick the repo the factory works on

The factory works on the repos listed under `repos:` in `factory.yaml`. Out of the box that is the pilot app, `kavan0910/pilot-tasktracker` (private: you need access, or use your own repo).

### Using the pilot

```bash
gh repo clone kavan0910/pilot-tasktracker ~/code/pilot-tasktracker   # only needed to look at it or run it yourself
```

Nothing else is needed: the factory clones it into its own work folder.

### Using your own repo

1. **Add a repo profile** at `.factory/profile.yaml` in that repo. It tells the factory how to install, lint, test, run E2E and perf, which paths are sensitive, where sealed scenarios go, and how a release runs. Start from the pilot's profile (`pilot-tasktracker/.factory/profile.yaml`) and change the commands. The sections that matter most:

   ```yaml
   name: my-service
   commands:
     install: { backend: uv sync --directory backend }
     lint: uv run --directory backend ruff check .
     test: { backend: uv run --directory backend pytest }
     e2e: npm --prefix e2e test            # optional
     perf: perf/run.sh                     # optional; compared branch vs main
   sensitive_paths:                        # edits here need a flagged plan and a person's approval
     - backend/app/auth/**
     - backend/app/models.py
   sealed:                                 # where QA's hidden acceptance scenarios are staged at verify
     dir: backend/tests/sealed
     command: uv run --directory backend pytest -q tests/sealed/{name}
   ```

   The commands run **inside the sandbox**, so they may only use what the image has (Python 3.12 + uv, Node 22 + npm, Playwright with Chromium, Locust, lhci, git, ripgrep, jq).

2. **Index it for agents** (recommended). Copy the skill and run it once from a Claude Code session in that repo:

   ```bash
   cp -R ~/code/software-factory/skills/agent-ready ~/.claude/skills/
   # then, in Claude Code inside the repo:  /agent-ready
   ```

   That writes `.factory/index/` (topics, symbols, `patterns.toon`). Commit it: the Dev reads it before any file.

3. **Point the factory at it** in `factory.yaml`:

   ```yaml
   repos:
     my-service:
       url: https://github.com/you/my-service
       profile: .factory/profile.yaml
       default_branch: main
       approvers: [bob]          # optional: besides a ticket's creator, who may /approve, /approve-plan, /approve-mission
   ```

   Optional, when other repos call this one or it calls them: see [the system map and decisions](#the-system-map-and-decisions).

   Two rules to know about the profile:
   - The factory reads it **from the commit the ticket's branch started from**, never from the ticket's worktree, and keeps that copy for the life of the ticket. A ticket that edits the profile changes nothing until a person merges it.
   - `.github/**` is always treated as sensitive, whatever the profile says: CI definitions run with the repo's secrets as soon as a branch is pushed, so they need a flagged plan and a person's approval.

4. Run `uv run factory validate` again.

---

## 6. Credentials

Keys live in the OS keychain, read only by the factory process on the host. They are never written to disk in the repo and never enter a container.

| What | Keychain service / account | When you need it |
|---|---|---|
| **Gemini** API key | `factory/gemini` / `api-key` | harness `gemini` |
| **Anthropic** API key | `factory/anthropic` / `api-key` | harness `sdk` |
| Jira bot API token | `factory/jira` / *bot email* | tracker `jira` |
| GitHub Issues token | `factory/github-issues` / `token` | optional, tracker `github`; without it the `gh` sign-in is used |
| Sentry token | `factory/sentry` / *org slug* | sentry `api` |
| Confluence API token | `factory/confluence` / *account email* | optional: a project's Confluence space (saved from the console) |
| Slack webhook URL | `factory/slack` / `token` (saved from the console) | alerts in Slack |
| Firecrawl key | `factory/firecrawl` / `api-key` | optional |
| GitHub | `gh auth login` (step 3) | always, for real PRs |

Store a key without it landing in your shell history (macOS prompts for the value):

```bash
security add-generic-password -s factory/gemini -a api-key -w
security add-generic-password -s factory/anthropic -a api-key -w
```

Check it is readable by the factory:

```bash
uv run python -c "import keyring; print(bool(keyring.get_password('factory/gemini', 'api-key')))"
```

**Set a spend limit at the provider** (Google AI Studio or the Anthropic Console) before turning on real calls. The factory's own guards are per ticket (below); the provider limit is the backstop.

---

## 7. Choose how agents think (the harness)

In `factory.yaml`:

```yaml
harness:
  default: fake            # fake | gemini | sdk | claude-cli
  allow_real_calls: false  # real harnesses refuse to run while this is false
```

| Harness | What it is | Needs |
|---|---|---|
| `fake` | Scripted outputs from `fixtures/fake/`, priced at real rates. No spend, deterministic, only knows the demo tickets. | nothing |
| `gemini` | Google Gemini over REST. Each Claude tier maps to a Gemini model under `harness.gemini` (opus → `gemini-3.1-pro-preview`, sonnet → `gemini-3.8-flash`, haiku → `gemini-3.1-flash-lite`). | `factory/gemini` key |
| `sdk` | Claude Agent SDK. | The `factory/anthropic` key (`uv sync` installs the SDK) |
| `claude-cli` | Claude Code headless (`claude -p`) on your own Claude login. | Claude Code installed and logged in |

To go live:

```yaml
harness:
  default: gemini
  allow_real_calls: true
  max_output_tokens: 32768           # per Gemini call, so one reply can't blow a budget
  max_call_usd: 2                    # per Claude call (Agent SDK and claude -p)
budget_usd: { soft: 15, hard: 30, daily: 100 }
# soft/hard: per ticket (a warning, then that ticket stops as over-budget).
# daily: every agent call in a rolling 24 hours, including the scorer, improver, benchmark and charter calls that no
# ticket pays for. At the cap the whole line pauses (event `daily_budget_paused`): raise it with
# `factory budget --daily N`, then `factory resume`. `factory budget KEY --add N` raises one over-budget ticket.
```

For a first run, lower the daily cap (for example `{ soft: 15, hard: 30, daily: 10 }`; `soft` and `hard` must match the blueprint's `policies.budget_usd`, or `factory validate` rejects them). One small ticket on Gemini cost about $1.50 in a test run.

Model tiers per agent are in `agents/*.yaml` (`model: opus | sonnet | haiku`); prices per tier are under `models:` (Claude) and `harness.gemini` (Gemini). Benchmarks (`factory bench`) are how you change them with evidence.

---

## 8. First run

### Option A: try it safely in a demo instance (recommended first)

A demo instance has its own state, tracker and worktrees, uses a bare local copy of the repo as its origin, and keeps PRs in a local file. Nothing reaches GitHub. Everything else is real: the sandbox, the repo's suites, E2E, perf, sealed scenarios and the release canary.

```bash
export FACTORY_INSTANCE=$PWD/.factory-demo-1.nosync
uv run factory demo init                       # bare copy of the pilot + overlay.yaml
uv run factory console --run --port 8788       # the console + runner for this instance
```

To run real models only inside the instance, add to `.factory-demo-1.nosync/overlay.yaml`:

```yaml
harness: { default: gemini, allow_real_calls: true }
budget_usd: { soft: 15, hard: 30, daily: 10 }
```

In a second terminal (same `FACTORY_INSTANCE`):

```bash
uv run factory start --title "Export a project's tasks as CSV" --reporter alice
uv run factory tracker show FACT-1                               # the questions, as the creator sees them
uv run factory tracker comment FACT-1 --author alice "1. ... 2. ..."
uv run factory tracker comment FACT-1 --author alice "/approve"        # the spec
uv run factory tracker comment FACT-1 --author alice "/approve-plan"   # the plan
uv run factory demo merge FACT-1                                 # you, the reviewer, merge the local PR
```

Watch it move on http://127.0.0.1:8788/console/ (the landing page is at http://127.0.0.1:8788/). `factory demo seed` fills the dashboards with ten days of history (on the fake model), and `factory demo rehearse --runs 2` runs the golden ticket twice end to end, timed. Unset `FACTORY_INSTANCE` to go back to the real line.

### Option B: the real line

```bash
unset FACTORY_INSTANCE
uv run factory console --run          # http://127.0.0.1:8787/ and /console/; this process is also the runner
uv run factory start --title "Filter tasks by status" --reporter alice
```

The line then waits on people at exactly these points:

| Gate | Who | How |
|---|---|---|
| Questions | the ticket's creator | reply with numbered answers |
| Spec | the creator or a listed approver | `/approve`, or reply with changes |
| Plan | the creator or a listed approver (until trusted) | `/approve-plan`, or reply with changes |
| Mission | the creator or a listed approver | `/approve-mission` for a split oversized ticket; refused if any milestone has no sealed check |

An approval from anyone else is not applied: the factory records `approval_refused` and replies once on the ticket. Listed approvers are `repos.<name>.approvers` in `factory.yaml`.
| PR | a reviewer | review and merge on GitHub; the factory never merges |

Only one runner may tick a state DB at a time (a lease enforces it). The CLI, MCP and console never tick: they write and wake the runner.

---

## 9. Everyday use

```bash
uv run factory status FACT-4                 # transitions, every agent run with cost, sealed predictions
uv run factory steer FACT-4 "Keep the columns in list order"   # read by the ticket's next agent
uv run factory pause FACT-4 | resume FACT-4 | stop
uv run factory hold implement                # stop the whole line before implement (release: --release)
uv run factory handoff FACT-4                # take over in your own Claude Code session in its worktree
uv run factory resume FACT-4 --handoff       # hand it back: your changes go to verify
uv run factory comment FACT-4 plan 1 "Split the tests out" --line 3   # a typed comment on an artifact
uv run factory metrics                       # cost per merged PR, revert rate, cycle times, outcomes
uv run factory score FACT-4                  # the 8 scorers on one run
uv run factory improve --dry-run             # what the improver would change (agents, skills, stages, tools, factory.yaml `models:`; never scorers); it needs 3 failing runs, and its PR opens only after the benchmark gate (a draft unless the gate passed)
uv run factory trust show | set alice L1     # plan approval levels per user x repo
uv run factory resume FACT-4 --here          # an escalated ticket: back to plan/implement/verify, fresh rework loops
uv run factory budget                        # spend in the last 24 h against the daily cap
uv run factory budget FACT-4 --add 10        # raise one ticket's hard budget, then `factory resume FACT-4`
uv run factory budget --daily 200            # raise the daily cap now (no restart)
uv run factory lessons approve 12            # a factory-wide lesson: live, and served to every creator's tickets
uv run factory runs prune                    # what retention would remove (add --apply to delete)
uv run factory kb add glossary.md --project payments   # a document for that project's agents
uv run factory kb search "refund window" --project payments   # what they would be given
uv run factory backup --keep 14              # copy the state, knowledge and tracker databases (safe while running)
```

Lessons the Lead writes that apply factory-wide reach other people's tickets only after `factory lessons approve`; until then they serve only the creator whose ticket produced them.

Run records are written with known credential shapes masked (`[redacted]`). `factory runs prune` removes agent run folders older than `runs_retention_days`, except tickets a benchmark case or an open improver PR uses; the run rows stay, so costs and metrics are unchanged.

### Alerts

The factory tells you when a ticket needs a person: it waits for your answers, or for you to approve a spec, a plan or a mission; it is blocked, escalated, over budget, or held by a hook or repeated errors; its PR is ready for review. Each arrival is announced once. Gates a ticket passes on its own (mission children, chores, plans trusted at L2) stay silent.

Alerts always arrive as macOS notifications. To get them in Slack too, with a link that opens the ticket:

1. In Slack, create an app at api.slack.com/apps, switch on **Incoming Webhooks**, and add a webhook for the channel you want.
2. In the console open **Settings > Integrations > Slack**, paste the webhook URL (`https://hooks.slack.com/services/...`), switch it on and save.
3. Press **Send a test message**.

**Console address** is where the links open. Leave it empty to use the address the console was last started with: its `--public-url` (the first one, if there are several), otherwise `http://127.0.0.1:<port>`. To answer from a phone it must be an address the phone can reach (step 12, Tailscale). The page asks for sign-in; the link alone grants nothing, and nothing can be approved from inside Slack.

The webhook URL is a secret: it is kept in the keychain only. Passwords, keys and personal data found in a ticket's text are masked before a message is sent. If Slack can't be reached the line carries on: the alert is not sent again, and an `alert_failed` event on the ticket says why.

### Drive it from Claude Code (MCP)

The repo root has `.mcp.json`, so a Claude Code session opened in `software-factory/` sees the `software-factory` MCP server (start_ticket, status, steer, pause, resume, report, answer, metrics, run_benchmark). `answer` replies to a ticket's questions only: approvals and `/trust` sent through MCP are refused, so a session reading untrusted text can't approve on a person's behalf. For use from any folder:

```bash
claude mcp add software-factory -s user -- uv run --directory ~/code/software-factory/factory factory --root . mcp
```

Then: "start a ticket to filter tasks by status" in any Claude Code session.

To give a session only what is known about one project (its map, its decisions), with no way to drive the line:

```bash
claude mcp add my-project -- uv run --directory ~/code/software-factory/factory factory --root . knowledge-mcp --project my-project
```

It can propose a decision; only a person can make one active.

### The system map and decisions

The runner reads every repo's default branch and keeps a map of who calls whom. Nothing needs setting up. In `factory.yaml`:

```yaml
system_map: { enabled: true, every_min: 10, max_chars: 9000 }   # these are the defaults; max_chars is per agent call
```

See it on the System page, or with `factory map --project P [--refresh] [--who "GET /api/tasks/{id}"]`.

Where the map is wrong or silent, the repo says so in `.factory/system.yaml` on its default branch. Every key is optional:

```yaml
purpose: Takes payments for the shop
owner: "@acme/payments"
kind: service
depends_on: [billing-api, Stripe]
hosts: [payments.acme.example]      # calls to these addresses are calls to this repo
serves: ["GET /internal/health"]    # routes the factory cannot see
not_serves: ["GET /old"]            # and ones it sees by mistake
calls: ["POST /api/invoices"]
not_calls: []
```

The same file may be a full `component` record (add `schema: factory.component/1` and a `name`), so another tool can write it: see [`packages/README.md`](../packages/README.md).

To have a calling repo tested against a change before it is merged, give **the caller's** profile a `contract` command. The service's code is in `$FACTORY_PROVIDER_DIR`, first as it was and then as the ticket leaves it:

```yaml
commands:
  contract: python3 contract/check.py "$FACTORY_PROVIDER_DIR"
```

Use a command that really reads or starts the service. A test suite that mocks the API passes both times and proves nothing.

Write down a design that is only temporary, and a person is asked before the factory builds on it:

```bash
uv run factory decision --project P add --title "Reads skip the store" --context "Handlers query the table themselves." \
  --target "All reads go through TaskStore." --review-by 2027-06-30 --path "src/api/**"
uv run factory decision --project P activate 1
```

### In PR threads

A comment that starts with `/factory fix this` on the factory's PR (from a repo writer, or from the ticket's creator once their GitHub login is mapped) sends that comment back through implement → verify and pushes to the same PR. Map logins to tracker users in `factory.yaml`:

```yaml
identities: { alice-gh: "5b10ac8d82e05b22cc7d4ef5" }   # GitHub login -> tracker (Jira accountId) user
```

---

## 10. Optional lanes

All are off or on a stand-in by default. Turn them on in `factory.yaml`.

| Lane | Turn on | Needs |
|---|---|---|
| **Jira** intake | `tracker.kind: jira`, fill `tracker.jira.site` and `email` | a FACT project, a Factory Bot account, its token in `factory/jira` |
| **GitHub Issues** intake | Settings → Integrations → GitHub Issues, or `tracker.kind: github` | see [GitHub Issues](#github-issues) below |
| **Release** (deploy → canary → released / rollback) | `release.enabled: true` (on by default) | a `release:` section in the repo profile (Dockerfile, health path, canary journeys). Staging is Docker on 127.0.0.1. Drill: `factory release exercise --plant bad-summary` |
| **Sentry** signals | `sentry.kind: api`, fill `url`, `org`, `project` | a Sentry token in `factory/sentry` |
| **Slack** alerts | the console: Settings > Integrations > Slack | an incoming webhook URL (step 9, Alerts) |
| **Search by meaning** in the knowledge base | stop the console and the runner; `uv sync --extra semantic`; `rag: {embedder: fastembed}` in `factory.yaml`; `factory kb reindex`; start them again | about 64 MB for the model, downloaded once to `~/.cache/fastembed`; no account, no cost |
| **Confluence** pages as project knowledge | the console: Settings > Integrations > Confluence, then a space per project | see [Confluence](#confluence) below |
| **Charters** (standing goals on a heartbeat) | `enabled: true` in `charters/<name>.yaml` | its objectives' signals (e.g. Sentry) |
| **Recipes** (chores: dependency bump, lint autofix, docs sync, secret scan, API drift) | `enabled: true` in `automations/<name>.yaml`; run now with `factory recipe run <name>` | nothing extra |
| **Hooks** (policy on transitions and edits) | `hooks:` in `factory.yaml` or `repos.<name>.hooks` | the hook scripts in `hooks/` |
| **Formatters** (run on the Dev's changed files before verify) | `repos.<name>.format` in `factory.yaml`: path glob → command, `{files}` is the matches | the formatter the repo already uses |
| **Red team** | `factory redteam run --plant idor-tasks` | Docker; staging runs on an internal network with no internet |
| **Benchmarks** | `factory bench case FACT-2`, then `factory bench run implement-models` | merged tickets; real calls for real quality numbers |

### GitHub Issues

> **On a public repo, everything the factory posts is public.** Its questions, the spec, the plan, budget and cost comments, and the hot-fix issues it files after a failed release (with the tail of the server log) can be read by anyone. Use a private repo if any of that should stay inside. Red-team findings are the one exception: they are never filed on a public repo.

In the console, open **Settings → Integrations → GitHub Issues** and fill in:

- **Repositories:** a prefix for each repo, as `PAY=acme/payments-api, WEB=acme/web`. Issue #12 of the first is then ticket `PAY-12`. Pick prefixes no earlier ticket uses: an issue whose key the factory already knows is taken for that old ticket. In **Projects**, give each prefix to the project its tickets belong to; until then only admins see them.
- **Start label:** `factory` unless you change it.
- **Bot login** (optional): issues assigned to this account start too. Leave it empty if the factory works under your own login, or every issue you assign to yourself becomes a ticket.
- **Access token** (optional): a fine-grained token with Issues read and write on those repos, kept in the keychain. Without one the factory uses `gh auth token`. The account needs write access to the repos.

Press **Test connection**, switch it on, and restart the console or runner. Only one tracker can be on at a time. In `factory.yaml` the same settings are:

```yaml
tracker:
  kind: github
  projects: [PAY]                  # the same prefixes as below
  github:
    repos: { PAY: acme/payments-api }
    label: factory
```

How it behaves:

- **Starting.** An open issue with the label (or assigned to the bot login) is picked up at the next poll. The person who labelled or assigned it must have write access. A label that an issue template puts on a stranger's issue does not count, and neither does one set by a GitHub Action. Labelling a stranger's issue lets its author answer the factory's questions and edit the text until the spec is approved. Later edits are not passed to the agents. The spec, the plan and the pull request are yours to approve.
- **Replies.** Only the issue's author and people with write access are heard; other comments are ignored, and the factory does not answer them. Both can answer. `/approve`, `/approve-plan`, `/trust` and `/tpm-note` need write access, even from the issue's author, and `approvers` in `factory.yaml` does not change that. Comments written before the factory picked the issue up are not read, so put what matters in the issue's text.
- **Type.** The label `bug` makes a Bug, `task` a Task, anything else a Story.
- **Status.** One label at a time, such as `factory: Awaiting approval`. The pull request says `Closes acme/payments-api#12`, so merging it closes the issue. The factory itself closes an issue only when it turns the ticket down (`factory: Won't Do`), as not planned. A mission's parent issue has no pull request of its own: close it yourself.
- **Notifications.** GitHub does not notify you about comments made with your own login. For that, give the factory its own GitHub account and paste that account's token.
- **Rate limits.** Repeated reads are conditional, so they cost nothing while nothing changes. When GitHub says to wait, the factory waits and no ticket is held.

### Confluence

> **Everyone in the project will see what the factory reads.** The factory reads with one account. It indexes every page of the space which that account can read, and shows the passages to all of the project's people and agents, including people who can't open the page in Confluence. Use an account made for this, and give it only the spaces (and the restricted pages) you want in the factory.

1. In Atlassian, create an account for the factory, let it view the space, and make an API token for it at id.atlassian.com/manage-profile/security/api-tokens. Use a classic token: one with scopes goes through another address, which the factory does not support.
2. In the console, open **Settings → Integrations → Confluence**. Fill in the site (`https://yourteam.atlassian.net`; nothing else is accepted), the account's email and the token, switch it on and press **Test connection**. The token goes to the keychain.
3. On the **Knowledge** page, pick the project and give it its space key (the part after `/spaces/` in the space's address). Only an admin can, because the factory's account may read more than a project's manager.

The same from the command line, with `confluence: { site: "https://yourteam.atlassian.net", email: "bot@yourteam.com" }` in `factory.yaml`:

```bash
security add-generic-password -s factory/confluence -a bot@yourteam.com -w
uv run factory kb space ENG --project payments
uv run factory kb sync --project payments       # read it now; without --project, every linked space
```

How it behaves:

- **When.** The runner reads each space every 6 hours (`confluence.sync_every_h`; 0 means only by hand), in its own process, so tickets don't wait. A paused line doesn't start one. **Sync now** works at any time, for a project's managers. After a failed sync it tries again in 15 minutes, or later if Confluence asks for that.
- **What.** Only pages whose version changed are read again. Page text and titles are masked like an upload. Attachments, comments, blog posts, and what a macro would show are not read; text and code written inside a macro is. A page over 5 MB is left out, and a space with more than 2,000 pages is refused until you raise `confluence.max_pages`.
- **Removals.** A page that was deleted, archived, moved to another space or restricted away from the account leaves the index at the next complete sync, so its text can be served until then. A token that expires stops the syncs but keeps the pages already read. So does turning the integration off in the console, unless `factory.yaml` has a `confluence:` site and email too: those then take over and the syncs go on. To stop for certain and take the pages out at once, unlink the space.
- **Settings.** What is saved in the console works at once. A change to `confluence:` in `factory.yaml` needs the console and the runner restarted.
- **When something fails.** A list of pages that did not arrive whole removes nothing. The Knowledge page and `factory kb space` say what went wrong; the log is `kb-sync.log` in the runs folder.
- **Links.** Agents get the page's address with each passage, so they can name it in a question or a spec. What they post in the tracker can then carry a page's address or words from it.
- **Not tried yet.** This is tested against a stand-in for Confluence built from its published API description, not against a real site. Check the first sync's page count against the space.

---

### Choosing the parts

`subsystems:` in `factory.yaml` says which parts the factory uses:

```yaml
subsystems:
  knowledge: builtin               # ours (packages/knowledge); the default
  # knowledge: off                 # none: no documents, map or decisions, and no pages for them
  # knowledge: acme_docs:make      # another one: a Python package that is installed beside the factory
  security: builtin                # the same choices (packages/security)
  planning: builtin                # the same choices (packages/planning)
  release: builtin                 # the same choices (packages/release)
  execution: builtin               # the same choices (packages/execution)
```

`off` has to be said. If the part that is named can't be loaded, the factory does not start: decisions hold plans back,
so doing without them by accident would let through what a person was meant to see. With `off`, what was stored stays
where it is, and turning it on again finds it.

`security: off` never reads as safe. Every pull request says that nothing was attacked, a ticket that was filed for a
flaw waits for a person because nobody can show that the flaw is gone, and the "no open flaws" goal can't be met. A part
that breaks while it checks a change sends the ticket to a person too. (`security.enabled: false` is another thing: the
part is there, and changes are not attacked.)

`planning` writes the questions, the spec and the plan. It proposes and no more: the factory seals the questions, marks
the sensitive files from the repo's own list and waits for the approvals, whatever a plan says about itself. With
`planning: off` each ticket waits until somebody gives it a plan: `factory plan KEY plan.json`, written by hand or with
`planning plan` ([packages](../packages/README.md)). That command works with the part on too, until the work starts. A
ticket that is too big for one change is still split into a mission by the factory's own Lead. Planning keeps no
database of its own: a ticket's spec and plan are in `factory.db`.

`release` puts a merged version on staging and measures it. The factory decides from the numbers whether it stays, rolls
it back, opens the incident and files the hot-fix. `release.enabled` says whether this factory releases at all, and
`subsystems.release` who does it: with either one off, a merged ticket goes straight to the watch for reverts, and new
feature flags stay off. Turning it off does not stop a version that is up. A part that deploys somewhere else can give
an address as the `ref` of what it started. It keeps no database either.

`execution` writes the change. It gets the approved plan, reads the ticket's checkout and returns edits; it can't write
there itself. The factory applies them under its own rules (sensitive files, hooks, the hidden scenarios) and then runs
every check itself, so a part never says whether its own work is good. With `execution: off` the factory hands each
ticket to a person: somebody builds it in the ticket's worktree, by hand or with their own agent, and `factory resume
KEY --handoff` sends it to the checks. What fails comes back to them the same way.
Their change goes through the same rules: a sensitive file that the plan does not allow sends the ticket back for a new
plan, and the edit hooks run on what they changed. Two things still write files with `off`: the E2E agent, under `e2e/`
only, and a chore whose recipe is a command. The checks are not a part that can be turned off. It keeps no database.

Your own part is an object with the methods of `swf_records.parts.Knowledge`, `Security`, `Planning`,
`Releasing` or `Building`.
`swf_records.testing` has the tests it must pass. `factory/tests/standin_*.py` are complete ones, in about 60 lines each.

### Backups

`factory backup` copies the state, knowledge, security and tracker databases with SQLite's online backup, so it is safe while the runner works. To run it nightly with launchd, save this as `~/Library/LaunchAgents/com.example.factory-backup.plist` (paths are examples) and `launchctl load` it:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.example.factory-backup</string>
  <key>ProgramArguments</key><array>
    <string>/opt/homebrew/bin/uv</string><string>run</string><string>--directory</string>
    <string>/Users/you/code/software-factory/factory</string><string>factory</string><string>backup</string>
    <string>--keep</string><string>14</string>
  </array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>2</integer><key>Minute</key><integer>30</integer></dict>
</dict></plist>
```

### Schema changes

The state database records its schema version (`PRAGMA user_version`). A newer factory applies its migrations once, in order, the first time it opens the database; a database made before migrations existed is taken as the baseline. Back it up first (`factory backup`).

**Knowledge and security in databases of their own.** Documents, the map and decisions, and the security findings, used
to be in `factory.db`. The first command or console that needs them moves them to `factory.knowledge.db` and
`factory.security.db` beside it. For each, it writes a checked copy of the whole
`factory.db` to `backups/` in the same folder, copies the rows, compares every one, and only then removes the old tables.
Stopped half way, it picks up at the next start. Stop the console and the runner before you update, because an older
version can't read the moved tables. From then on the three files belong together: back up and restore all of them.
`factory.security.db` holds working attacks, so only its owner can read it, and so should whoever has the backup.

To go back to the older version, stop everything first. In the state folder, delete `factory.db` and
`factory.knowledge.db` and `factory.security.db` **together with their `-wal` and `-shm` files**, then copy the file from `backups/` in as
`factory.db`. A left-over `-wal` file would be played back over the restored database and damage it. What was added since
the move is lost.

**Knowledge documents (version 10).** Documents now belong to projects. With one project, everything there is goes to it and nothing changes. With several, the factory can't know whose an old document is, so **agents stop getting the old documents** until an admin assigns them: on the Knowledge page, or with `factory kb list` and `factory kb assign N --project ID` (`--share` for every project). Passages that reached another project's tickets before the upgrade are still in those tickets' run records.

### Releases and the network

Release containers run on `factory-staging-net`, an internal Docker network with no route out. A small forwarder container (same name plus `-fwd`) carries the canary's requests in from `127.0.0.1`. Container and image names carry a short id of the instance, so a demo instance never touches another instance's staging.

## 11. Moving an existing factory to another machine

The definition is in git; the history is in two folders.

| Folder | Holds | Move it? |
|---|---|---|
| `factory/.factory-state.nosync/` | `factory.db` (tickets, runs, scores, lessons, trust, releases), `factory.knowledge.db` (documents, the map, decisions) and `tracker.db` (the local tracker) | yes, to keep history |
| `factory/runs.nosync/` | transcripts and artifacts, kept 90 days | yes, if you want transcripts and reports |
| `factory/.factory-state.nosync/work/` | clones and worktrees | no: delete it, the factory re-clones |
| `.factory-demo-*.nosync/` | demo instances | optional |

On the old machine:

```bash
uv run factory stop                      # or stop the console/runner process
cd ~/code/software-factory/factory
tar czf ~/factory-state.tgz --exclude='.factory-state.nosync/work' .factory-state.nosync runs.nosync
python3 sandbox/sandbox.py cleanup       # remove its sandboxes
```

On the new machine, after steps 2–7:

```bash
cd ~/code/software-factory/factory
tar xzf ~/factory-state.tgz
uv run factory validate && uv run factory status
uv run factory console --run
```

Tickets resume where they were: every comment is posted idempotently, so nothing is posted twice. Keys don't travel with the archive: store them again (step 6). Never run two runners against copies of the same state that both talk to the same GitHub repo and tracker.

---

## 12. Rebuilding the app's UI

The built app (overview and console) is checked in (`src/swfactory/console/static`), so running it needs no Node. To change it:

```bash
cd console-web
npm ci
npm run dev        # http://127.0.0.1:5173, proxies the API to 8787
npm run build      # writes into ../src/swfactory/console/static
```

### Opening it from your other devices (Tailscale)

The console only answers on this machine. To reach it from your own tailnet, tell it the one address to accept and
put `tailscale serve` in front (pick an HTTPS port that `tailscale serve status` does not already show):

```bash
uv run factory console --run --public-url https://<machine>.<tailnet>.ts.net:8446
tailscale serve --bg --https=8446 http://127.0.0.1:8787
```

The console has no login: everyone who can open that address can start tickets, reply and approve. Never expose it
with `tailscale funnel` or a public tunnel. To take it down: `tailscale serve --https=8446 off`.

---

## 13. Troubleshooting

| Symptom | Fix |
|---|---|
| `RealCallsDisabled: harness.allow_real_calls is false` | Set it to `true` (in `factory.yaml` or the instance overlay). |
| `no Gemini API key in Keychain service 'factory/gemini'` | Store it (step 6) under account `api-key`. |
| `docker: ... bind source path does not exist` | Docker Desktop lost a file share after a folder was recreated. The factory retries once; if it persists, restart Docker or use a new instance folder name. On Docker Desktop, the repo must sit under a shared path (`/Users` is shared by default). |
| Sandbox can't reach a package host | Add it to `sandbox/proxy/allowlist.txt`, then `python3 sandbox/sandbox.py reload`. |
| Port 8787 in use | `factory console --run --port 8790`. |
| A ticket says `escalated` | `factory status KEY` shows why, and the thread has the last failing evidence. Fix the cause, then `factory resume KEY` (it restarts from clarify), or take it over with `factory handoff KEY`. |
| A ticket sits at a hook | `factory hooks` shows the block; `factory hooks note KEY "..."` adds a TPM note and retries. |
| Perf fails on a change that shouldn't affect speed | Perf fails only above +10% **and** +25 ms p95 after a re-measure, and only one perf check runs at a time; on a busy machine set `concurrency: 1`. |
| `gh` push or PR fails | `gh auth status`; it needs `repo` and `workflow` scopes (`gh auth refresh -s repo,workflow`). |
| Agents no longer get `knowledge` | `factory kb list`: an UNASSIGNED document needs `factory kb assign`, a STALE index needs `factory kb reindex`. If `rag.embedder` was changed while the console or the runner was on, restart them: they still search with the old one and leave out every re-embedded document. Do that before pressing **Re-embed all**, which would turn the documents back. A `knowledge_error` event on the ticket says when the search itself failed. |
| `search by meaning needs the fastembed package` | `uv sync --extra semantic`. A plain `uv sync` removes it again, so add the extra each time. |
| Stray containers after a crash | `python3 sandbox/sandbox.py cleanup` and `docker ps -a --filter name=factory-release -q \| xargs -r docker rm -f`. |

---

## Linux notes

- **Keychain:** `keyring` uses the Secret Service (GNOME Keyring or KWallet). On a headless server install `keyrings.alt` (`uv add keyrings.alt`) and set `PYTHON_KEYRING_BACKEND=keyrings.alt.file.PlaintextKeyring`, or use a proper secret store; store keys with `uv run keyring set factory/gemini api-key`.
- **macOS notifications** use `osascript` and are skipped silently on Linux. Slack alerts work the same.
- **Docker:** add your user to the `docker` group. No file-sharing setup is needed.
- Everything else (uv, gh, the sandbox, the console) works the same.
