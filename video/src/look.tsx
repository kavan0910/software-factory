// The film's look comes from the product: the Software Factory site tokens (dark night shift).
// Colour meanings carry over unchanged: blueprint = the declared plan, amber = a person acts,
// green = a check passed. Nothing else gets colour.
import { useEffect, useState } from 'react'
import { continueRender, delayRender, staticFile, interpolate, useCurrentFrame, Easing } from 'remotion'

export const T = {
  bg: '#06080d',
  surface: '#0d1119',
  raised: '#131926',
  line: 'rgba(165,186,228,0.15)',
  lineFaint: 'rgba(165,186,228,0.08)',
  text1: '#edf1f7',
  text2: '#a8b3c5',
  text3: '#808ca0',
  plan: '#8fb0ff',
  gate: '#ffb547',
  pass: '#4fd69a',
  bpBg: '#0b1a3d',
  bpInk: '#a9c3ff',
  font: "'Geist', system-ui, sans-serif",
  mono: "'Geist Mono', ui-monospace, monospace",
}

// motion personality (pipeline.md "professional trust" preset, tuned): ~21f entries,
// decelerating, no overshoot except where something lands
export const EASE = Easing.bezier(0.19, 1, 0.22, 1)
export const SOFT = Easing.bezier(0.22, 1, 0.36, 1)

export const ramp = (f: number, a: number, b: number, from = 0, to = 1, ease = EASE) =>
  interpolate(f, [a, b], [from, to], { extrapolateLeft: 'clamp', extrapolateRight: 'clamp', easing: ease })

const FACES = [
  ['Geist', 'fonts/Geist-300_600.woff2', '300 600'],
  ['Geist Mono', 'fonts/GeistMono-400.woff2', '400'],
  ['Geist Mono', 'fonts/GeistMono-500.woff2', '500'],
] as const

/** Loads the product's fonts from the project before the first frame renders. */
export function useFonts() {
  const [handle] = useState(() => delayRender('fonts'))
  useEffect(() => {
    Promise.all(FACES.map(([fam, file, weight]) => {
      const face = new FontFace(fam, `url(${staticFile(file)}) format('woff2')`, { weight })
      document.fonts.add(face); return face.load()
    })).then(() => continueRender(handle)).catch(() => continueRender(handle))
  }, [handle])
}

/** The product mark: a belt through a station, ending at an amber gate. `draw` 0..1 strokes it in, `lamp` 0..1 lights the gate. */
export function Mark({ size, draw = 1, lamp = 1 }: { size: number; draw?: number; lamp?: number }) {
  const d = (len: number) => ({ strokeDasharray: len, strokeDashoffset: len * (1 - draw) })
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" style={{ overflow: 'visible' }}>
      <rect x="1.5" y="11.5" width="17" height="3" rx="1.5" fill="none" stroke={T.plan} strokeWidth="1.2" style={d(42)} />
      <path d="M5 11.5V6h4v5.5" fill="none" stroke={T.plan} strokeWidth="1.2" style={d(16)} />
      <path d="M12.5 11.5V5.5" stroke={T.gate} strokeWidth="1.4" style={d(6)} />
      <circle cx="12.5" cy="4" r="1.7" fill={T.gate} opacity={lamp} />
      <circle cx="12.5" cy="4" r="5" fill={T.gate} opacity={lamp * 0.18} />
    </svg>
  )
}

/** Blueprint paper: the two-level grid from the site's blueprint (backgrounds.md #7). */
export function BlueprintGrid({ opacity = 1, color = T.bpInk }: { opacity?: number; color?: string }) {
  const minor = `color-mix(in srgb, ${color} 8%, transparent)`
  const major = `color-mix(in srgb, ${color} 15%, transparent)`
  return (
    <div style={{ position: 'absolute', inset: 0, opacity, background:
      `linear-gradient(${minor} 1px, transparent 1px) 0 0 / 24px 24px, linear-gradient(90deg, ${minor} 1px, transparent 1px) 0 0 / 24px 24px,` +
      `linear-gradient(${major} 1px, transparent 1px) 0 0 / 120px 120px, linear-gradient(90deg, ${major} 1px, transparent 1px) 0 0 / 120px 120px` }} />
  )
}

/** Words rise out of a mask, one after another (the site's split-headline motion). */
export function Rise({ text, start, stagger = 3, dur = 22, style }: { text: string; start: number; stagger?: number; dur?: number; style?: React.CSSProperties }) {
  const f = useCurrentFrame()
  return (
    <span style={{ display: 'inline', ...style }}>
      {text.split(' ').map((w, i) => {
        const t = ramp(f, start + i * stagger, start + i * stagger + dur)
        return (
          <span key={i} style={{ display: 'inline-block', overflow: 'hidden', verticalAlign: 'top', paddingBottom: '0.12em', marginBottom: '-0.12em' }}>
            <span style={{ display: 'inline-block', transform: `translateY(${(1 - t) * 105}%)` }}>{w}{i < text.split(' ').length - 1 ? ' ' : ''}</span>
          </span>
        )
      })}
    </span>
  )
}
