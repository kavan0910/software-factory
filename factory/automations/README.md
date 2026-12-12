# automations

Recipes for the chore lane (Phase 11, R6.6). Each `*.yaml` is one recipe; all ship `enabled: false`.

| Recipe | Kind | Every | What it does |
|---|---|---|---|
| dependency-bump | change | 24 h | `uv lock --upgrade` in the sandbox; files a chore (then a PR) only when the lock changes |
| secret-scan | check | 24 h | scans tracked files for keys and tokens; a finding files a Bug |
| lint-autofix | change | 7 d | ruff's safe fixes and the formatter over the backend |
| docs-sync | change (agent) | 7 d | the Dev brings the README's API section in line with the routers |
| api-contract-drift | check | 24 h | compares the served OpenAPI document with `docs/openapi.json` |

A change chore runs the line with no questions, a spec and plan pre-approved by the chore lane and the recipe's own
budget; a person still reviews and merges the PR. A recipe whose PRs are closed unmerged 3 times in a row is retired.
`{scripts}` in a command is this folder's `scripts/`, copied into the checkout so it runs inside the sandbox.
Run one now: `factory recipe run NAME` (enabled or not).
