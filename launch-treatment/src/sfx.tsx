import React from "react";
import { Audio, Sequence, staticFile } from "remotion";
import { barF, b } from "./timeline";

// Freesound CC0 previews (public/audio/sfx/FREESOUND-CREDITS.md). Each cue is pinned so the sound's measured
// energy peak lands on its target frame: from = target − peak − OUT.
export const OUT = 1;
export const S = {
  pulse: { f: "fs-877805.mp3", peak: 0.315 },
  tick: { f: "fs-528561.mp3", peak: 0.005 },
  confirm: { f: "fs-851556.mp3", peak: 0.045 },
  lock: { f: "fs-337865.mp3", peak: 0.125 },
  chime: { f: "fs-879787.mp3", peak: 0.205 },
  paper: { f: "fs-464302.mp3", peak: 1.135 },
  door: { f: "fs-619695.mp3", peak: 0.395 },
  low: { f: "fs-536551.mp3", peak: 0.005 },
  thud: { f: "fs-879272.mp3", peak: 0.015 },
  rewind: { f: "fs-700527.mp3", peak: 1.205 },
  chord: { f: "fs-488797.mp3", peak: 0.085 },
  room: { f: "fs-108400.mp3", peak: 0 },
};
type Key = keyof typeof S;
const at = (bar: number, beat = 0, add = 0) => barF(bar) + b(beat) + add;

export const CUES: { k: Key; t: number; v: number; label: string }[] = [
  ...[0, 1, 2].map((i) => ({ k: "pulse" as Key, t: at(i * 1.25), v: 0.7, label: `cold open: low pulse ${i + 1}` })),
  { k: "tick", t: at(1.5, 1.5, 2), v: 0.6, label: "assigned to factory-bot" },
  ...[1, 2, 3].map((i) => ({ k: "tick" as Key, t: at(7, i, 1), v: 0.55, label: `question ${i}` })),
  { k: "lock", t: at(9, 3.2, 10), v: 0.7, label: "the sealed guess slides in" },
  { k: "chime", t: at(12, 4.2, 2), v: 0.55, label: "/approve: the station turns green" },
  ...[0, 1, 2, 3, 4].map((i) => ({ k: "paper" as Key, t: at(14, 0.5 + 2 * i, 14), v: 0.32, label: `hands on a file ${i + 1}` })),
  { k: "door", t: at(22, 3), v: 0.75, label: "the sealed room closes" },
  ...[0, 1, 2, 3].map((i) => ({ k: "confirm" as Key, t: at(25, 1 + 1.5 * i, 3), v: 0.5, label: `verify row ${i + 1} passes` })),
  { k: "low", t: at(27, 0, 10), v: 0.8, label: "the sealed scenario fails (silence)" },
  { k: "tick", t: at(32, 4, 0), v: 0.85, label: "a person clicks Merge" },
  { k: "thud", t: at(34, 4), v: 0.55, label: "canary over budget: rollback" },
  { k: "room", t: at(37), v: 1, label: "room tone under One more thing" },
  { k: "tick", t: at(37, 1, 0), v: 0.45, label: "One more thing" },
  { k: "rewind", t: at(44, 2, 6), v: 0.45, label: "corrected: back to C1" },
  { k: "paper", t: at(46, 5, 0), v: 0.35, label: "the lesson reaches the next ticket" },
  { k: "chime", t: at(48, 11, 4), v: 0.5, label: "a person merges the improver PR" },
  { k: "chord", t: at(55), v: 0.75, label: "final chord" },
];

// a breath of silence after the merge click
export const duck = (f: number) => {
  const a = at(32, 4.3), z = at(32, 6.5);
  if (f < a - 4 || f > z + 10) return 1;
  if (f < a) return 1 - 0.7 * ((f - (a - 4)) / 4);
  if (f <= z) return 0.3;
  return 0.3 + 0.7 * ((f - z) / 10);
};

export const Sfx: React.FC = () => (
  <>
    {CUES.map((c, i) => {
      const s = S[c.k];
      const from = Math.max(0, c.t - Math.round(s.peak * 30) - OUT);
      return (
        <Sequence key={i} name={`sfx: ${c.label}`} from={from} durationInFrames={150} layout="none">
          <Audio src={staticFile(`audio/sfx/${s.f}`)} volume={c.v} />
        </Sequence>
      );
    })}
  </>
);
