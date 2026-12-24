# Packages

The parts of the factory that can be installed without the factory.

| Package | What it is | Needs |
| --- | --- | --- |
| [`records`](records/) | The six records the parts exchange, as versioned formats | pydantic, pyyaml |
| [`knowledge`](knowledge/) | What a team knows about its system: documents, a map of who calls whom, decisions | the two others, httpx, mcp |
| [`security`](security/) | Finds security flaws and proves them, on throwaway copies only | the two others, httpx |
| [`planning`](planning/) | Turns a request into questions, a spec and a plan, with the agent you already use | the two others |
| [`release`](release/) | Puts a version on staging, sends it traffic, says how it did | `records`, httpx |
| [`execution`](execution/) | Has an agent build an approved plan, and come back to what failed | `records` |
| [`checks`](checks/) | Runs a repo's own checks on a change and writes down what they showed | `records` |
| [`base`](base/) | What every part shares: masking, secrets, git safety, SQLite, embeddings | nothing (`semantic`: fastembed) |

A package may import `swf_base` and `swf_records`, and never the factory or another part. A test checks it.

## Using one part alone

**Knowledge**, on your machine, for you and your coding agent. No factory, no server and no account:

```bash
uv tool install ./packages/knowledge
knowledge init                                    # then name your projects and repos in .knowledge/knowledge.yaml
knowledge map --project shop --refresh            # what the repos serve, and who calls whom
knowledge kb add docs/*.md --project shop
claude mcp add shop -- knowledge --home "$PWD/.knowledge" mcp --project shop
```

The agent can then search the documents, ask who calls a route before it changes one, and propose a decision. Only a
person can make a decision active: `knowledge decision --project shop activate 1`.

**Security**, for one repo, with no factory and no model. Docker must be running:

```bash
uv tool install ./packages/security
security init                  # then name your repos in .security/security.yaml, and how the app is used in scope.yaml
security scan --repo shop      # gitleaks, semgrep and trivy
security check --repo shop     # attacks the change in this folder: run it before you, or your agent, ask for a review
security attack --repo shop    # attacks everything on the main branch
```

`check` and `attack` build a throwaway copy of your app from `.security/staging/Dockerfile.app`, which you write, on a
Docker network with no way out. **No command takes an address**, so none can attack something that is live. With no model,
only the attacks a proof exists for are tried, and the source is read by scanners alone; the results say so. Exit code 1
is a flaw, 3 is "not everything was checked". The app must listen on port 8000 and describe itself with OpenAPI. The
`.security` folder holds working attacks: keep it private.

**Planning**, with any agent that reads a prompt on standard input and answers on standard output:

```bash
uv tool install ./packages/planning
planning ask request.md --agent 'claude -p'                        # what to settle before anybody builds
planning plan request.md --agent 'claude -p' --answers answers.md  # writes plan.json, a plan record
planning check plan.json                                           # what is wrong with a plan; no model, for CI too
```

The first line of `request.md` is the title. No key is kept here: the agent is the one you are signed in to, and what it
costs is on your account. A plan is always written as a draft. To have a factory build it, `factory plan KEY plan.json`:
it is approved on the ticket, like any other.

**Release**, to try a version before anybody uses it. No model and no account; Docker must be running:

```bash
uv tool install ./packages/release
release canary --tree . -o release.json    # build it, start it, send it traffic, take it down again
```

How the app starts and what it is sent come from the repo's own `.factory/profile.yaml`:

```yaml
release:
  docker: { dockerfile: Dockerfile, port: 8000 }
  health: /health
  traffic: ["/api/items", "POST /api/items"]
```

The container has no way out to the network, and no command takes an address, so this never touches something live. Exit
code 1: too many requests failed, they were too slow, or it did not start. `--local` runs `release.start` as a process
instead, with your rights, for a repo without Docker.

**Execution and checks**, from an approved plan to a change somebody can review, with your own coding agent:

```bash
uv tool install ./packages/execution && uv tool install ./packages/checks
planning approve plan.json --by ann                            # a person has read it; a draft is not built
execution build plan.json --agent 'claude -p --permission-mode acceptEdits' \
    --check 'checks run --plan plan.json -o change.json'
```

The agent works in your checkout. When the check fails it is asked again with what failed, three times at most, and the
change is left there for you to read. `execution brief plan.json` prints what the agent is told, for a tool that does
the rest itself. `checks run` works on any change: it runs the tests and the linter that `.factory/profile.yaml` names,
as the base branch has it, so a change can't swap them for others; it can still edit the tests they run, so read those.
It says when a sensitive file was touched without an approved plan for it, and writes a change record. It runs on your
computer with your rights, and it does not judge whether the criteria are met; the record says so. Exit code 1:
something failed. 3: something was not checked. An agent that edits the plan it was given is stopped.

## Replacing a part in the factory

`swf_records.parts` says what the factory asks of a part, and `swf_records.testing` has the tests a stand-in must pass.
Name yours in `factory.yaml`, or say `off`: see [Choosing the parts](../docs/SETUP.md#choosing-the-parts).

## The six records

| Record | What it says | Who writes it in the factory |
| --- | --- | --- |
| `component` | A piece of the system: purpose, owner, what it needs, where it runs | The system map, or the repo itself |
| `decision` | A design choice; a temporary one says what should replace it and when to look again | A person, or an agent as a proposal |
| `plan` | What was asked for, how it will be built, who approved it | The PM and the Lead |
| `change` | A branch: what it touches, and the evidence that it works | Verify and the pull request |
| `finding` | A flaw, its proof, whether the proof still works. Always private | The Security Lab |
| `release` | A version put live, how it did, whether it was rolled back | The release lane |

```bash
swf-records schema change          # the format, as JSON Schema (also in records/schemas/)
swf-records check my-change.json   # is this a valid record?
factory records decision --project default   # what a factory knows, as records
```

A ticket's plan, change and releases are also written to `runs/<ticket>/records/` as they come about. Findings never are.

A repo can describe itself with a component record: put it in `.factory/system.yaml`. So a tool that sets up
infrastructure can tell the factory where something runs.

**Versions.** `"schema": "factory.change/1"`. Within a version, fields are only added, and a reader keeps the ones it does
not know. Anything that would break a reader is version 2, which a version 1 reader refuses.
