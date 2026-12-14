import { AbsoluteFill, Sequence, useCurrentFrame } from 'remotion'
import { T, useFonts, ramp } from './look'
import { SHOTS, XF, CAPTIONS, TITLE_CARDS, type ShotId } from './timeline'
import { CaptionUnit } from './parts'
import { Open } from './shots/Open'
import { Line } from './shots/Line'
import { TitleCard } from './shots/TitleCard'
import { Gates, Move, Route, Agents, Spend, Scorers } from './shots/Pages'
import { Night } from './shots/Night'
import { Outro } from './shots/Outro'
import { Sound } from './sound'

/** A shot as rendered: it starts at its slot and fades in over the previous one for XF frames. */
/** `duration` is the clip's length (the shot plus the XF frames it overlaps the next one); the shot itself gets
 *  dur = duration − XF, so stretching a clip in the workbench moves the shot's own timing and fade-outs with it. */
function withFade<P extends { dur: number }>(C: React.FC<P>, fade: boolean): React.FC<Omit<P, 'dur'> & { duration: number }> {
  const W: React.FC<Omit<P, 'dur'> & { duration: number }> = ({ duration, ...rest }) => {
    useFonts() // each unit loads the product's fonts itself, so it renders the same alone (workbench) as in the film
    const f = useCurrentFrame()
    return <AbsoluteFill style={{ opacity: fade ? ramp(f, 0, XF) : 1 }}><C {...(rest as unknown as P)} dur={duration - XF} /></AbsoluteFill>
  }
  W.displayName = C.displayName ?? C.name
  return W
}

const COMPONENTS: Record<ShotId, React.FC<any>> = {
  open: withFade(Open as React.FC<{ dur: number }>, false), line: withFade(Line, true), gates: withFade(Gates, true), t1: withFade(TitleCard, true),
  move: withFade(Move, true), route: withFade(Route, true), t2: withFade(TitleCard, true), agents: withFade(Agents, true),
  spend: withFade(Spend, true), scorers: withFade(Scorers, true), night: withFade(Night, false), outro: withFade(Outro, true),
}
const LABELS: Record<ShotId, string> = {
  open: 'S1 Brand open', line: 'S2 The line (signature)', gates: 'S3 Gates: crane from the orange 3', t1: 'T1 Title card',
  move: 'S4 Your move', route: 'S5 Route', t2: 'T2 Title card', agents: 'S6 Agent records', spend: 'S7 Spend per day',
  scorers: 'S8 Scorers', night: 'S9 Day to Night', outro: 'S10 Close',
}

/** The single list both the film and the workbench manifest render from. */
export const SHOT_UNITS = (Object.keys(SHOTS) as ShotId[]).map((id) => ({
  id, label: LABELS[id], from: SHOTS[id].from, duration: SHOTS[id].dur + XF, component: COMPONENTS[id],
  props: { duration: SHOTS[id].dur + XF, ...(id === 't1' || id === 't2' ? TITLE_CARDS[id] : {}) } as Record<string, unknown>,
}))

export const Film: React.FC<{ bgm: boolean }> = ({ bgm }) => {
  useFonts()
  return (
    <AbsoluteFill style={{ background: T.paper }}>
      {SHOT_UNITS.map((u) => (
        <Sequence key={u.id} from={u.from} durationInFrames={u.duration} name={u.id}>
          <u.component {...u.props} />
        </Sequence>
      ))}
      {CAPTIONS.map((c) => (
        <Sequence key={c.text} from={c.from} durationInFrames={c.dur} name={`caption: ${c.text}`}>
          <CaptionUnit text={c.text} duration={c.dur} bottom={c.bottom} />
        </Sequence>
      ))}
      <Sound bgm={bgm} />
    </AbsoluteFill>
  )
}
