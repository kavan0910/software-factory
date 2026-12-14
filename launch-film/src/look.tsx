// The film's look is the console's own: tokens from factory/console-web/src/styles.css (Day theme, the stage panel).
// Colour meanings carry over unchanged: ink = the factory at work, orange = a person acts. Nothing else gets colour.
import { useEffect, useState } from 'react'
import { continueRender, delayRender, staticFile, interpolate, Easing } from 'remotion'

export const T = {
  paper: '#f7f7f6',
  surface: '#ffffff',
  raised: '#f2f1ef',
  ink: '#0b0b0a',
  ink2: '#4c4945',
  muted: '#69655f',
  hair: 'rgba(11,11,10,0.09)',
  hair2: 'rgba(11,11,10,0.16)',
  orange: '#e8601a',
  orangeText: '#9e3c07',
  stage: '#121211',
  stage2: '#1b1b19',
  stageInk: '#efede9',
  stageMuted: '#a29e97',
  stagePerson: '#f07131',
  nightBg: '#0d0d0c',
  sans: "'Geist', system-ui, sans-serif",
  mono: "'Geist Mono', ui-monospace, monospace",
}

/** Motion personality: the brief's "professional trust" preset. ~21f entries, decelerating, never overshooting. */
export const EASE = Easing.bezier(0, 0, 0.2, 1)
/** The console's own curve (cubic-bezier(.22,1,.36,1)): used where the product itself moves. */
export const PRODUCT = Easing.bezier(0.22, 1, 0.36, 1)
export const INOUT = Easing.bezier(0.65, 0, 0.35, 1)

export const ramp = (f: number, a: number, b: number, from = 0, to = 1, ease: (t: number) => number = EASE) =>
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
      document.fonts.add(face)
      return face.load()
    })).then(() => continueRender(handle)).catch(() => continueRender(handle))
  }, [handle])
}
