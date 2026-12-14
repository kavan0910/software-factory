# Launch film: design spec (autonomous free creation)

## 0. Product brief

**Product.** Software Factory: a line of AI agents that takes a ticket from the tracker to a reviewed pull request.
Along the way it asks the creator neutral questions, writes a spec, plans, builds tests-first in a sandbox,
verifies, and opens a draft PR with a report. **People approve at gates. The factory never merges.**

**What is launching.** The redesigned console: the operator's window onto the line.

**Audience.** Engineering leads and developers who might run the factory, watching on social media or on the
product's site. They are sceptical of "AI does it all" claims. They respond to control, receipts and restraint.

**One idea to leave behind.** *You can see every ticket on the line, and the only thing that needs you is lit orange.*

**Core claims (all true in the product; nothing invented):**
1. **The line.** Every ticket rides a blueprint you can read (`stages/blueprint.yaml`), and you watch it move.
2. **A person acts at the gates.** Orange marks the only places a person is needed. The headline counts them:
   "3 tickets wait on a person". There is one button: Answer.
3. **Your move.** A waiting run says exactly what to do (answer, approve the spec or plan, approve the mission).
   You reply right there.
4. **Receipts.** Every agent call has its input, output, prompt and transcript. Every ticket shows what it cost.
5. **It is measured.** Eight scorers grade every run. The dashboard shows spend per day and cycle time.
6. **The factory never merges.** Merged by people.

**Must-show surfaces:**
- The line (map with tickets, the orange gates, the runner light)
- A run's "Your move"
- The route strip
- The agents' records
- Scorers
- Dashboard spend
- Day and Night themes, one beat each

**Data.** The seeded demo instance: 7 fictional tickets (FACT-1 to FACT-7) on a demo pilot app, creator "alice",
and costs in cents. It is a scratch copy with no customer data, keys or live systems. The tracker, local git host
and file paths are demo-only. No real file path is shown (the PR link's local path is never framed). It is safe to show.

## Requirement → execution decisions

| Requirement | Decision |
|---|---|
| "A nice launch video" | 16:9 1920×1080 at 30 fps, about 45–55 s. English. Made for social and the site hero. |
| Show the new design | Every product frame is a real 2x capture of the redesigned console. No mocked UI except the title type. |
| Credibility over hype | No hype words, no "AI-powered". Lines are taken from the product's own voice. |
| Music | No BGM was given. Pick a calm, modern bed from the library; deliver with-BGM and SFX-only versions. |
| Fable | Fable 5.2 drafts the storyboard and copy (stages 2–3) and does the independent final review (stage 7). |

## 1. Visual direction

There is a strict design system, so the styleframe is skipped (the pipeline allows this). Every token comes from
`factory/console-web/src/styles.css`.

- **Paper** `#f7f7f6`, surface `#ffffff`, raised `#f2f1ef`; **ink** `#0b0b0a`; text-2 `#4c4945`; muted `#69655f`;
  hairline `rgba(11,11,10,.09)`.
- **Stage** (the dark panel) `#121211` / `#1b1b19`; stage ink `#efede9`; stage muted `#a29e97`.
- **Orange** `#e8601a` (a person acts). It is the only colour. Text in orange uses `#9e3c07` on paper.
- **Type.** Geist (400 display, tracking -0.042em, line-height 1.02) for words. Geist Mono 400/500 for labels,
  keys and figures. Sentence case. No all-caps eyebrows.
- **Shape.** 12px card radius, 6px tags, 1px hairlines, soft shadows. Richness is spent only on the stage panel
  (grain plus soft light).
- **Motion personality.** The "professional trust" preset: about 21 frames, bezier(0,0,0.2,1), no overshoot (1.0),
  no squash. The console's own curve is cubic-bezier(.22,1,.36,1). Moves are calm and deliberate, and holds are
  generous. The only "live" ambient motion is the runner light travelling the line.
- **Light.** No glows or sparkle storms. At most one soft highlight per shot, from the product's own world (the
  runner light, the breathing orange halo).

## Production record

**Data freeze.** A live runner on the original demo instance later timed FACT-7 and FACT-6 out to "blocked". The
capture pins both to the gate states they held when the storyboard was written (`scripts/capture.py`, `PIN`).
Nothing else is altered. Every product frame is a real 2x/4x capture of the redesigned console.

**Changes after the independent final review (Fable 5.2):**
- Remix:
  - The music bed ducks about 8 dB under every cue.
  - Quiet sources got gain (slow swoosh ×2.4–3.0, pencil ×4.5, click ×1.9, keyboard ×1.9).
  - Each cue was measured above the bed on the render: click +13 dB, ticks +16 dB, typing +4.6 dB, pen +5.9 dB.
- Re-pinned:
  - The scorer ticks now sit on the frames where the brackets lock.
  - The click is pinned by its press transient (0.105 s), not its release.
  - Kicker keyboard added under the opening.
- Holds:
  - The title cards lengthened 54 → 75 f (each now holds ≥30 f after the last word).
  - The agents shot lengthened 120 → 150 f (a 15 f rest after the rows, then a 38 f hold on the record).
  - New length: 1700 f = 56.7 s.
- Captions kept true to what is on screen:
  - S6 now reads "Every agent call keeps its input and output." Prompt and transcript are not framed.
  - S7 now reads "What the factory spent, day by day." The storyboard line said "per ticket", but the chart is per day.
- Framing:
  - S4 is cropped clear of the run-list sliver.
  - The S9 close-up is recentred.
  - The thin cutout strips in S10 are dimmed to texture (Q11).
  - S8 → S9 is now a hard cut.
- Product fix found by the review: the agent record's JSON blocks overflowed the run detail card in the console.
  It is fixed in `factory/console-web/src/pages/Runs.tsx`, the bundle is rebuilt, and the page is recaptured.

**Deviations, kept on purpose:**
- No soft tone at 1548: a tone there reads as a notification, so the tagline lands on the drop's tail.
- The riser starts at 1420 so its peak meets the name at 1490.
- The S3 stage header is soft at 2.6× (Q2): only the lead stat has a 4x cutout, and the header passes in under a second.

**Measured:**
- Output offset is 1.28 f (AAC priming), consistent on three probes.
- Peak mix −0.2 dBFS, mean −23.9 dB (with music) and −25.5 dB (effects only).
- Workbench parity is pixel-identical on 11 of 12 frames. The 12th, the blurred backplate at 1615, differs by ≤4/255.
