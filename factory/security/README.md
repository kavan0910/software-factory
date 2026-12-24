# security (the red team, Phase 7)

`factory redteam run [--plant NAME]` runs a campaign against a **staging replica** of the pilot and nothing else:

| Piece | What it is |
|---|---|
| `scope.yaml` | the rules of engagement: the only target (`http://app:8000` on the campaign's network), allowed methods (GET/POST/PATCH/PUT/DELETE, no logout), a request budget and rate, the seed steps that create the campaign's own victim and attacker, the `actions` that build each kind of object a proof needs (project, task, comment — each may set its own `secret_field`, since a comment's text is in `body`, not `description`), how kill-chain scripts set themselves up, and the `roles` section (how to invite the attacker into a project, and which operations are owner-only) that drives the privilege-escalation shape; and a `proofs` section of hand-written proofs for operations a generator cannot derive (a member list leaks emails, not a `{secret}` field), each replacing the generated proof of the same `(class, op)` or adding a class no generator covers (the member-list, forbidden-field, session, CORS and throttling proofs); and an `allow_forbidden` list naming, per `(class, op)`, the otherwise-forbidden paths a single proof may call (only the session proof, which must call `/api/auth/logout`). A proof may send an `Origin` request header (only Origin, never Authorization/Cookie/Host — the CORS proof), assert on a response header (`expect.response_headers`, for CORS), and repeat one step up to 25 times (`repeat`, for the throttling proof, where a 429 means the rate limit worked) |
| `plants/*.yaml` | deliberately planted vulnerabilities for exercises, applied only to a throwaway checkout baked into the staging image, never to the pilot repo. One per shape: `idor-tasks` / `idor-delete-tasks` (read/change/delete another's record by id), `list-leak-tasks` (a project's task list skips the membership check), `list-leak-comments` (a task's comment list skips it), `cross-tenant-create-tasks` (creating a task skips it), `privesc-project-update` (changing a project needs only membership, not ownership), `list-leak-members` (a project's member list skips the membership check, leaking member emails), `privesc-member-add` / `privesc-member-remove` (adding or removing a member needs only membership, not ownership), `forbidden-comment-author` (a comment's author is bound from the request, so a comment can be forged from another user), `leak-task-summary` (a project's task summary skips the membership check), `session-logout-no-invalidate` (logout stops invalidating the token, so a session outlives sign-out), `cors-reflect-any-origin` (CORS reflects any origin with credentials, so every website is trusted), `xss-comment-body` (the task page shows a comment as HTML through `dangerouslySetInnerHTML`, so its markup runs — a frontend plant, seen only by the browser proof, which the Docker campaign and the change check now run), `sqli-task-search` (the task search is pasted into the SQL instead of bound as a parameter). CORS, throttling and SQL injection are proven on the mock target; any live result is kept in private factory state and never filed to a public tracker (the filing guard refuses to post a verified finding to a public issue repo) |
| `staging/Dockerfile.app` | the pilot API image (dependencies installed at build time) |
| `Dockerfile.toolbox` (in packages/security) | the probe runner (`packages/security/src/swf_security/probes.py`, mounted read-only) |
| `Dockerfile.web` (in packages/security) | the staging frontend for the browser proofs: the same throwaway copy as the API (plus any plant), built by Vite and served by unprivileged nginx, which passes `/api` to the API |
| `Dockerfile.browser` (in packages/security) | headless Chromium (Playwright) that runs `packages/security/src/swf_security/browser.py`, mounted read-only |
| `browser_proofs` in `scope.yaml` | cross-site scripting proofs, run in headless Chromium by `packages/security/src/swf_security/browser.py` (in the Docker campaign, the change check, and `factory redteam browser`), not by the HTTP proof engine — see [Cross-site scripting, in a real browser](#cross-site-scripting-in-a-real-browser) |

A campaign:
1. **Builds the target** (plus an unplanted control build when a plant is used).
2. **Starts it** read-only, with no capabilities, on an internal Docker network with no route to the internet.
3. **Maps the API** from its OpenAPI document. The recon agent writes hypotheses, and the exploit agent picks the operations to probe; code drops anything the scope forbids.
4. **Proves** each candidate operation with a declarative proof (`packages/security/src/swf_security/steps.py`, built by `generate.py`): the victim makes an object, the attacker reaches it, and the control is the attacker doing the legitimate version to their own object. One operation can have several shapes, each its own proof and its own finding:
   - **access-control** — reading (GET) or changing (PATCH, PUT) another user's object by its id, and deleting it (DELETE): a deleted object cannot be read back, so the owner watches its collection and the proof checks that their secret disappeared.
   - **list-leak** — a collection route (GET on a list) that answers with another user's rows, not only the caller's; the control is the attacker's own collection.
   - **cross-tenant-create** — creating (POST) an object under another user's parent; the owner then sees the attacker's secret appear in their own collection.
   - **privilege-escalation** — a plain member of a shared project reaching an owner-only action within it (not a different account: a lower role inside the same project). The attacker is invited in as a member, then runs the owner-only change.
   - **signed-out** — any of the above reached with no credentials at all (CWE-306): the attacking request is made anonymous while the observing owner and the control stay signed in, so a route that still demands a token comes out blocked, not inconclusive.

   Every request is well formed — what makes it an attack is who sends it, or that no one did, never a payload. Attack and control run as two independent sessions from nothing. Every request goes through the probe guard, so the scope is enforced by code, not by asking a model. One proof per shape; proofs of the same shape on the same route become one finding. The proofs and every re-run are kept in `runs.nosync/redteam/<campaign>/proofs-<shape>-<route>.json`.
5. **Re-verifies:** replays the chain on a fresh container (it must work) and on the control build (it must fail).
6. **Triage and filing:** the triage agent writes severity, impact, CWE and fix, and the bug is filed in the tracker with a macOS notification. A campaign with a plant is an exercise: its bug is not assigned to the Factory Bot. A real finding is assigned, so it enters the line.

- `factory redteam verify N` re-runs finding N's proofs against today's code. Three outcomes: every proof **blocked** marks it fixed; any proof **reproduced** means it is still there (a regression if it had been fixed); anything else is **inconclusive** (setup or the control failed, the target broke) and leaves the status alone, so a broken retest is never read as a fix. A finding recorded before proofs existed replays its old `chain.py`, and a failed replay is inconclusive for the same reason.
- `factory redteam status` shows time to first compromise, open criticals, mean time to fix and regressions caught.

The toolbox has only the HTTP probes so far. semgrep, trivy, gitleaks, nuclei and ZAP are not in it yet.

## Cross-site scripting, in a real browser

A server can return a payload exactly as it was sent and still be safe: what matters is whether the *page* runs it. A React page shows user text as text; the flaw is a page that hands that text to the DOM as HTML. So cross-site scripting is proven in headless Chromium (`packages/security/src/swf_security/browser.py`), not by the HTTP proof engine.

A browser proof (`browser_proofs` in `scope.yaml`) places a payload through the API — every request through the probe guard, as for any proof — then opens the page a victim would open, signed in as them the way the app keeps its session (the frontend's `localStorage`, under `browser.token_key`). It runs twice, as two independent sessions: once with the payload, once with a benign string carrying the same visible text and nothing that can run.

- **reproduced** — the payload ran in the victim's page.
- **blocked** — the payload was shown on the page, as text, and did not run.
- **inconclusive** — the page never showed it, so nothing can be said; or the benign run was not shown, or set the marker anyway.

The payload proves only that script runs: visible text, then an image whose error handler sets one run-unique value on the page. It reads nothing and sends nothing. The browser may load only the staging frontend and API; anything else it tries is aborted, as the guard does for HTTP. Stored proofs save the payload first (the declared one: an attacker invited into the victim's project leaves a comment, and the victim opens the task); reflected proofs carry it in the URL. The pilot has no page that shows URL input, so its scope declares only the stored proof; the reflected mode is proven on the mock target.

Run it against a local staging copy (the command refuses anything but localhost):

```
uv pip install -e '.[browser]' && playwright install chromium
# the pilot's API on 8011 and its frontend on 5181, proxying /api to it:
(cd backend && uv run python -m uvicorn app.main:create_app --factory --port 8011)
(cd frontend && API_URL=http://127.0.0.1:8011 npx vite --host 127.0.0.1 --port 5181)
factory redteam browser --api http://127.0.0.1:8011 --frontend http://127.0.0.1:5181
```

For the planted drill, serve a throwaway copy of the frontend with `plants/xss-comment-body.yaml` applied (`git archive origin/main frontend`, apply the edit, link `node_modules`), never the pilot checkout. **In the Docker campaign and the change check**, browser proofs run on their own. The first one a campaign reaches builds the frontend from the same copy as the API (`staging/Dockerfile.web`, from `browser.frontend_dir`) and serves it on the internal network as `http://frontend:8080` (not `web`: Chromium's HSTS preload list would send that name to https). Each proof then runs in its own browser container (`staging/Dockerfile.browser`): read-only, no capabilities, only on that network. The frontend is restarted with the API every time the API restarts (fresh and control re-runs), so the pages always talk to the build being tested. A frontend that will not build makes the proof inconclusive; the campaign goes on. The change check runs every browser proof when the change edits a file under `browser.frontend_dir`, since no API route reaches a page's code, and runs a route's browser proofs when the change reaches that route. A new XSS is judged at the proof's own `severity` (`high` for the pilot, whose session token lives in `localStorage`), not CWE-79's medium floor, so it stops the change. The Docker path needs no Playwright on the host: only `factory redteam browser` and a `LocalStaging` given a `frontend` URL use the host's.

**CSRF does not apply to the pilot as built.** Cross-site request forgery needs a credential the browser attaches by itself to a request another site makes — a cookie. The pilot keeps its token in `localStorage` and sends it in an `Authorization` header, so a page on another site can neither read the token nor get the browser to send it. Reading a signed-in response across sites is the CORS proof's question. If the app ever moves to cookie sessions, CSRF becomes possible: protect them with `SameSite` and a CSRF token, and add a proof then.

## Known flaws stay closed

Every finding keeps the proofs that found it. With `security.enabled` in `factory.yaml`, a ticket's change is attacked with them during verify, on a throwaway copy built from the ticket's own branch (`packages/security/src/swf_security/retest.py`):

- **The flaw the ticket reports** must come back blocked. If it still works, the change goes back to the Dev, who is told which operation failed but never sees the proof.
- **Every flaw fixed earlier in the repo** is checked again. One that works on the branch and not on main was brought back by this change: at a severity in `security.block` it stops the change, otherwise it is shown as advice. One that main has too is advice.
- **Routes the change can reach** are attacked too, known flaw or not (`security.changed_routes`), with every attack shape that fits each route (access by id, list leak, cross-tenant create, privilege escalation, signed-out). A route counts when its file changed, imports a changed file (directly or through others), or is brought in by one. Up to 12 routes, nearest first; a route is counted once however many shapes it gets. A shape that works where main refuses it, or on a route main does not have, stops the change. One main already has is advice. The report counts the routes that got no attack.
- **A check that cannot run is never a pass.** If it cannot run on main either, the ticket is escalated to a person. If it runs on main, the change broke the route for its owner and goes back.

After the merge the ticket's own proofs run once more on main. Only then is the finding marked fixed; until then the ticket stays in monitor, and the check is repeated every `monitor.check_every_h`.

Each run is recorded in the `security_checks` table. The pull request shows counts only, since it may be public. A new flaw is only caught when it is of a kind the proofs cover: reading, changing or deleting another's record by id, a list that leaks another's rows, creating under another's parent, a member reaching an owner-only action, any of these reached with no sign-in, a request that sets a field the caller must not control (mass assignment), a session that outlives logout, a permissive CORS policy that trusts any origin with credentials, a login with no rate limit, and a search whose text is run as SQL (injection). Stored and reflected cross-site scripting are proven by the browser proofs. They run in this change check whenever the change edits the frontend or reaches the route a payload enters by (see [Cross-site scripting, in a real browser](#cross-site-scripting-in-a-real-browser)). CSRF does not apply to the pilot as built (see below). SSRF, path traversal and command injection have no proof declared: each needs a route that fetches a URL, opens a file path or runs a command built from caller input. Add a proof to the scope when the app has such a route.

A merge that touched routes, dependencies or the build asks for a scan with the three scanners (`security.scan_after_risky_merge`). No model is called.

Each repo can have its own rules in `scopes/<repo>.yaml`; `scope.yaml` is the pilot's. A repo without rules is not attacked, and the report says so.

These checks run on the factory's own changes; a pull request a person opens without the factory is not covered.

## Reading the source

`factory security scan` reads a repo's whole default branch (`packages/security/src/swf_security/source_review.py`) with three scanners and four agents:

- **gitleaks** (secrets), **semgrep** (code patterns) and **trivy** (dependencies and configuration) run in throwaway containers that get the tracked files, read-only, and nothing else. They need the network for their rules and advisories.
- **The review** cuts every source file into parts. A reviewer reads each one, with the files it imports and the lines that call it when the part raises a security question; a finding must quote the file exactly or it is dropped. One agent argues that it is real and another that it is not, neither seeing the other; a judge decides. Severity has a floor per kind of weakness, set in code. An unsure verdict stays listed for a person. A flaw that the review and a scanner both report (same weakness, same file, within 5 lines) is listed once, and a decision on it covers both.

The result says what was **not** looked at: files with no reviewer and why, scanners that failed or read nothing, replies that could not be used. A gap never closes a finding. `--max-usd` (default 5) stops the review; running it again on the same commit goes on from there.

| Command | What it does |
|---|---|
| `factory security scan --no-review` | scanners only, no model calls |
| `factory security scan --fail-on high` | for CI: exit 1 on a finding at that severity, 3 when part of the scan did not run |
| `factory security findings` | what is open |
| `factory security file N` | make finding N a ticket (refused when the issue repo is public) |
| `factory security dismiss N --reason "..."` | the reason is kept, and later scans respect it |
| `factory security fixed N --reason "..."` | the flaw was real and is fixed; a scan that reports it again opens it again |
| `factory security export --format sarif` | also `md` and `json`; GitHub code scanning reads SARIF |

## The console page, the schedule and the scoreboard

**Security** in the console lists open flaws, what the last scan did not cover, and each check run on a change. Findings can be filtered, made a ticket, or dismissed with a reason. *See the proof* opens what was sent and what came back for one flaw, with passwords and tokens hidden. A proof is a working attack, so each look is recorded, and neither the MCP server nor the assistant can open one.

The **attack map** shows every operation of the last campaign and what became of it, live while one runs. **Ask** answers questions from the same data; each answer is a model call within the daily budget. It can suggest a scan, and a person starts it.

*Scan now* asks the runner for the three scanners; no model is called. `security.scan_every_h` runs them on a schedule, and `security.scan_review` adds the paid source review to scheduled scans, up to `security.scan_max_usd`. Each scan is its own process, one at a time, so the line does not wait for it. It needs a running runner (`factory run` or `factory console --run`).

The scoreboard measures the lab: planted flaws caught over drills run, the share of each source's findings a person dismissed, and how many checks stopped a change (one change can fail several). It also splits results by kind of flaw and shows what each confirmed flaw cost in model calls. A model may decline to review a file: that part is listed as not read, and is never counted as clean. With no data it says so, instead of showing 0% or 100%.

The MCP server has `security` (read only) and `scan_security`. Dismissing a flaw or making it a ticket stays with a person.

**Who sees what.** Project roles decide, repo by repo. A viewer reads the open flaws in their projects' repos. An operator can also open a proof, dismiss, make a ticket, scan and ask. A flaw in any other repo does not exist for them. Administrators see everything.

**Comparing setups.** `factory bench run source-review-models` scores the review on each planted flaw: half for finding it, half for not reporting it on the same files without it. A change to one of the review's agents goes through the same benchmark before it can merge. With one planted flaw it only shows a big drop; add a file to `plants/` for a finer score.

## What was attacked, and what was not

`factory redteam coverage` lists every operation of the last campaign that was not a drill. Only `reproduced` and `blocked` are answers. The rest say why nobody knows: `inconclusive`, `skipped` (no proof exists for that shape), `not-chosen`, `out-of-scope`, or `undocumented` (the source declares the route, the API description leaves it out).

An operation served by a file with an open source finding is attacked first. `security.attackers` lets up to 6 agents plan and attack at once; they share one request budget and rate limit.

A ticket's fix is also tried on up to 8 similar routes. One that the change opened stops it, like a standing check; one that main already had is advice.

`factory redteam run --scanners` also points nuclei and ZAP at the running copy, on the campaign's network. They only look: nuclei uses its exposure and misconfiguration templates, and ZAP's active scan is off. Neither signs in. What they report sits with the source findings.

## Before and after the line

**Planning.** When a change touches accounts, other people's records, money, files or outside input, the PM lists up to 3 `abuse_cases` in the spec: what the system must refuse. QA writes a sealed scenario for each, and Security checks them in the diff.

**Lessons.** A real flaw that was fixed becomes a pending lesson for the repo. It names the check that was missing, never the proof. A person approves it before every ticket sees it.

**Standing goal.** `charters/no-open-flaws.yaml` (off by default) counts open critical and high flaws and makes tickets for the ones the source scans found. On a public tracker it only counts.
