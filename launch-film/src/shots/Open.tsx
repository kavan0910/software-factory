// S1 brand-ink-open (demos/typography/brand-ink-open/BrandInkOpen.tsx), re-skinned to the console:
// Geist 400 wordmark, ink crosshair, no glint (brief: no sparkle). Wordmark holds a full 44f (R1).
import { Img, staticFile, useCurrentFrame, Easing, interpolate } from 'remotion'
import { T, ramp } from '../look'
import { Paper } from '../parts'

const WORDMARK = 'Software Factory'
const KICKER = 'From ticket to reviewed pull request.'

export const Open: React.FC = () => {
  const f = useCurrentFrame()
  const vDraw = interpolate(f, [0, 9], [100, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: Easing.bezier(0.3, 0, 0.2, 1) })
  const hDraw = interpolate(f, [8, 18], [100, 0], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp' })
  const cross = 1 - ramp(f, 24, 34)
  const markT = ramp(f, 6, 20, 0, 1, Easing.bezier(0.2, 0.7, 0.25, 1))
  const kickStart = 34
  const chars = Math.floor(Math.max(0, f - kickStart) / 0.7)
  const out = ramp(f, 84, 90, 0, 1, Easing.bezier(0.4, 0, 0.5, 1))
  return (
    <Paper>
      <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center',
        opacity: 1 - out, transform: `translateY(${-40 * out}px) scale(${1 - 0.12 * out})` }}>
        <div style={{ position: 'relative', width: 88, height: 88, marginBottom: 40 }}>
          <svg width={88} height={88} viewBox="0 0 64 64" style={{ position: 'absolute', inset: 0, opacity: cross }}>
            <line x1={32} y1={2} x2={32} y2={62} stroke={T.ink} strokeWidth={3} strokeLinecap="round" pathLength={100} strokeDasharray={100} strokeDashoffset={vDraw} />
            <line x1={2} y1={32} x2={62} y2={32} stroke={T.ink} strokeWidth={3} strokeLinecap="round" pathLength={100} strokeDasharray={100} strokeDashoffset={hDraw} />
          </svg>
          <Img src={staticFile('textures/brand-mark-4x.png')} style={{ position: 'absolute', inset: 4, width: 80, height: 80, opacity: markT,
            transform: `scale(${1.4 - 0.4 * markT})`, filter: `blur(${(1 - markT) * 5}px)` }} />
        </div>
        <div style={{ font: `400 132px/1 ${T.sans}`, letterSpacing: '-0.045em', color: T.ink, whiteSpace: 'pre', display: 'inline-flex', alignItems: 'flex-end' }}>
          {WORDMARK.split('').map((ch, i) => {
            const d = 10 + i * 1.8
            const t = ramp(f, d, d + 12, 0, 1, Easing.bezier(0.2, 0.7, 0.25, 1))
            return <span key={i} style={{ display: 'inline-block', opacity: t, transform: `scale(${1.6 - 0.6 * t})`, transformOrigin: 'center bottom', filter: `blur(${(1 - t) * 6}px)` }}>{ch === ' ' ? ' ' : ch}</span>
          })}
        </div>
        <div style={{ marginTop: 34, height: 44, display: 'flex', alignItems: 'center', font: `400 34px ${T.mono}`, letterSpacing: '-0.01em', color: T.ink2 }}>
          <span style={{ whiteSpace: 'pre' }}>{KICKER.slice(0, chars)}</span>
          <span style={{ width: 14, height: 34, marginLeft: 6, background: T.ink, opacity: f >= kickStart && f < 80 && (f < kickStart + KICKER.length * 0.7 || Math.floor(f / 8) % 2 === 0) ? 0.8 : 0 }} />
        </div>
      </div>
    </Paper>
  )
}
