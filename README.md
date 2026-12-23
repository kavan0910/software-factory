# Software Factory

A ticket-to-pull-request factory. Tickets go in, specialist agents work along a declared blueprint, and reviewed pull requests come out. People own every gate: the creator approves the spec, and a reviewer merges the PR. The factory learns from every run.

> **Status:** every planned phase and the Security Lab are built (see [`factory/README.md`](factory/README.md)). Real model calls are off by default and the demo uses scripted agent output, so treat it as a working proof of concept, not a production service.

## How it works

```
ticket ─▶ clarify ─▶ spec ─▶ plan ─▶ implement ─▶ verify ─▶ review ─▶ merge ─▶ release
            PM+TPM    you      you     Dev          QA, Perf   a person   a person  canary
                    approve  approve   (sandbox)    Security
```

- **A blueprint, not a prompt.** The line is declared as code in [`factory/stages/blueprint.yaml`](factory/stages/blueprint.yaml) (26 states, 51 transitions). The engine enforces it, so a run can be paused, resumed and replayed.
- **People at the gates.** Specs and plans need a person's approval (trust levels L0 to L2 decide how much). A person always merges the PR.
- **Sandboxed agents.** Agents return typed JSON. The orchestrator applies it. Every command runs in a per-ticket Docker container that can reach only allowlisted hosts, with no credentials inside.
- **Verification the Dev can't game.** QA writes sealed acceptance scenarios before the Dev's first call. The Dev learns only which criterion failed, never the scenario.
- **Changes are attacked before review.** The routes a change can reach are attacked on a throwaway copy, beside main. A serious flaw the change brought in, proven by the attack, stops it. Source review, drills and project roles are in [`factory/security/`](factory/security/README.md).
- **It knows the system around the change.** A map of routes, callers and owners is read from git, and a change that would break a known caller goes back before the pull request. Decisions marked temporary carry their goal, and a plan that touches one waits for a person. Documents belong to one project. Any coding agent can ask about all three over MCP (`factory knowledge-mcp`).
- **It keeps its pull requests mergeable.** When main moves under a waiting PR, the factory merges main in, has the Dev resolve any conflict, and checks the whole change again. It never force-pushes over someone's work and never merges the PR.
- **You see the likely cost before you say yes.** A plan comes with a cost range, time and chance of rework, counted from finished tickets like it, or an honest "not enough history".
- **It improves.** Eight scorers grade every run, the Lead's retro produces lessons, and the improver opens PRs against this repo, gated by benchmarks.
- **UI changes are looked at.** Changed pages are opened on main and on the branch, shown side by side, and checked for new accessibility problems. Design pictures and Figma frames can go to the agents, if you switch that on.
- **Risky changes ship switched off.** A repo that declares feature flags gets schema and sensitive changes behind one. After release the flag goes to 10%, 50% and 100% of users, and goes back to off by itself if errors rise.
- **Past the merge.** A release lane runs a canary on staging, rolls back on failure, and files a hot-fix with the failing requests.

## Quick start

```bash
git clone https://github.com/kavan0910/software-factory.git
cd software-factory/factory
uv sync                       # Python 3.12
uv run factory validate
uv run factory tracker create --title "Filter tasks by status" --reporter alice --assign
uv run factory tick
uv run factory console --run  # http://127.0.0.1:8787
```

Requirements: macOS 14+ or Linux, 16 GB RAM, Docker, `uv`, `git` and `gh`. The full walkthrough (sandbox build, credentials, optional lanes, moving between machines) is in [`docs/SETUP.md`](docs/SETUP.md).

## Use your own API key, accounts and integrations

The repo ships with **no API key**. Out of the box the factory runs on a scripted model, so you can see the whole line work for free. To run real agents on your own account:

1. Open the console, then **Settings → Use my own API key**.
2. Pick Claude or Gemini, paste your key and switch it on. The key goes into your computer's keychain (never the repo, the database, the run records or the logs), and calls go from your machine straight to the provider. The per-ticket and daily budget caps in `factory.yaml` still apply.

The first time you open the console you are asked to **create the admin account**. After that everything needs a sign-in:

| Account | Can |
|---|---|
| `admin` | everything: every project, repo and account, plus invite codes |
| `manager` | owns **Settings** (API keys, integrations) and the line's pause switch, but cannot touch accounts. Works in the projects they are added to |
| member (`operator` or `viewer` on older accounts) | works only in the projects they are added to |

