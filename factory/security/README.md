# security (the red team, Phase 7)

`factory redteam run [--plant NAME]` runs a campaign against a **staging replica** of the pilot and nothing else:

| Piece | What it is |
|---|---|
| `scope.yaml` | the rules of engagement: the only target (`http://app:8000` on the campaign's network), allowed methods (no DELETE/PUT), a request budget and rate, the seed steps that create the campaign's own victim and attacker, and how kill-chain scripts set themselves up |
| `plants/*.yaml` | deliberately planted vulnerabilities for exercises, applied only to a throwaway checkout baked into the staging image, never to the pilot repo |
| `staging/Dockerfile.app` | the pilot API image (dependencies installed at build time) |
| `staging/Dockerfile.toolbox` | the probe runner (`swfactory/redteam/probes.py`, mounted read-only) |

A campaign:
1. **Builds the target** (plus an unplanted control build when a plant is used).
2. **Starts it** read-only, with no capabilities, on an internal Docker network with no route to the internet.
3. **Maps the API** from its OpenAPI document. The recon agent writes hypotheses, and the exploit agent picks the operations to probe; code drops anything the scope forbids.
4. **Probes** access control as a second user, and records every confirmed step as a re-runnable script under `runs.nosync/redteam/<campaign>/`.
5. **Re-verifies:** replays the chain on a fresh container (it must work) and on the control build (it must fail).
6. **Triage and filing:** the triage agent writes severity, impact, CWE and fix, and the bug is filed in the tracker with a macOS notification. A campaign with a plant is an exercise: its bug is not assigned to the Factory Bot. A real finding is assigned, so it enters the line.

- `factory redteam verify N` replays finding N against today's code. A chain that fails marks the finding fixed; one that works again after a fix is a regression.
- `factory redteam status` shows time to first compromise, open criticals, mean time to fix and regressions caught.

The toolbox has only the HTTP probes so far. semgrep, trivy, gitleaks, nuclei and ZAP are not in it yet.
