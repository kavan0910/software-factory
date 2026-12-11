// SFX cue table (sound-design.md): one row per on-screen action, pinned relative to SHOTS.
// `peak` = frames from the sample's start to its loudest point (measured with librosa), so the
// loudest moment lands on the action. All sounds are CC0 from Freesound (see public/audio/sfx/).
import { SHOTS } from './timeline'

export type Cue = { from: number; src: string; volume: number; dur?: number; note: string }
const S = (shot: keyof typeof SHOTS, at: number) => SHOTS[shot].from + at

const IMPACT = { src: 'audio/sfx/fs-755054.mp3', peak: 6, dur: 54 }     // cinematic impact
const RISER = { src: 'audio/sfx/fs-685256.mp3', peak: 82, dur: 95 }     // riser, peaks at 2.74 s
const WHOOSH = { src: 'audio/sfx/fs-511593.mp3', peak: 17, dur: 20 }    // short whoosh
const PASSBY = { src: 'audio/sfx/fs-877978.mp3', peak: 9, dur: 40 }     // pass-by whoosh
const RELAY = { src: 'audio/sfx/fs-674028.mp3', peak: 0, dur: 6 }       // relay click: a lamp switches on
const SWITCH = { src: 'audio/sfx/fs-842480.mp3', peak: 0, dur: 10 }     // switch click: a check passes
const SERVO = { src: 'audio/sfx/fs-875419.mp3', peak: 20, dur: 33 }     // servo arm: the barrier lifts
const CLUNK_LO = { src: 'audio/sfx/fs-94130.mp3', peak: 3, dur: 10 }    // light clunk: a check fails
const CLUNK = { src: 'audio/sfx/fs-94129.mp3', peak: 7, dur: 12 }       // light clunk: gate lamps
const CHIME = { src: 'audio/sfx/fs-879797.mp3', peak: 6, dur: 72 }      // shine chime: the final tail

const at = (s: { src: string; peak: number; dur: number }, frame: number, volume: number, note: string): Cue =>
  ({ from: frame - s.peak, src: s.src, volume: s === IMPACT ? volume : Math.min(1, volume * 1.3), dur: s.dur, note })

// the console's verifier events, measured from the recording (clip frames minus startFrom 36)
const RUN = [125, 142, 176, 215, 227, 240, 252, 265].map(f => S('console', f))

export const SFX: Cue[] = [
  at(WHOOSH, S('intro', 20), 0.7, 'the mark strokes in'),
  at(RELAY, S('intro', 42), 1.0, 'the gate lamp in the mark lights'),
  at(RISER, S('floor', 0), 0.55, 'build into the floor reveal'),
  at(IMPACT, S('floor', 0), 0.38, 'big hit 1: the floor appears as its blueprint (beat 8)'),
  at(PASSBY, S('floor', 44), 0.32, 'the lens closes onto Verify'),
  at(RELAY, S('gate', 58), 1.0, '/approve lamp turns amber: a person acts'),
  at(SERVO, S('gate', 146), 0.45, 'the barrier lifts after approval'),
  at(WHOOSH, S('lens', 0), 0.6, 'cut to the lens'),
  at(PASSBY, S('card1', 0), 0.4, 'breath card'),
  at(WHOOSH, S('yaml', 0), 0.55, 'cut to the yaml walk'),
  at(SWITCH, RUN[0], 0.55, 'QA passes'),
  at(RELAY, RUN[1], 0.8, 'Security passes'),
  at(CLUNK_LO, RUN[2], 1.0, 'Perf fails: only its evidence goes back'),
  at(SWITCH, RUN[4], 0.5, 'attempt 2: QA passes'),
  at(RELAY, RUN[5], 0.7, 'attempt 2: Security passes'),
  at(SWITCH, RUN[6], 0.42, 'attempt 2: E2E passes'),
  at(RELAY, RUN[7], 0.9, 'attempt 2: Perf passes, 4 of 4'),
  at(PASSBY, S('handoff', 0), 0.36, 'cut to the handoffs'),
  at(CLUNK, S('gates', 7), 0.45, 'the gate lamps light'),
  at(RELAY, S('gates', 11), 0.8, 'third gate lamp'),
  at(WHOOSH, S('loops', 0), 0.5, 'cut to the loops'),
  at(PASSBY, S('layers', 0), 0.36, 'cut to the layers'),
  at(SERVO, S('layers', 30), 0.3, 'the plates separate'),
  at(WHOOSH, S('report', 0), 0.55, 'the report arrives'),
  at(SWITCH, S('report', 22), 0.4, 'first report row'),
  at(SWITCH, S('report', 49), 0.32, 'last report row'),
  at(RELAY, S('report', 98), 0.9, 'waiting on a reviewer: amber'),
  at(RISER, S('lockup', 0), 0.5, 'build into the name'),
  at(IMPACT, S('lockup', 0), 0.45, 'big hit 2: the name lands (beat 128)'),
  at(CHIME, S('lockup', 10), 0.4, 'the name settles'),
]
