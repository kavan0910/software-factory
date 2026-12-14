import { AbsoluteFill, Img, staticFile, useCurrentFrame } from 'remotion'
import { T, ramp, EASE } from './look'
import layoutJson from '../public/textures/layout.json'

export const LAYOUT = layoutJson as unknown as Record<string, any>
export type Box = { x: number; y: number; w: number; h: number }

/** Narration caption: one plain sentence on a paper chip, bottom centre. 56px (Q11), ink on paper in every shot. */
export function Caption({ text, at, dur, bottom = 54 }: { text: string; at: number; dur: number; bottom?: number }) {
  const f = useCurrentFrame()
  const t = ramp(f, at, at + 14) * (1 - ramp(f, at + dur - 10, at + dur))
  if (t <= 0) return null
  return (
    <div style={{ position: 'absolute', left: 0, right: 0, bottom, display: 'flex', justifyContent: 'center', pointerEvents: 'none' }}>
      <div style={{
        opacity: t, transform: `translateY(${(1 - t) * 14}px)`,
        background: 'rgba(247,247,246,0.94)', border: `1px solid ${T.hair}`, borderRadius: 16,
        boxShadow: '0 1px 2px rgba(11,11,10,0.05), 0 14px 34px -14px rgba(11,11,10,0.22)',
        padding: '14px 30px 16px', font: `400 56px/1.1 ${T.sans}`, letterSpacing: '-0.03em', color: T.ink, whiteSpace: 'nowrap',
      }}>{text}</div>
    </div>
  )
}

/** The caption as an editable unit (for the film and the workbench): starts at its own frame 0. */
export const CaptionUnit: React.FC<{ text: string; duration: number; bottom?: number }> = ({ text, duration, bottom = 54 }) => (
  <AbsoluteFill style={{ pointerEvents: 'none' }}><Caption text={text} at={0} dur={duration} bottom={bottom} /></AbsoluteFill>
)

/** A captured element laid back into page space at its own box (used over PageCam for sharp close-ups). */
export function Cutout({ src, box, opacity = 1, style }: { src: string; box: Box; opacity?: number; style?: React.CSSProperties }) {
  return <Img src={staticFile(`textures/${src}.png`)} style={{ position: 'absolute', left: box.x, top: box.y, width: box.w, height: box.h, opacity, ...style }} />
}

/** The pointer a person would use: a plain arrow, drawn at the page's scale. */
export function Pointer({ x, y, press = 0, scale = 1 }: { x: number; y: number; press?: number; scale?: number }) {
  return (
    <svg width={28 * scale} height={36 * scale} viewBox="0 0 28 36" style={{ position: 'absolute', left: x, top: y, transform: `scale(${1 - press * 0.12})`, transformOrigin: '2px 2px', filter: 'drop-shadow(0 3px 6px rgba(0,0,0,0.25))' }}>
      <path d="M2 2 L2 28 L9 21.5 L13.5 32 L18 30 L13.6 19.8 L23 19.8 Z" fill={T.ink} stroke="#fff" strokeWidth="2" strokeLinejoin="round" />
    </svg>
  )
}

/** Two ink rings that answer a click (type-and-filter recipe: 3f apart, 10f each). */
export function ClickRipple({ x, y, at, scale = 1 }: { x: number; y: number; at: number; scale?: number }) {
  const f = useCurrentFrame()
  return (
    <>
      {[0, 3].map((d) => {
        const t = ramp(f, at + d, at + d + 10, 0, 1, EASE)
        if (f < at + d || t >= 1) return null
        const r = (14 + (d ? 64 : 40) * t) * scale
        return <div key={d} style={{ position: 'absolute', left: x - r, top: y - r, width: r * 2, height: r * 2, borderRadius: '50%', border: `${3 * scale}px solid ${T.ink}`, opacity: 1 - t }} />
      })}
    </>
  )
}

export const Paper: React.FC<{ children?: React.ReactNode }> = ({ children }) => (
  <AbsoluteFill style={{ background: `radial-gradient(1100px 760px at 50% 44%, #ffffff, ${T.paper} 70%)` }}>{children}</AbsoluteFill>
)
