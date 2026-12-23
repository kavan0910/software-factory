// How it works, in four chapters. One is on screen at a time: a headline, a sentence, and that chapter's own screen doing
// its one thing. On a wide screen the section holds for less than one screen of scroll and the scroll turns the chapters;
// everywhere else (phones, short windows, people who ask for calm) the tabs do. The chapter is a plain function of the
// scroll position, so going back restores exactly what was there. Every change is a CSS transition from wherever things
// are, so skipping ahead never waits. All fifteen stations, with the lines of blueprint.yaml, sit one click away.
import { useEffect, useRef, useState, type CSSProperties, type KeyboardEvent, type ReactNode } from 'react'
import { gsap } from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { useGSAP } from '@gsap/react'
import { LayoutGroup, MotionConfig, motion } from 'motion/react'
import type Lenis from 'lenis'
import GateBar, { Check } from './GateBar'
import { GROUPS, STATES } from './data'

const HOLD = '(min-width: 960px) and (min-height: 700px) and (prefers-reduced-motion: no-preference)'
/** How much extra scroll the section holds for, in pixels (0 where it does not hold). */
export const heldFor = () => (matchMedia(HOLD).matches ? innerHeight * 0.9 : 0)

const chapterAt = (t: ScrollTrigger) => Math.min(CHAPTERS.length - 1, Math.floor(t.progress * CHAPTERS.length))

const lenisNow = () => (window as unknown as { __lenis?: Lenis }).__lenis
const i = (n: number) => ({ '--i': n }) as CSSProperties

/** Understand: a question, its answer, and the spec waiting for approval. */
function Ask({ on }: { on: boolean }) {
  const [ok, setOk] = useState(false)
  useEffect(() => { if (!on) setOk(false) }, [on])
  return (
    <>
      <div className="hw-card hw-ask">
        <p className="hw-q in" style={i(1)}>Which columns should the file include?</p>
        <p className="hw-a in" style={i(5)}>Only the ones on screen</p>
      </div>
      <GateBar className="in" ask="Spec ready" settled="Building starts" act="Approve" acted="Approved" done={ok} onAct={() => setOk(true)} />
    </>
  )
}

/** Build: four verifiers at once. */
function Verify() {
  return (
    <ul className="hw-card hw-lanes">
      {([['QA', 1.5], ['End-to-end', 2.5], ['Performance', 2.1], ['Security', 1.2]] as const).map(([n, d]) => (
        <li key={n} style={{ '--d': `${d}s` } as CSSProperties}><span>{n}</span><i aria-hidden="true" /><b><Check />Passed</b></li>
      ))}
    </ul>
  )
}

/** Review: the report, and a person who decides. */
function Report({ on }: { on: boolean }) {
  const [ok, setOk] = useState(false)
  useEffect(() => { if (!on) setOk(false) }, [on])
  return (
    <>
      <div className="hw-card hw-report">
        <p className="hw-fig in" style={i(1)}>6 of 6</p>
        <p className="hw-cap in" style={i(2)}><Check />Criteria passed</p>
        <p className="hw-diff in" style={i(4)}><span>+212 −18</span><span>7 tests</span></p>
      </div>
      <GateBar className="in" ask="Waiting on you" settled="On its way" act="Merge" acted="Merged" done={ok} onAct={() => setOk(true)} />
    </>
  )
}

/** Ship: the canary's errors stay under the budget, so the change is released. */
function Canary() {
  return (
    <div className="hw-card hw-canary">
      <p className="hw-status"><span>On a canary</span><b><Check />Released</b></p>
      <div className="hw-plot">
        <p>Error budget 2%</p>
        <svg viewBox="0 0 400 120" preserveAspectRatio="none" aria-hidden="true">
          <path d="M0 96 C30 90 44 74 70 78 S112 102 140 92 S186 58 214 66 S262 98 292 90 S346 78 400 84" />
        </svg>
      </div>
    </div>
  )
}

const CHAPTERS: { name: string; title: string; text: string; scene: (on: boolean) => ReactNode }[] = [
  { name: 'Understand', title: 'It asks before it builds', text: 'At most five short questions, then a spec. No code is written until you approve it.', scene: (on) => <Ask on={on} /> },
  { name: 'Build', title: 'Four checks, all at once', text: 'Tests are written first. Then four agents verify the change in parallel.', scene: () => <Verify /> },
  { name: 'Review', title: 'You have the last word', text: 'The pull request arrives with a report. The factory never merges its own work.', scene: (on) => <Report on={on} /> },
  { name: 'Ship', title: 'It proves itself first', text: 'The change runs on a canary. If errors break the budget, it rolls back on its own.', scene: () => <Canary /> },
]
const N = CHAPTERS.length

