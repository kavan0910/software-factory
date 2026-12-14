// Workbench manifest: how the film decomposes into editable clips (shotcraft workbench,
// `node workbench/scripts/open.mjs <this project>`). Every table is imported from the film itself (SHOT_UNITS,
// CAPTIONS, TITLE_CARDS, SFX), so there is no second copy of the timing. Copy is editable; motion timing is not.
import { createElement, type FC } from 'react'
import { Film, SHOT_UNITS } from './Film'
import { FILM_FRAMES, CAPTIONS } from './timeline'
import { CaptionUnit } from './parts'
import { SFX, OUTPUT_OFFSET } from './sound'
import { T, useFonts } from './look'

type Field = Record<string, unknown> & { type: string; key: string; label: string; default: unknown }
const text = (key: string, label: string, def: string): Field => ({ type: 'text', key, label, default: def })

const Caption: FC<{ text?: string; duration?: number; bottom?: number }> = ({ text = '', duration = 60, bottom = 54 }) => {
  useFonts()
  return createElement(CaptionUnit, { text, duration, bottom })
}
Caption.displayName = 'Caption'

export const WORKBENCH = {
  name: 'Software Factory · console launch film',
  fps: 30, width: 1920, height: 1080,
  total: FILM_FRAMES,
  background: T.paper,
  shots: SHOT_UNITS.map((u) => ({
    ...u,
    durationProp: 'duration',
    ...(u.id === 't1' || u.id === 't2'
      ? { schema: [text('text', 'Title (*word* = accent)', String(u.props.text))], cardId: 'title-card', cardName: 'Title card' }
      : {}),
  })),
  transitions: [],
  captions: CAPTIONS.map((c) => ({
    id: `cap-${c.shot}`, label: c.text, from: c.from, duration: c.dur, component: Caption,
    props: { text: c.text, bottom: c.bottom ?? 54 }, durationProp: 'duration',
    schema: [text('text', 'Caption', c.text)], cardId: 'caption', cardName: 'Caption',
  })),
  overlays: [],
  sfx: SFX.map((c) => {
    const from = Math.max(0, Math.round(c.at - c.peak - OUTPUT_OFFSET))
    return { from, duration: c.dur ?? FILM_FRAMES - from, src: `audio/sfx/${c.file}.mp3`, volume: c.vol, label: c.note }
  }),
  bgm: [{ from: 0, duration: FILM_FRAMES, src: 'audio/bgm/bgm-tech-house.mp3', volume: 0.18 }],
  original: Film,
}
