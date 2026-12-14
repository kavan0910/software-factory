// S10 outro-group-photo-launch (demos/outro/outro-group-photo-launch/OutroGroupPhotoLaunch.tsx), quietened per the
// brief: every feature shown sends one real cutout back for the group photo (fly-ins from four sides, 12f each,
// staggered cues, contact shadow tightens and a 1.5% press on landing, no overshoot), a small crane (rotateX 4°→0),
// the group steps back as the name lands, the line under the name grows and the runner light crosses it once,
// then the tagline lands and holds, and the sign-off holds to the end. No gold dust, no stage glare.
import { AbsoluteFill, Img, staticFile, useCurrentFrame, Easing } from 'remotion'
import { PageCam } from '../lib/PageCam'
import { T, ramp, EASE, PRODUCT } from '../look'
import { LAYOUT } from '../parts'

type Piece = { src: string; w: number; h: number; x: number; y: number; from: [number, number]; rot: number }
// final positions (screen px) leave the centre band free for the name; sources are 4x cutouts shown at 0.5–2x
const PIECES: Piece[] = [
  { src: 'stat-lead-night-4x', w: 436 * 0.74, h: 265 * 0.74, x: 110, y: 64, from: [-420, -260], rot: -3 },
  { src: 'spend-chart-4x', w: 1155 * 0.43, h: 380 * 0.43, x: 1310, y: 60, from: [460, -300], rot: 2.5 },
  { src: 'route-4x', w: 1538 * 0.46, h: 53 * 0.46, x: 610, y: 168, from: [0, -420], rot: -1 },
  { src: 'token-FACT-6-night', w: 89 * 1.9, h: 45 * 1.9, x: 190, y: 470, from: [-460, 60], rot: -4 },
  { src: 'toggle-night-4x', w: 115 * 1.8, h: 36 * 1.8, x: 1540, y: 486, from: [460, 60], rot: 3 },
  { src: 'yours-head-4x', w: 868 * 0.62, h: 36 * 0.62, x: 150, y: 872, from: [-380, 380], rot: 1 },
  { src: 'agent-row-0', w: 870 * 0.56, h: 50 * 0.56, x: 716, y: 980, from: [0, 420], rot: -0.8 },
  { src: 'matrix-row-4x', w: 1684 * 0.36, h: 48 * 0.36, x: 1170, y: 878, from: [380, 400], rot: -1.2 },
]

