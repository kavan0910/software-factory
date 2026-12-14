import React from "react";
import { Audio, Sequence, staticFile } from "remotion";
import { barF, b } from "./timeline";

// Freesound CC0 previews (see public/audio/sfx/FREESOUND-CREDITS.md).
// Each cue is pinned so the sound's measured energy peak lands on its target frame:
// from = target − peak − OUT (output offset measured on this pipeline, ~1 f).
export const OUT = 1;
export const S = {
  whoosh: { f: "fs-701104.mp3", peak: 0.505 },
  swoosh: { f: "fs-745443.mp3", peak: 1.585 },
  swish: { f: "fs-878248.mp3", peak: 0.035 },
  impact: { f: "fs-671375.mp3", peak: 0.035 },
  sub: { f: "fs-428073.mp3", peak: 0.495 },
  click: { f: "fs-876010.mp3", peak: 0.015 },
  lock: { f: "fs-337865.mp3", peak: 0.125 },
  slide: { f: "fs-119494.mp3", peak: 0.855 },
  ting: { f: "fs-170237.mp3", peak: 0.005 },
  ding: { f: "fs-879783.mp3", peak: 0.005 },
};
type K = keyof typeof S;
const at = (bar: number, beat = 0, add = 0) => barF(bar) + b(beat) + add;

export const CUES: { k: K; t: number; v: number; label: string }[] = [
  { k: "whoosh", t: at(0, 0, 32), v: 0.3, label: "light sweep finds the ticket" },
  { k: "swoosh", t: at(2, 3), v: 0.28, label: "ticket lies down" },
  { k: "swish", t: at(2, 4.5), v: 0.4, label: "line of light shoots away" },
  { k: "impact", t: at(4), v: 0.32, label: "name" },
  { k: "sub", t: at(4), v: 0.2, label: "name (low end)" },
  ...[0, 1, 2, 3, 4, 5, 6].map((i) => ({ k: "click" as K, t: at(8, i, 2), v: 0.16, label: `station ${i + 1} ignites` })),
  ...[5, 6, 7].map((i) => ({ k: "click" as K, t: at(10, i, 2), v: 0.2, label: `test ${i - 4} passes` })),
  { k: "impact", t: at(12), v: 0.26, label: "verify (drop)" },
  { k: "lock", t: at(15, 4, 9), v: 0.6, label: "the sealed scenarios close" },
  { k: "whoosh", t: at(17, 0, 12), v: 0.26, label: "pull request lands" },
  { k: "ding", t: at(17, 4, 2), v: 0.3, label: "ready for review" },
  { k: "impact", t: at(20), v: 0.34, label: "It predicts." },
  { k: "slide", t: at(21, 5, 10), v: 0.5, label: "the prediction is sealed" },
  { k: "ting", t: at(23, 2, 4), v: 0.32, label: "match" },
  { k: "click", t: at(24, 4, 2), v: 0.26, label: "C0 → C1" },
  { k: "click", t: at(24, 8, 2), v: 0.26, label: "C1 → C2" },
  { k: "swish", t: at(24, 12, 2), v: 0.4, label: "corrected: back to C1" },
  { k: "sub", t: at(28), v: 0.32, label: "It learns." },
  { k: "click", t: at(29, 3, 8), v: 0.2, label: "the short score lifts" },
  { k: "ting", t: at(31, 5, 3), v: 0.28, label: "lesson docks in the next ticket" },
  { k: "ding", t: at(33, 7, 3), v: 0.3, label: "a person approves the improver PR" },
  { k: "swoosh", t: at(36), v: 0.24, label: "into the final drop" },
  { k: "impact", t: at(36), v: 0.26, label: "You decide what ships." },
  { k: "click", t: at(38, 5, 2), v: 0.45, label: "a person presses Merge" },
  { k: "impact", t: at(44), v: 0.22, label: "finale: the name" },
  { k: "sub", t: at(44), v: 0.34, label: "finale (low end)" },
];

// Detail cues (clicks, lock, chimes, swishes) sit under a dense track, so they are lifted and the music
// ducks about 4 dB around each one. Impacts and sub hits ride on the music's own downbeats and are left alone.
const DETAIL: K[] = ["click", "lock", "slide", "ting", "ding", "swish", "whoosh"];
const LIFT = 2.6;
export const level = (c: { k: K; v: number }) => (DETAIL.includes(c.k) ? Math.min(1, c.v * LIFT) : c.v);
const DUCKS = CUES.filter((c) => DETAIL.includes(c.k)).map((c) => c.t);
export const duck = (f: number) => {
  let d = 0;
  for (const t of DUCKS) {
    const x = f - t;
    const e = x < -6 || x > 18 ? 0 : x < -2 ? (x + 6) / 4 : x <= 8 ? 1 : (18 - x) / 10;
    if (e > d) d = e;
  }
  return 1 - 0.38 * d;
};

export const Sfx: React.FC = () => (
  <>
    {CUES.map((c, i) => {
      const s = S[c.k];
      const from = c.t - Math.round(s.peak * 30) - OUT;
      return (
        <Sequence key={i} name={`sfx: ${c.label}`} from={from} durationInFrames={150} layout="none">
          <Audio src={staticFile(`audio/sfx/${s.f}`)} volume={level(c)} />
        </Sequence>
      );
    })}
  </>
);