### Projects

A **project** is a set of repos and the people who work on them. Every ticket belongs to one project, picked by its tracker key (`PAY-12` belongs to the project that owns `PAY`). Repos are shared across projects, so one repo can serve several.

What someone may do is their **role in each project**:

| Project role | Can |
|---|---|
| `manager` | everything below, plus add and remove people, change their roles, and add and remove the project's knowledge documents |
| `operator` | start and steer tickets, approve at the gates |
| `viewer` | look (tickets, runs, the project's knowledge documents), change nothing |

People see only the projects they belong to; anything else answers "not found", so ticket keys cannot be probed. Admins see and manage every project, and **Projects → Repositories** shows which repo is used by which project. Repos are declared in `factory.yaml` (which is also where their hooks live); admins can add simple ones (an https address and a branch) from the console. Upgrading creates a `default` project holding every existing repo and ticket, and keeps everyone's current access.

**Is a repo ready?** The project's page (or `factory ready`) lists what each repo still needs before tickets on it go well, and suggests a starting profile for one that has none.

**One ticket, several repos.** A ticket runs on one repo, the first one of its project. When a project has several repos and the TPM sees that the change needs more than one (say an API and its client), the ticket becomes a **mission**: the Lead splits it into child tickets and names the repo each one changes, you approve the plan once (`/approve-mission`), and every child then runs the ordinary pipeline on its own repo, with its own branch, checks and **pull request**. A child that needs another's interface waits for it, so the repos change in order. The parent lists every repo its children touch and is done only when all of its pull requests have been merged by a person. Because there is no single `main` to check across repos, such a mission's milestones close when their children land rather than on sealed scenarios. A repo can only be named if the project uses it, and a repo that an unfinished ticket changes cannot be taken out of the project.

Admins create accounts directly or hand out one-time **invite codes** (5 minutes to a day, for any role). **Settings → Integrations** connects Jira or GitHub Issues, Sentry, Slack and the git host from the console, with tokens kept in the keychain. Slack gets a message, with a link to the ticket, whenever a person is needed. If you serve the console on a public URL (`factory console --public-url https://…`), it is never open: the first admin needs a setup token printed in the server's terminal.

## What is here

| Path | What it is |
|---|---|
| `docs/SETUP.md` | **Start here:** set up and run the factory on a new machine, day-to-day use, optional lanes, moving it between machines. |
| `docs/software-factory-plan.html` | The POC plan (Rounds 1–6, 12 phases, decision log). Open it in a browser. |
| `docs/software-factory-competitive.html` | Comparison with Agentastic and Factory (22 December 2026), and the gaps that are left. |
| `docs/software-factory-grill.html` | The original grilling session that shaped the plan. |
| `docs/history/` | Earlier versions of the plan and the competitive review. |
| `video/` | The demo film (Remotion). Rendered cuts are in `video/out/`. |
| `skills/agent-ready/` | A Claude Code skill that indexes a repo for agents (TOON index under `.factory/index/`). |
| `factory/` | The factory engine (Python 3.12): factory-as-code definition, blueprint engine, tracker, harness, clarify loop, trust gate, sandbox. All phases built (0–11); see `factory/README.md`, and `docs/SETUP.md` to run it. The pilot app lives in the private `kavan0910/pilot-tasktracker` repo. |

## The app

The overview page and the console are one React app in `factory/console-web/`, served by `factory console` on one port
(the overview at `/`, the console at `/console/`). It is built into the Python package, so running it needs no Node.
To change it, see `docs/SETUP.md` §12.

## Demo video

```bash
cd video
npm install
npx remotion studio
```

`video/out/software-factory.mp4` has music; `software-factory-nobgm.mp4` keeps only the sound effects.

The music track is not in the repo (its licence doesn't allow redistributing it on its own). To re-render with music, download "House Vibez" by Lily J from Mixkit (https://assets.mixkit.co/music/745/745.mp3) and save it as `video/public/audio/bgm.mp3`. Sound effects are CC0 from Freesound; see `video/public/audio/sfx/FREESOUND-CREDITS.md`.

## agent-ready skill

Copy `skills/agent-ready/` into `~/.claude/skills/` and run `/agent-ready` in a repo. It needs only the Python 3.9 standard library.