export const Outro: React.FC<{ dur: number }> = ({ dur }) => {
  const f = useCurrentFrame()
  const blur = 14 * ramp(f, 0, 24)
  const crane = 4 * (1 - ramp(f, 0, 40, 0, 1, Easing.bezier(0.25, 0.1, 0.25, 1)))
  const back = ramp(f, 42, 50)
  const rule = ramp(f, 58, 70, 0, 1, EASE)
  const run = ramp(f, 70, 100, 0, 1, Easing.bezier(0.45, 0, 0.55, 1))
  const runOp = ramp(f, 70, 74) * (1 - ramp(f, 96, 100))
  const tag = ramp(f, 100, 112, 0, 1, PRODUCT)
  const sign = ramp(f, 140, 150, 0, 1, PRODUCT)
  const RW = 560
  return (
    <AbsoluteFill style={{ background: T.nightBg }}>
      <AbsoluteFill style={{ filter: `blur(${blur}px) brightness(${1 - 0.35 * ramp(f, 0, 24)})`, transform: `scale(${1.04 - 0.04 * ramp(f, 0, 60)})` }}>
        <PageCam src="textures/line-night.png" pageH={LAYOUT['line-night'].pageH} keys={[{ frame: 0, cx: 960, cy: 560, zoom: 1 }]} />
      </AbsoluteFill>
      <AbsoluteFill style={{ background: 'radial-gradient(900px 520px at 50% 48%, rgba(13,13,12,0.55), rgba(13,13,12,0.15) 70%)' }} />
      <AbsoluteFill style={{ transform: `perspective(1400px) rotateX(${crane}deg) scale(${1 + 0.035 * ramp(f, 36, 160, 0, 1, Easing.inOut(Easing.quad))})`, transformOrigin: '960px 540px' }}>
        {PIECES.map((p, i) => {
          const cue = 4 + i * 3
          const t = ramp(f, cue, cue + 12, 0, 1, Easing.bezier(0.2, 0.8, 0.25, 1))
          const land = ramp(f, cue + 9, cue + 16)
          const press = 1 - 0.015 * Math.sin(Math.PI * land)
          if (f < cue) return null
          return (
            <Img key={p.src} src={staticFile(`textures/${p.src}.png`)} style={{
              position: 'absolute', left: p.x, top: p.y, width: p.w, height: p.h, borderRadius: 6,
              opacity: Math.min(1, t * 2.5) * (1 - 0.12 * back),
              filter: `saturate(${1 - 0.08 * back})${p.h < 40 ? ' brightness(0.62) blur(0.6px)' : ''}`,
              transform: `translate(${p.from[0] * (1 - t)}px, ${p.from[1] * (1 - t)}px) rotate(${p.rot * (2 - t)}deg) scale(${(1.12 - 0.12 * t) * press})`,
              boxShadow: `0 ${4 + 26 * (1 - land)}px ${10 + 40 * (1 - land)}px -8px rgba(0,0,0,${0.55})`,
            }} />
          )
        })}
      </AbsoluteFill>
      {/* the name: mark first, then the letters, the same letterpress as the open */}
      <AbsoluteFill style={{ alignItems: 'center', justifyContent: 'center' }}>
        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', transform: 'translateY(-20px)' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 28 }}>
            {(() => { const m = ramp(f, 38, 50, 0, 1, Easing.bezier(0.2, 0.7, 0.25, 1)); return (
              <Img src={staticFile('textures/brand-mark-4x.png')} style={{ width: 84, height: 84, opacity: m, transform: `scale(${1.4 - 0.4 * m})`, filter: `blur(${(1 - m) * 5}px) invert(1) hue-rotate(180deg)` }} />
            ) })()}
            <div style={{ font: `400 112px/1 ${T.sans}`, letterSpacing: '-0.045em', color: T.stageInk, whiteSpace: 'pre', display: 'inline-flex', alignItems: 'flex-end' }}>
              {'Software Factory'.split('').map((ch, i) => {
                const d = 42 + i * 1.8
                const t = ramp(f, d, d + 10, 0, 1, Easing.bezier(0.2, 0.7, 0.25, 1))
                return <span key={i} style={{ display: 'inline-block', opacity: t, transform: `scale(${1.6 - 0.6 * t})`, transformOrigin: 'center bottom', filter: `blur(${(1 - t) * 6}px)` }}>{ch === ' ' ? ' ' : ch}</span>
              })}
            </div>
          </div>
          {/* the line under the name: two stations and a track, with the runner light crossing once */}
          <svg width={RW + 40} height={40} viewBox={`-20 -20 ${RW + 40} 40`} style={{ marginTop: 34, overflow: 'visible' }}>
            <line x1={0} y1={0} x2={RW * rule} y2={0} stroke={T.stageInk} strokeWidth={2} strokeLinecap="round" opacity={0.85} />
            <circle cx={0} cy={0} r={6} fill={T.stage} stroke={T.stageInk} strokeWidth={1.75} opacity={rule > 0 ? 1 : 0} />
            <circle cx={RW} cy={0} r={6} fill={T.stage} stroke={T.stagePerson} strokeWidth={2} opacity={rule >= 1 ? 1 : 0} />
            {runOp > 0 && (<><circle cx={RW * run} cy={0} r={9} fill={T.stageInk} opacity={0.25 * runOp} style={{ filter: 'blur(4px)' }} /><circle cx={RW * run} cy={0} r={3.5} fill={T.stageInk} opacity={runOp} /></>)}
          </svg>
          <div style={{ marginTop: 30, height: 80, font: `400 64px/1.1 ${T.sans}`, letterSpacing: '-0.035em', color: T.stageInk, opacity: tag, transform: `translateY(${(1 - tag) * 16}px)` }}>
            The factory never merges. People do.
          </div>
          <div style={{ marginTop: 26, height: 50, font: `400 40px ${T.mono}`, color: T.stageMuted, opacity: sign, transform: `translateY(${(1 - sign) * 10}px)` }}>
            <span style={{ color: T.stageMuted }}>$ </span><span style={{ color: T.stageInk }}>factory console</span>
          </div>
        </div>
      </AbsoluteFill>
    </AbsoluteFill>
  )
}
