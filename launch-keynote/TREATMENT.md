# Software Factory: launch film treatment

Made from scratch. Nothing is reused from the earlier console film: no screenshots, no shots, no music and no copy.

## The idea

Most AI coding tools help you write code faster. Software Factory takes the ticket and runs the whole process
itself: questions, spec, plan, a tests-first build, verification, the pull request, and the release. A person
approves and merges. Then it does two things nothing else does:

1. **It predicts.** Before it asks you anything, it writes down what it thinks you will say, and seals it.
   When you answer, it scores itself. The more it is right about you, the less it asks:
   - **C0:** up to 5 questions.
   - **C1:** only blocking questions, at most 2. Reached at a hit rate of at least 80% over 8 tickets.
   - **C2:** no questions. It states its assumptions and cites where each came from. Reached at 90% or more,
     after 3 clean tickets.
   - Corrected once, it steps back down.
2. **It learns.** Eight scorers grade every run. Each merge writes lessons that reach the next ticket. Failing
   scores become pull requests to the factory's own playbook, and a person approves those too.

**One sentence:** *You write the ticket. It does the work, learns how you think, and gets better every run.
You decide what ships.*

All claims come from the product (`factory/README.md`, `src/swfactory/clarify.py`, `lessons.py`,
`improver.py`). The example ticket "Export a project's tasks as CSV" is the product's own demo ticket, with
creator alice.

## The language: an Apple launch film

- **Void.** True black. Objects are lit, not drawn: rim light, a specular sweep across glass, a soft reflection
  below. Colour lives on the object; the space stays empty.
- **Type.** One idea per frame. Geist 600 at 150–230 px, tracking −0.05em, white. Words rise out of a blur on
  the beat. Hero words carry a gradient: warm orange to rose for "you", silver for the machine. Supporting lines
  use Geist 400 at 44 px in Apple grey (#86868b).
- **Objects.** Glass cards (frosted, a 1px lit edge and an inner highlight) floating in 3D space; a line of light
  through the dark; small luminous stations.
- **Camera.** Slow dollies and orbits, never shaky. Cuts are invisible: match cuts, and passes through an object
  into the next scene.
- **Music.** "Cat Walk" (Arulo, Mixkit free licence), 130 BPM, edited at an 8-bar phrase so the film lands at
  about 78 s:
  - The quiet intro carries the cold open.
  - The name hits where the beat enters.
  - The big drop is the pull request.
  - The breakdown carries "It learns".
  - The final drop carries the name.
- **Rhythm.** Every cut and every type hit falls on the beat grid (beat = 13.846 f, bar = 55.385 f).
- **Colour meaning.** Orange is the person. It appears only where a person acts. White is the machine. Green
  means a check passed.

## As built

The shot list below is the first plan. The final cut is in `src/timeline.ts` (the single source of timing), at 51 bars,
94.6 s. Music edit: source bars 4–32, then 40–63, joined on the 8-bar phrase with a 0.1 s crossfade
(`public/audio/music/cat-walk-edit.mp3`). The track's own ending closes the film.

| Bars | Scene | Music |
|---|---|---|
| 0–4 | Ticket, then "You write it. Then you step back." | quiet intro |
| 4–12 | Name, team, the line, tests first | the beat enters |
| 12–20 | Five checks, sealed scenarios, the pull request | first drop; dip to black on the music's break |
| 20–28 | It predicts: the seal, the match, confidence C0 → C1 → C2, corrected back to C1 | second drop |
| 28–36 | It learns: eight scorers, a lesson served to the next ticket, an improver pull request a person approves | breakdown |
| 36–44 | You decide what ships; people merge; recap: Builds, Verifies, Predicts, Learns | final drop |
| 44–51 | The name, held while the track ends | outro |

## Shot list: first plan (film bars at 130 BPM; 1 bar = 1.846 s)

| Bars | Scene | Picture | Words |
|---|---|---|---|
| 0–2 | Cold open | Black. A sweep of light finds a glass ticket card floating in the void, slowly turning. | "It starts with a ticket." |
| 2–4 | Step back | The card tilts away. A line of light shoots from it into the distance. | "You write it. Then you step back." |
| 4–5 | **Name** (beat enters) | The light resolves into the mark; the name presses in. | **Software Factory** / "From ticket to pull request. On its own." |
| 5–7 | The team | Ten glass role tiles fly in and settle into a constellation: PM, TPM, Lead, Dev, QA, E2E, Perf, Security, Scorer, Improver. | "A whole team of agents." |
| 7–11 | The line | A 3D line of light runs to the horizon. Stations ignite on the beat as the camera travels: Questions → Spec → Plan → Build → Verify → Report → Pull request. | "Every step. Automated." |
| 11–12 | Build | A glass terminal: tests are written first, then code; tests turn green. | "Tests first. In a sandbox." |
| 12–15 | **Verify** (drop) | Five rings lock around the change, one per beat: Suites, End-to-end, Performance, QA, Security. A sealed vault closes. Then a pull request card lands: "Ready for review". | "Checked five ways." / "Plus tests it never sees." |
| 16–17 | Act II title | A silver word slams in. | **It predicts.** |
| 17–19 | The seal | A question card ("Which users should be able to export?"). Beside it, a capsule holds its predicted answer and confidence, then seals shut with a hash. | "Before it asks, it predicts your answer. And seals it." |
| 19–20 | The check | Your reply arrives. The seal opens: a match. | "Then it checks itself." |
| 20–23 | Confidence | A ring fills to 80%, then 90%. The questions count down, each landing on a downbeat: 5 → 2 → 0. | "The more it knows you, the less it asks." |
| 23–24 | Humble | The count steps back up to 2. | "Corrected once? It asks again." |
| 24–25 | Act III title (breakdown) | | **It learns.** |
| 25–28 | Graded | Eight gauges circle a finished run and fill. One falls short and glows red. | "Every run, graded eight ways." |
| 28–30 | Lessons | A lesson lifts off the merged run and drifts into the next ticket. | "Lessons from every merge reach the next ticket." |
| 30–32 | Self-improving | The red score turns into a pull request against the factory itself. A person approves it. | "When it falls short, it improves its own playbook." |
| 32–34 | You | The line returns with three orange gates: approve the spec, approve the plan, merge. | "You decide what ships." |
| 34–36 | The window | A floating display rises into view and shows the live line. | "The factory never merges. People do." |
| 36–39 | Recap (the build) | One word per bar, each on its own micro-scene: Builds. Verifies. Predicts. Learns. | |
| 39–42 | **Finale** (final drop) | The mark and the name. | **Software Factory** / "Write the ticket. Review the pull request." / `factory console` |
| 42+ | Tail | The music rings out on the name. | |
