// The single timeline (30 fps). Shots, captions, SFX and the workbench manifest all derive from SHOTS.
// Storyboard: LAUNCH-STORYBOARD.md (written by Fable 5.2, stages 2–3).
export const FPS = 30

const ORDER = [
  ['open', 90],      // S1 brand-ink-open
  ['line', 270],     // S2 draw-svg-trace on the real track + runner light (the signature)
  ['gates', 150],    // S3 crane-rise-reveal from the orange 3
  ['t1', 75],        // T1 paper-title-card (≥30f still after the last word lands, R1)
  ['move', 165],     // S4 type-and-filter on "Your move"
  ['route', 135],    // S5 timeline-travel along the route strip
  ['t2', 75],        // T2 paper-title-card
  ['agents', 150],   // S6 row-embed into the agents table (15f rest after the rows, 30f+ hold on the record)
  ['spend', 135],    // S7 crash-zoom-punch onto Spend per day
  ['scorers', 140],  // S8 scanline-annotate-focus on the matrix
  ['night', 135],    // S9 theme-switch-moves A
  ['outro', 180],    // S10 outro-group-photo-launch
] as const

export type ShotId = (typeof ORDER)[number][0]
export const SHOTS = {} as Record<ShotId, { from: number; dur: number }>
let at = 0
for (const [id, dur] of ORDER) { SHOTS[id] = { from: at, dur }; at += dur }
export const FILM_FRAMES = at // 1628

/** Frames each shot overlaps its neighbour for a dissolve (taken from the next shot's budget). */
export const XF = 8

/** Narration captions, pinned relative to their shot (local frame `at`), running to the shot's end. */
export const CAPTION_LINES: { shot: ShotId; at: number; text: string; bottom?: number }[] = [
  { shot: 'line', at: 150, text: 'Watch every ticket move down the line.', bottom: 34 },
  { shot: 'gates', at: 70, text: 'Orange marks the only places a person is needed.' },
  { shot: 'move', at: 36, text: 'Answer right there. It writes the spec from your reply.' },
  { shot: 'route', at: 61, text: 'Each ticket shows its route, station by station.' },
  { shot: 'agents', at: 42, text: 'Every agent call keeps its input and output.' },
  { shot: 'spend', at: 52, text: 'What the factory spent, day by day.' },
  { shot: 'scorers', at: 77, text: 'Eight scorers grade every run.' },
  { shot: 'night', at: 92, text: 'Day or night, it reads the same.' },
]
export const CAPTIONS = CAPTION_LINES.map((c) => ({ ...c, from: SHOTS[c.shot].from + c.at, dur: SHOTS[c.shot].dur - c.at }))

/** Title cards: `*word*` marks the one accent word. */
export const TITLE_CARDS = {
  t1: { text: 'When it waits, the move is *yours.*', accent: 'orange' as const },
  t2: { text: 'Every agent call keeps a *receipt.*', accent: 'ink' as const },
}
