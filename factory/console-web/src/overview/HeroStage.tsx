// The hero's signature: the product itself, in depth. Four layers of real interface tell one ticket's story: it comes in,
// the agents write and check it, everything stops at the gate, a person approves, and the pull request is reviewed.
// It is plain DOM in CSS 3D, so the type stays sharp and the theme is the page's own.
//
// Who moves what (one owner per property, so nothing fights):
//   .st-tilt   transform  the pointer (GSAP quickTo)
//   .st-deck   transform  the page's scroll, through --s (0 at the top, 1 when the hero has left); it returns exactly
//   .st-layer  transform  the same --s: the layers part as the deck flattens;  translate + opacity: the entrance, once
//   .st-panel  transform, opacity  the beat (CSS transitions, so a new beat always starts from where things are)
//
// Approve really works: press it at the gate and you are the reviewer. Left alone, the story goes on by itself. The gate
// waits for as long as a pointer or the keyboard is on it, and the clock stops off screen and in a hidden tab.
import { useEffect, useRef, useState } from 'react'
import { gsap } from 'gsap'
import { useGSAP } from '@gsap/react'
import GateBar, { Check } from './GateBar'

type Beat = 'ticket' | 'work' | 'gate' | 'press' | 'done' | 'leave'
const NEXT: Record<Beat, Beat> = { ticket: 'work', work: 'gate', gate: 'press', press: 'done', done: 'leave', leave: 'ticket' }
const HOLD: Record<Beat, number> = { ticket: 1900, work: 4100, gate: 4800, press: 180, done: 3400, leave: 620 }

const CHECKS = ['QA', 'End-to-end', 'Performance', 'Security']
// the change being written, line by line (the example ticket's CSV export)
const CODE = ['def export_csv(tasks, columns):', '    out = StringIO()', '    rows = csv.writer(out)', '    rows.writerow(columns)', '    for task in tasks:', '        rows.writerow(', '            pick(task, columns))', '    return out.getvalue()']

export default function HeroStage() {
  const host = useRef<HTMLDivElement>(null)
  const gate = useRef<HTMLDivElement>(null)
  const seen = useRef(true)
  const calm = useRef(matchMedia('(prefers-reduced-motion: reduce)').matches)
  const [beat, setBeat] = useState<Beat>(calm.current ? 'gate' : 'ticket')

  // the clock: one timeout per beat, counted only while the stage can be seen
  useEffect(() => {
    if (calm.current) return
    let left = HOLD[beat], last = performance.now()
    const id = window.setInterval(() => {
      const now = performance.now(), dt = now - last
      last = now
      if (!seen.current || document.hidden) return
      const g = gate.current
      const keyboard = !!g?.querySelector(':focus-visible')
      if ((beat === 'gate' && (keyboard || g?.matches(':hover'))) || (beat === 'done' && keyboard)) return // someone is deciding
      left -= Math.min(dt, 120)
      if (left <= 0) setBeat(NEXT[beat])
    }, 60)
    return () => clearInterval(id)
  }, [beat])

  useEffect(() => {
    const el = host.current!
    const io = new IntersectionObserver(([e]) => { seen.current = e.isIntersecting; el.toggleAttribute('data-off', !e.isIntersecting) })
    io.observe(el)
    return () => io.disconnect()
  }, [])

  useGSAP(() => {
    const el = host.current!
    const mm = gsap.matchMedia()
    mm.add('(prefers-reduced-motion: no-preference)', () => {
      gsap.fromTo(el, { '--s': 0 }, { '--s': 1, ease: 'none', scrollTrigger: { trigger: el.closest('.hero'), start: 0, end: 'bottom 45%', scrub: true } })
    })
    mm.add('(prefers-reduced-motion: no-preference) and (hover: hover) and (pointer: fine)', () => {
      const tilt = el.querySelector('.st-tilt')
      const rx = gsap.quickTo(tilt, 'rotationX', { duration: 0.9, ease: 'power3.out' }), ry = gsap.quickTo(tilt, 'rotationY', { duration: 0.9, ease: 'power3.out' })
      const move = (e: PointerEvent) => { if (!seen.current) return; ry((e.clientX / innerWidth - 0.5) * 7); rx((0.5 - e.clientY / innerHeight) * 5) }
      const rest = () => { rx(0); ry(0) }
      addEventListener('pointermove', move, { passive: true })
      document.documentElement.addEventListener('pointerleave', rest)
      return () => { removeEventListener('pointermove', move); document.documentElement.removeEventListener('pointerleave', rest) }
    })
    return () => mm.revert()
  }, { scope: host })

  const approved = beat === 'done' || beat === 'leave'

  return (
    <div className="stage" ref={host} data-beat={beat} role="group" aria-label="An example: ticket FACT-12, from the tracker to a reviewed pull request">
      <div className="st-tilt"><div className="st-deck">
        <div className="st-layer st-ticket" aria-hidden="true"><div className="st-panel">
          <p className="st-key">FACT-12</p>
          <p className="st-name">Add CSV export to the task list</p>
        </div></div>
        <div className="st-layer st-code" aria-hidden="true"><div className="st-panel">
          {CODE.map((l, i) => <code key={i} style={{ '--i': i } as React.CSSProperties}>{l}</code>)}
        </div></div>
        <div className="st-layer st-pr"><div className="st-panel">
          <p className="st-title">Pull request</p>
          <ul>
            {CHECKS.map((c, i) => (
              <li key={c} style={{ '--i': i } as React.CSSProperties}>
                <span>{c}</span>
                <span className="st-state"><i aria-hidden="true" /><b><Check /><span className="sr-only">passed</span></b></span>
              </li>
            ))}
          </ul>
        </div></div>
        <div className="st-layer st-gate">
          <GateBar ref={gate} className="st-panel" ask="Waiting on you" settled="Ready to merge" act="Approve" acted="Reviewed" done={approved}
            onAct={() => { if (beat === 'gate') setBeat(calm.current ? 'done' : 'press') }} />
        </div>
      </div></div>
    </div>
  )
}
