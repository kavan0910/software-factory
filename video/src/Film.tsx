import { AbsoluteFill, Audio, Sequence, staticFile, useCurrentFrame } from 'remotion'
import { T, ramp, useFonts } from './look'
import { Caption, Footage, HeroLine, Intro, Lockup, Report, TitleCard } from './parts'
import { SFX } from './sound'

// ---------------------------------------------------------------- the single timeline
// Every caption and sound cue is pinned relative to these. 30 fps.
// Energy: quiet mark → the floor materialises (signature) → feature beats with a breath card →
// the Lead's report → the name lands and holds.
import { XF, SHOTS, FILM_FRAMES } from './timeline'
export { FILM_FRAMES }

export const CAPTIONS: { shot: keyof typeof SHOTS; at: number; dur: number; text: string; tone?: 'plan' | 'gate' | 'pass'; sub?: string }[] = [
  { shot: 'floor', at: 18, dur: 70, text: 'Every ticket rides a declared path.', sub: 'stages/blueprint.yaml' },
  { shot: 'gate', at: 14, dur: 150, text: 'Amber means a person acts. No code before /approve.', tone: 'gate' },
  { shot: 'lens', at: 16, dur: 150, text: 'Look closer: each station is a line in the blueprint.', sub: 'the plan and the machine are the same file' },
  { shot: 'console', at: 30, dur: 150, text: 'Four verifiers run at once.', sub: 'QA · E2E · Perf · Security' },
  { shot: 'console', at: 190, dur: 150, text: 'A failure gets back only its evidence, then tries again.', tone: 'pass' },
  { shot: 'handoff', at: 10, dur: 100, text: 'Every handoff is a file you can read, score or replay.' },
  { shot: 'gates', at: 10, dur: 100, text: 'Three gates. Each one owned by a person.', tone: 'gate' },
  { shot: 'loops', at: 10, dur: 100, text: 'It learns in minutes, hours and days.' },
  { shot: 'layers', at: 20, dur: 150, text: 'Seven layers, one repository. Change the repo, change the factory.' },
]

function Shot({ id, children }: { id: keyof typeof SHOTS; children: React.ReactNode }) {
  const s = SHOTS[id]
  return (
    <Sequence from={Math.max(0, s.from - XF / 2)} durationInFrames={s.dur + XF} name={id}>
      <FadeIn>{children}</FadeIn>
    </Sequence>
  )
}
function FadeIn({ children }: { children: React.ReactNode }) {
  const f = useCurrentFrame()
  return <AbsoluteFill style={{ opacity: ramp(f, 0, XF, 0, 1) }}>{children}</AbsoluteFill>
}

export const Film: React.FC<{ bgm: boolean }> = ({ bgm }) => {
  useFonts()
  return (
    <AbsoluteFill style={{ background: T.bg }}>
      <Shot id="intro"><Intro dur={SHOTS.intro.dur + XF} /></Shot>

      <Shot id="floor">
        <Footage src="clips/s2-materialise.mp4" startFrom={0} keys={[{ f: 0, x: 980, y: 380, z: 1.32 }, { f: 177, x: 1000, y: 386, z: 1.46 }]} />
        <Sequence from={92}><HeroLine start={0} /></Sequence>
      </Shot>

      <Shot id="gate">
        <Footage src="clips/s4-gate.mp4" startFrom={118} keys={[{ f: 0, x: 700, y: 390, z: 1.7 }, { f: 177, x: 780, y: 395, z: 2.05 }]} />
      </Shot>

      <Shot id="lens">
        <Footage src="clips/s5-lens.mp4" startFrom={20} keys={[{ f: 0, x: 760, y: 386, z: 1.45 }, { f: 177, x: 1150, y: 386, z: 1.55 }]} />
      </Shot>

      <Shot id="card1"><TitleCard text="A declared path," accent="not a conversation." dur={SHOTS.card1.dur + XF} /></Shot>

      <Shot id="yaml">
        <Footage src="clips/s7-yaml.mp4" startFrom={15} keys={[{ f: 0, x: 960, y: 560, z: 1.04 }, { f: 180, x: 990, y: 560, z: 1.1 }]} />
      </Shot>

      <Shot id="console">
        <Footage src="clips/s8-console.mp4" startFrom={36} keys={[{ f: 0, x: 1360, y: 588, z: 1.62 }, { f: 354, x: 1380, y: 582, z: 1.74 }]} />
      </Shot>

      <Shot id="handoff">
        <Footage src="clips/s9-handoff.mp4" startFrom={18} keys={[{ f: 0, x: 960, y: 540, z: 1.0 }, { f: 118, x: 960, y: 520, z: 1.07 }]} />
      </Shot>

      <Shot id="gates">
        <Footage src="clips/s10-gates.mp4" startFrom={6} keys={[{ f: 0, x: 960, y: 580, z: 1.04 }, { f: 118, x: 960, y: 600, z: 1.12 }]} />
      </Shot>

      <Shot id="loops">
        <Footage src="clips/s10b-loops.mp4" startFrom={18} keys={[{ f: 0, x: 960, y: 540, z: 1.0 }, { f: 118, x: 1000, y: 560, z: 1.07 }]} />
      </Shot>

      <Shot id="layers">
        <Footage src="clips/s11-layers.mp4" startFrom={20} keys={[{ f: 0, x: 1000, y: 620, z: 1.08 }, { f: 177, x: 1040, y: 640, z: 1.16 }]} />
      </Shot>

      <Shot id="report"><Report dur={SHOTS.report.dur + XF} /></Shot>
      <Shot id="lockup"><Lockup /></Shot>

      {CAPTIONS.map((c, i) => (
        <Sequence key={i} from={SHOTS[c.shot].from + c.at} durationInFrames={c.dur} name={`caption ${i + 1}`}>
          <Caption text={c.text} dur={c.dur} tone={c.tone} sub={c.sub} />
        </Sequence>
      ))}

      {bgm ? <Audio src={staticFile('audio/bgm.mp3')} volume={f => 0.48 * ramp(f, 0, 30) * ramp(f, FILM_FRAMES - 60, FILM_FRAMES, 1, 0)} /> : null}
      {SFX.map((s, i) => (
        <Sequence key={'sfx' + i} from={s.from} durationInFrames={s.dur ?? 90} name={`sfx ${s.note}`}>
          <Audio src={staticFile(s.src)} volume={s.volume} />
        </Sequence>
      ))}
    </AbsoluteFill>
  )
}
