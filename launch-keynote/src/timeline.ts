// The beat grid. Every cut and every type hit is written in bars and beats.
// "Cat Walk" fitted grid: 129.99 BPM, first downbeat at 0.708 s (residual ±9 ms).
export const FPS = 30;
export const BPM = 129.99;
export const BEAT = (60 / BPM) * FPS; // 13.847 f
export const BAR = BEAT * 4; // 55.39 f
export const T0 = 0.708; // s, source bar 0 downbeat

/** Absolute film frame of film bar n (float bars allowed), rounded once. */
export const barF = (n: number) => Math.round(n * BAR);
/** Local beat → frame, inside a scene. */
export const b = (n: number) => Math.round(n * BEAT);

// Music edit: film bars 0–28 = source bars 4–32; film bars 28– = source bars 40–63 (natural ending).
export const SPLICE_BAR = 28;
export const srcSec = (srcBar: number) => T0 + (srcBar * BAR) / FPS;

export type SceneDef = { id: string; from: number; to: number };
// [film bar from, film bar to)
export const SCENES: SceneDef[] = [
  { id: "ColdOpen", from: 0, to: 2 },
  { id: "StepBack", from: 2, to: 4 },
  { id: "Name", from: 4, to: 6 },
  { id: "Team", from: 6, to: 8 },
  { id: "Line", from: 8, to: 10 },
  { id: "Build", from: 10, to: 12 },
  { id: "Verify", from: 12, to: 15 },
  { id: "Sealed", from: 15, to: 17 },
  { id: "PullRequest", from: 17, to: 20 },
  { id: "Predicts", from: 20, to: 21 },
  { id: "Seal", from: 21, to: 23 },
  { id: "Check", from: 23, to: 24 },
  { id: "Confidence", from: 24, to: 28 },
  { id: "Learns", from: 28, to: 29 },
  { id: "Graded", from: 29, to: 31 },
  { id: "Lessons", from: 31, to: 33 },
  { id: "Improves", from: 33, to: 36 },
  { id: "YouDecide", from: 36, to: 38 },
  { id: "People", from: 38, to: 40 },
  { id: "Recap", from: 40, to: 44 },
  { id: "Finale", from: 44, to: 51 },
];
export const TOTAL = barF(51) + 12;
