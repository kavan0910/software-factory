# Software Factory

A ticket-to-pull-request factory: Jira tickets go in, specialist agents work along a declared blueprint, and reviewed pull requests come out. People own every gate (the creator approves the spec, a reviewer merges the PR), and the factory learns from every run.

## What is here

| Path | What it is |
|---|---|
| `docs/SETUP.md` | **Start here:** set up and run the factory on a new machine, day-to-day use, optional lanes, moving it between machines. |
| `docs/software-factory-plan.html` | The POC plan (Rounds 1–6, 12 phases, decision log). Open it in a browser. |
| `docs/software-factory-competitive.html` | Competitive review and the gaps adopted into Round 6. |
| `docs/software-factory-grill.html` | The original grilling session that shaped the plan. |
| `docs/history/` | Earlier versions of the plan and the competitive review. |
| `site/` | The landing page (Vite, React 18, TypeScript, three.js, GSAP). |
| `video/` | The demo film (Remotion). Rendered cuts are in `video/out/`. |
| `skills/agent-ready/` | A Claude Code skill that indexes a repo for agents (TOON index under `.factory/index/`). |
| `factory/` | The factory engine (Python 3.12): factory-as-code definition, blueprint engine, tracker, harness, clarify loop, trust gate, sandbox. All phases built (0–11); see `factory/README.md`, and `docs/SETUP.md` to run it. The pilot app lives in the private `kavan0910/pilot-tasktracker` repo. |

## Landing page

```bash
cd site
npm install
npm run dev        # or: npm run build && npm run preview
```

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
