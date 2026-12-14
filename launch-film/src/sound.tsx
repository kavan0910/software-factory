// The sound table. Every cue is pinned to a picture action, relative to its shot's start (S3: when the timeline
// moves, the cues move with it). `peak` is the measured energy-peak time of the file (audio-manifest.json), so the
// loudest moment of each sound lands on its frame: from = target − peak − OUTPUT_OFFSET (sound-design §4.6).
import { Audio, Sequence, interpolate, staticFile } from 'remotion'
import { SHOTS, FILM_FRAMES } from './timeline'

/** Output-track offset, measured on this pipeline (Remotion 4.0.484, AAC 48 kHz, mp4): 1.28f on three probes (click, switch, swing woosh) — the AAC encoder priming. */
export const OUTPUT_OFFSET = 1.28

type Cue = { at: number; file: string; peak: number; vol: number; dur?: number; fade?: number; note: string }
const s = SHOTS
const F = (sec: number) => sec * 30
export const SFX: Cue[] = [
  { at: s.open.from + 12, file: 'fs-268108', peak: F(0.015), vol: 0.22, note: 'crosshair tip lands' },
  { at: s.open.from + 30, file: 'fs-349698', peak: F(0.975), vol: 2.6, note: 'wordmark letters press in' },
  { at: s.open.from + 34, file: 'fs-423648', peak: 0, vol: 0.95, dur: 26, fade: 6, note: 'kicker types itself (decorative, 0.7f per character)' },
  { at: s.open.from + 86, file: 'fs-701104', peak: F(0.505), vol: 0.3, note: 'brand lifts away' },
  { at: s.line.from + 12, file: 'fs-349698', peak: F(0.975), vol: 2.8, note: 'the dark panel rises into place' },
  { at: s.line.from + 40, file: 'fs-337090', peak: 0, vol: 4.5, dur: 92, fade: 14, note: 'the pen draws the track (pencil on paper, under the whole stroke)' },
  { at: s.line.from + 146, file: 'fs-268108', peak: F(0.015), vol: 0.28, note: 'ticket plates settle onto their stations' },
  { at: s.line.from + 205, file: 'fs-218524', peak: F(1.905), vol: 0.3, dur: 110, fade: 30, note: 'the runner light makes its pass' },
  { at: s.gates.from + 60, file: 'fs-349698', peak: F(0.975), vol: 2.8, note: 'crane pulls back from the orange 3' },
  { at: s.t1.from + 2, file: 'fs-701104', peak: F(0.505), vol: 0.32, note: 'title card one' },
  { at: s.move.from + 20, file: 'fs-423648', peak: 0, vol: 1.9, dur: 75, fade: 6, note: 'typing the reply, 3f per character' },
  { at: s.move.from + 125, file: 'fs-215387', peak: F(0.105), vol: 1.9, note: 'click on Post reply (pinned by the press transient at 0.105s)' },
  { at: s.route.from + 50, file: 'fs-701104', peak: F(0.505), vol: 0.42, note: 'travel along the route, the sprint' },
  { at: s.route.from + 90, file: 'fs-728515', peak: F(0.025), vol: 0.22, note: 'brake on today\'s station' },
  { at: s.t2.from + 2, file: 'fs-701104', peak: F(0.505), vol: 0.32, note: 'title card two' },
  { at: s.agents.from + 14, file: 'fs-349698', peak: F(0.975), vol: 2.4, note: 'agent rows drop into the table' },
  { at: s.spend.from + 39, file: 'fs-389590', peak: F(0.095), vol: 1.2, note: 'crash push onto Spend per day' },
  { at: s.spend.from + 42, file: 'fs-728515', peak: F(0.025), vol: 0.42, note: 'hard stop' },
  { at: s.scorers.from + 55, file: 'fs-268108', peak: F(0.015), vol: 0.6, note: 'brackets lock on fail cell 1' },
  { at: s.scorers.from + 74, file: 'fs-268108', peak: F(0.015), vol: 0.48, note: 'fail cell 2' },
  { at: s.scorers.from + 92, file: 'fs-268108', peak: F(0.015), vol: 0.38, note: 'fail cell 3' },
  { at: s.night.from + 20, file: 'fs-348224', peak: F(0.015), vol: 0.8, note: 'the theme toggle is pressed' },
  { at: s.night.from + 52, file: 'fs-349698', peak: F(0.975), vol: 3.0, note: 'the edge sweeps Day into Night' },
  { at: s.outro.from + 42, file: 'fs-859482', peak: F(2.285), vol: 0.5, note: 'riser into the name' },
  { at: s.outro.from + 44, file: 'fs-856174', peak: F(1.035), vol: 0.4, note: 'the name lands' },
]

/** The bed dips ~8 dB (×0.4) under each cue so the effects carry the picture; the outro's own riser and drop excepted. */
const WINDOWS = SFX.filter((c) => !c.file.startsWith('fs-85')).map((c) => {
  const from = c.at - c.peak - OUTPUT_OFFSET
  return [from - 4, from + Math.min(c.dur ?? 40, 90)] as const
})
function duck(f: number) {
  let g = 1
  for (const [a, b] of WINDOWS) {
    const k = f < a || f > b + 10 ? 0 : f < a + 4 ? (f - a) / 4 : f <= b ? 1 : 1 - (f - b) / 10
    g = Math.min(g, 1 - 0.6 * k)
  }
  return g
}

export const Sound: React.FC<{ bgm: boolean }> = ({ bgm }) => (
  <>
    {bgm && (
      <Audio src={staticFile('audio/bgm/bgm-tech-house.mp3')}
        volume={(f) => 0.18 * duck(f) * interpolate(f, [0, 24, s.outro.from + 92, s.outro.from + 140], [0, 1, 1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' })} />
    )}
    {SFX.map((c, i) => {
      const from = Math.max(0, Math.round(c.at - c.peak - OUTPUT_OFFSET))
      const dur = c.dur ?? FILM_FRAMES - from
      return (
        <Sequence key={i} from={from} durationInFrames={dur} name={`sfx: ${c.note}`}>
          <Audio src={staticFile(`audio/sfx/${c.file}.mp3`)}
            volume={(f) => c.vol * (c.fade && c.dur ? interpolate(f, [0, 4, c.dur - c.fade, c.dur], [0, 1, 1, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' }) : 1)} />
        </Sequence>
      )
    })}
  </>
)
