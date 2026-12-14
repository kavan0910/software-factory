// T1/T2 paper-title-card (demos/typography/paper-title-card/PaperTitleCard.tsx): words press in one by one
// (scale 1.28→1 + blur 7→0, delay 4+4i, 9f), one accent word, a closing underline, 8f fade out. Geist, not serif.
import React from 'react'
import { useCurrentFrame, Easing } from 'remotion'
import { T, ramp } from '../look'
import { Paper } from '../parts'

export type Word = { text: string; accent?: boolean; br?: boolean }

/** `*word*` marks the accent word; everything else is plain. */
export const parseWords = (text: string): Word[] => text.split(/\s+/).filter(Boolean).map((w) => (w.startsWith('*') ? { text: w.replace(/\*/g, ''), accent: true } : { text: w }))

export const TitleCard: React.FC<{ text: string; dur: number; accent?: 'orange' | 'ink' }> = ({ text, dur, accent = 'orange' }) => {
  const words = parseWords(text)
  const accentColor = accent === 'orange' ? T.orangeText : T.ink
  const f = useCurrentFrame()
  const fade = 1 - ramp(f, dur - 8, dur)
  const underline = ramp(f, 16, 34, 0, 1, Easing.bezier(0.3, 0, 0.2, 1))
  return (
    <Paper>
      <div style={{ position: 'absolute', inset: 0, display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', opacity: fade }}>
        <div style={{ font: `400 112px/1.08 ${T.sans}`, letterSpacing: '-0.045em', color: T.ink, display: 'flex', flexWrap: 'wrap', justifyContent: 'center', columnGap: '0.24em', maxWidth: 1600 }}>
          {words.map((w, i) => {
            const d = 4 + i * 4
            const t = ramp(f, d, d + 9, 0, 1, Easing.bezier(0.2, 0.75, 0.3, 1))
            return (
              <React.Fragment key={i}>
                <span style={{ display: 'inline-block', opacity: t, transform: `scale(${1.28 - 0.28 * t})`, filter: `blur(${(1 - t) * 7}px)`, color: w.accent ? accentColor : undefined }}>{w.text}</span>
                {w.br && <span style={{ flexBasis: '100%', height: 0 }} />}
              </React.Fragment>
            )
          })}
        </div>
        <div style={{ height: 4, width: 200, marginTop: 44, borderRadius: 2, background: T.ink, transform: `scaleX(${underline})` }} />
      </div>
    </Paper>
  )
}
