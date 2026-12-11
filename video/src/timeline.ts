// The single timeline: every caption and sound cue is pinned relative to these (30 fps).
export const XF = 8   // cross-fade frames, centred on the beat: a shot starts fading in XF/2 before its beat

// The music grid (music-beat-sync.md §1): House Vibez measured at 122.00 BPM, beat 0 at 0.069 s,
// least-squares residual ±14 ms. Shot boundaries sit on whole beats, mostly on bar lines.
export const BPM_T = 0.4918, BEAT0 = 0.069
export const beatF = (n: number) => Math.round((BEAT0 + n * BPM_T) * 30)
const span = (a: number, b: number) => ({ from: a === 0 ? 0 : beatF(a), dur: beatF(b) - (a === 0 ? 0 : beatF(a)), beat: a })

export const SHOTS = {
  intro: span(0, 8),        // mark draws, gate lamp lights, name lands, holds ≥1s
  floor: span(8, 20),       // big hit 1: the floor starts as its blueprint, the lens closes onto Verify
  gate: span(20, 32),       // slow-motion /approve: lamp on, barrier down, a person acts, it lifts
  lens: span(32, 44),       // the lens reads each station's line of stages/blueprint.yaml
  card1: span(44, 48),      // breath: a declared path
  yaml: span(48, 60),       // scroll walks a ticket through all 12 states
  console: span(60, 84),    // one run: four verifiers, Perf fails, attempt 2 passes, PR waits
  handoff: span(84, 92),    // files passed hand to hand
  gates: span(92, 100),     // three gates light amber
  loops: span(100, 108),    // three loops at three speeds
  layers: span(108, 120),   // seven layers separate
  report: span(120, 128),   // the Lead's report
  lockup: span(128, 136),   // big hit 2: name + line, held
} as const
export const FILM_FRAMES = SHOTS.lockup.from + SHOTS.lockup.dur + 12