export default function HowItWorks() {
  const root = useRef<HTMLElement>(null)
  const pin = useRef<ScrollTrigger | null>(null)
  const goal = useRef<{ n: number; id: number } | null>(null) // a chapter someone picked: it shows at once, the scroll follows
  const tabs = useRef<HTMLDivElement>(null)
  const line = useRef<HTMLDialogElement>(null)
  const [at, setAt] = useState(0)
  const [seen, setSeen] = useState(false) // the first chapter plays when it is first looked at

  useEffect(() => {
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setSeen(true); io.disconnect() } }, { threshold: 0.3 })
    io.observe(root.current!)
    return () => io.disconnect()
  }, [])

  useGSAP(() => {
    const mm = gsap.matchMedia()
    mm.add(HOLD, () => {
      const t = ScrollTrigger.create({
        trigger: root.current, start: 'top 88px', end: () => `+=${heldFor()}`, pin: true, anticipatePin: 1,
        onUpdate: (s) => { if (!goal.current) setAt(chapterAt(s)) },
        onRefresh: (s) => { if (!goal.current) setAt(chapterAt(s)) },
      })
      pin.current = t
      gsap.fromTo('.how-stage', { rotateX: 12, y: 60, transformPerspective: 1400, transformOrigin: '50% 100%' }, { rotateX: 0, y: 0, ease: 'none', scrollTrigger: { trigger: root.current, start: 'top 95%', end: 'top 88px', scrub: true } })
      return () => { t.kill(); pin.current = null }
    })
    return () => mm.revert()
  }, { scope: root })

  const go = (n: number) => {
    setAt(n)
    const t = pin.current
    if (!t) return
    if (goal.current) clearTimeout(goal.current.id)
    // then the scroll is the truth again, wherever the person has taken it meanwhile
    goal.current = { n, id: window.setTimeout(() => { goal.current = null; if (pin.current) setAt(chapterAt(pin.current)) }, 760) }
    const y = t.start + (t.end - t.start) * ((n + 0.5) / N)
    const lenis = lenisNow()
    if (lenis) lenis.scrollTo(y, { duration: 0.6 }); else scrollTo({ top: y })
  }
  useEffect(() => () => { if (goal.current) clearTimeout(goal.current.id) }, [])
  const keys = (e: KeyboardEvent) => {
    const now = goal.current?.n ?? at
    const to = { ArrowRight: now + 1, ArrowLeft: now - 1, Home: 0, End: N - 1 }[e.key]
    if (to === undefined) return
    e.preventDefault()
    const n = (to + N) % N
    go(n)
    tabs.current?.querySelectorAll('button')[n]?.focus({ preventScroll: true })
  }

  const openLine = () => { line.current?.showModal(); lenisNow()?.stop() }

  return (
    <section className="how" id="blueprint" ref={root} aria-labelledby="bp-title">
      <div className="wrap how-in">
        <div className="how-head">
          <h2 id="bp-title" className="split">How it works</h2>
          <MotionConfig reducedMotion="user"><LayoutGroup id="how">
            <div className="how-tabs" role="tablist" aria-label="The four chapters" ref={tabs} onKeyDown={keys}>
              {CHAPTERS.map((c, n) => (
                <button key={c.name} type="button" role="tab" id={`how-t${n}`} aria-selected={n === at} aria-controls={`how-p${n}`} tabIndex={n === at ? 0 : -1} onClick={() => go(n)}>
                  {n === at && <motion.span layoutId="how-pill" className="how-pill" transition={{ type: 'spring', stiffness: 420, damping: 38, mass: 0.8 }} />}
                  {c.name}
                </button>
              ))}
            </div>
          </LayoutGroup></MotionConfig>
        </div>

        <div className="how-stage">
          {CHAPTERS.map((c, n) => {
            const on = n === at && seen
            return (
              <div key={c.name} className="how-chap" role="tabpanel" id={`how-p${n}`} aria-labelledby={`how-t${n}`} data-on={on || undefined} data-side={n < at ? 'past' : n > at ? 'next' : undefined}>
                <div className="how-copy"><h3>{c.title}</h3><p>{c.text}</p></div>
                <div className="how-view">{c.scene(on)}</div>
              </div>
            )
          })}
        </div>

        <button type="button" className="how-more" onClick={openLine}>See all {STATES.length} stations</button>
      </div>

      <dialog ref={line} className="line" aria-labelledby="line-title" data-lenis-prevent="" onClose={() => lenisNow()?.start()} onClick={(e) => { if (e.target === e.currentTarget) e.currentTarget.close() }}>
        <div className="line-in">
          <header>
            <h2 id="line-title">Every station on the line</h2>
            <button type="button" className="line-x" aria-label="Close" onClick={() => line.current?.close()}><svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" /></svg></button>
          </header>
          <p className="line-lead">The orchestrator moves each ticket along <code>stages/blueprint.yaml</code> and rejects any move the file doesn’t declare. <span className="gate-word">Orange</span> marks where a person acts.</p>
          {GROUPS.map(([g, a, b]) => (
            <section key={g} aria-label={g}>
              <h3>{g}</h3>
              <ol start={a + 1}>
                {STATES.slice(a, b).map((s) => (
                  <li key={s.key} data-human={s.human || undefined}>
                    <div><b>{s.name}</b><span>{s.who}</span></div>
                    <p>{s.text}</p>
                    <code>{s.key}: {'{ '}{s.yaml.map(([k, v]) => `${k}: ${v}`).join(', ')}{' }'}</code>
                  </li>
                ))}
              </ol>
            </section>
          ))}
          <p className="line-lead">From any state: <b>blocked</b> after 72h with no reply, <b>escalated</b> after 3 question rounds or 3 failed loops.</p>
        </div>
      </dialog>
    </section>
  )
}
