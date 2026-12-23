// Every capability on one screen: eight groups as tabs, one group open at a time. All the panels share one grid cell, so the
// section is always as tall as its tallest group: switching never moves the page (or the scroll triggers below it).
import { useRef, useState, type CSSProperties, type KeyboardEvent } from 'react'
import { LayoutGroup, MotionConfig, motion } from 'motion/react'
import { REGISTER } from './data'

export default function Capabilities() {
  const [open, setOpen] = useState(0)
  const tabs = useRef<(HTMLButtonElement | null)[]>([])

  const show = (i: number) => {
    setOpen(i)
    // on a phone the tabs scroll sideways: keep the chosen one in view, without moving the page
    const t = tabs.current[i], list = t?.parentElement
    if (t && list && list.scrollWidth > list.clientWidth) list.scrollTo({ left: t.offsetLeft - (list.clientWidth - t.offsetWidth) / 2, behavior: 'smooth' })
  }
  const onKey = (e: KeyboardEvent) => {
    const n = REGISTER.length
    const to = { ArrowDown: open + 1, ArrowRight: open + 1, ArrowUp: open - 1, ArrowLeft: open - 1, Home: 0, End: n - 1 }[e.key]
    if (to === undefined) return
    e.preventDefault()
    const i = (to + n) % n
    show(i)
    tabs.current[i]?.focus({ preventScroll: true })
  }

  return (
    <MotionConfig reducedMotion="user">
      <div className="caps">
        <div className="caps-tabs" role="tablist" aria-label="Capability groups" onKeyDown={onKey}>
          <LayoutGroup id="caps">
            {REGISTER.map((g, i) => (
              <button key={g.group} ref={(el) => { tabs.current[i] = el }} type="button" role="tab" id={`cap-tab-${i}`} aria-controls={`cap-panel-${i}`}
                aria-selected={i === open} tabIndex={i === open ? 0 : -1} onClick={() => show(i)}>
                {i === open && <motion.span layoutId="caps-pill" className="caps-pill" transition={{ type: 'spring', stiffness: 380, damping: 36 }} />}
                <span>{g.group}</span>
                <small aria-hidden="true">{g.rows.length}</small>
              </button>
            ))}
          </LayoutGroup>
        </div>
        <div className="caps-panels lit">
          {REGISTER.map((g, i) => (
            <div key={g.group} className="caps-panel" role="tabpanel" id={`cap-panel-${i}`} aria-labelledby={`cap-tab-${i}`} data-open={i === open || undefined}>
              <ul>
                {g.rows.map((r, k) => (
                  <li key={r.name} style={{ '--k': k } as CSSProperties}>
                    <h3>{r.name}{r.person && <span className="you"><i aria-hidden="true" />You decide</span>}{r.isNew && <span className="new">New</span>}</h3>
                    <p>{r.text}</p>
                    <code>{r.where}</code>
                  </li>
                ))}
              </ul>
            </div>
          ))}
        </div>
      </div>
    </MotionConfig>
  )
}
