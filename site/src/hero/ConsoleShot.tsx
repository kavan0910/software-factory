// The product shot: the console's own line screen, drawn with the console's own CSS (console-shot.css) and the
// SVG the console renders for the demo instance (console-line.svg). The page shows the product, not a picture of a
// different one. Wide screens get the whole screen scaled to fit, like a device shot; phones get the line itself,
// scrollable sideways, the way the console shows it on a phone.
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import lineSvg from './console-line.svg?raw'
import './console-shot.css'

const DESIGN_W = 1440 // the console was captured at this width
const CROP_H = 1010 // shown down to the line's first row and its sidings; the rest fades, like a device shot

// the console's own icons (factory/console-web/src/ui.tsx), 24px grid, stroke 1.5
const ICON: Record<string, string> = {
  home: 'M4 11l8-7 8 7M6 10v10h12V10',
  line: 'M3 12h4l3-7 4 14 3-7h4',
  runs: 'M4 6h16M4 12h16M4 18h10',
  dashboard: 'M4 20V10M10 20V4M16 20v-7M22 20H2',
  scorers: 'M5 13l4 4L19 7',
  benchmarks: 'M4 20l5-6 4 3 7-9M20 8V4h-4',
  definition: 'M8 4H5v16h3M16 4h3v16h-3M10 9h4M10 15h4',
  person: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c1.5-4 4.5-6 8-6s6.5 2 8 6',
}
function Icon({ name, size = 16 }: { name: string; size?: number }) {
  return (
    <svg className="icon" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.5} strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={ICON[name]} />
    </svg>
  )
}

const NAV: [string, string, string?][] = [['Overview', 'home'], ['The line', 'line'], ['Runs', 'runs', '3'], ['Dashboard', 'dashboard'], ['Scorers', 'scorers'], ['Benchmarks', 'benchmarks'], ['Definition', 'definition']]

function Mark() {
  return (
    <span className="mark" aria-hidden="true">
      <svg width="18" height="18" viewBox="0 0 20 20">
        <path d="M2 14h4.5L10 6l3.5 8H18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        <circle cx="10" cy="5.5" r="2.4" fill="var(--person)" />
      </svg>
    </span>
  )
}

function Stage() {
  return (
    <div className="card map-card">
      <div className="map-head">
        <h2>Every ticket, at its station<small>drawn from stages/blueprint.yaml</small></h2>
        <div className="legend">
          <span><i className="track" />The line</span>
          <span><i />The factory works</span>
          <span><i className="person" />A person acts</span>
          <span><span className="plate line">FACT-1</span>A ticket</span>
        </div>
      </div>
      <div className="map-scroll" dangerouslySetInnerHTML={{ __html: lineSvg }} />
    </div>
  )
}

export default function ConsoleShot() {
  const outer = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  const [scale, setScale] = useState(1)
  const [height, setHeight] = useState<number | undefined>(undefined)
  const [entering, setEntering] = useState(false)

  useLayoutEffect(() => {
    const o = outer.current, i = inner.current
    if (!o || !i) return
    const fit = () => {
      const s = Math.min(1, o.clientWidth / DESIGN_W)
      setScale(s)
      setHeight(Math.min(i.offsetHeight, CROP_H) * s)
    }
    fit()
    const ro = new ResizeObserver(fit)
    ro.observe(o)
    return () => ro.disconnect()
  }, [])

  // the console's entrance, once, when the shot comes into view: stations light in order, tickets drop in
  useEffect(() => {
    const o = outer.current
    if (!o || matchMedia('(prefers-reduced-motion: reduce)').matches || !('IntersectionObserver' in window)) return
    const io = new IntersectionObserver(([e]) => {
      if (e.isIntersecting) {
        setEntering(true)
        io.disconnect()
        setTimeout(() => setEntering(false), 2600)
      }
    }, { threshold: 0.35 })
    io.observe(o)
    return () => io.disconnect()
  }, [])

  return (
    <figure className="shot" aria-label="The factory console: three tickets wait on a person, and every ticket is shown at its station on the line.">
      <div className="shot-wide" ref={outer} style={{ height }}>
        <div className={`cs cs-window${entering ? ' entering' : ''}`} ref={inner} style={{ width: DESIGN_W, transform: `scale(${scale})` }} aria-hidden="true">
          <header className="top">
            <div className="top-in">
              <span className="brand"><Mark /><span className="word">Software Factory</span></span>
              <nav className="nav">
                {NAV.map(([n, icon, c], k) => (
                  <a key={n} aria-current={k === 1 ? 'page' : undefined}><Icon name={icon} />{n}{c && <span className="count"><Icon name="person" size={11} />{c}</span>}</a>
                ))}
              </nav>
            </div>
          </header>
          <div className="status-strip">
            <span className="cs-live"><i />Runner live <span className="cs-quiet">last beat 1s ago</span></span>
            <span className="cs-chip">Line running</span>
            <span className="cs-chip quiet">Scripted model</span>
            <span className="cs-actions"><span className="btn primary">Start a ticket</span></span>
          </div>
          <div className="cs-page">
            <p className="cs-kicker"><i />The line is running</p>
            <h1 className="cs-h1">3 tickets wait on a person</h1>
            <p className="cs-sub">6 on the line out of 7 taken. Last move 2 min ago: FACT-7 to awaiting creator.</p>
            <div className="ledger">
              <div className="stat lead"><div className="v">3</div><div className="k">Waiting on a person</div><div className="s">longest: FACT-4, 4 d</div><span className="btn person">Answer FACT-4</span></div>
              <div className="stat"><div className="v">6<small>of 7</small></div><div className="k">On the line</div><div className="s">the rest finished, or left it</div></div>
              <div className="stat"><div className="v">3</div><div className="k">Merged by people</div><div className="s">the factory never merges</div></div>
              <div className="stat"><div className="v">$0.523</div><div className="k">Spent in all</div><div className="s">scorers and improver counted apart</div></div>
            </div>
            <Stage />
          </div>
        </div>
      </div>
      <div className="shot-narrow cs" aria-hidden="true"><Stage /></div>
      <figcaption>The console, on the seeded demo line. Demo data.</figcaption>
    </figure>
  )
}
