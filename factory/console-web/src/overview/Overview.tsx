import { useRef, useState, type CSSProperties } from 'react'
import { gsap } from 'gsap'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { SplitText } from 'gsap/SplitText'
import { Sieve, Vault } from '@lucasmarkes/hairline/react'
import { useGSAP } from '@gsap/react'
import { Mark } from '../header'
import type { Theme } from '../theme'
import SiteHeader from './SiteHeader'
import HowItWorks, { heldFor } from './HowItWorks'
import HeroStage from './HeroStage'
import Aurora from './Aurora'
import Roll from './Roll'
import Lenis from 'lenis'
import Guardrails from './Guardrails'
import Capabilities from './Capabilities'
import SecurityLab from './SecurityLab'
import { FAQ, LAYERS, STATES } from './data'

gsap.registerPlugin(useGSAP, ScrollTrigger, SplitText)

// The console is served by the same app, beside this page: one server, one port (`factory console --run`).
const CONSOLE_URL = '/console/'

const FAQ_FIRST = 5 // questions shown before "Show more"

const NAV = [
  { href: '#blueprint', label: 'How it works' },
  { href: '#capabilities', label: 'Capabilities' },
  { href: '#guardrails', label: 'Guardrails' },
  { href: '#security', label: 'Security' },
  { href: '#gates', label: 'You decide' },
  { href: '#learn', label: 'How it learns' },
  { href: '#faq', label: 'FAQ' },
]

const STATEMENT = 'An agent you can’t inspect is a liability. A factory is a system you can measure, steer and improve.'

/** A section heading. GSAP SplitText cuts it into masked lines and words when the page loads (the text stays real). */
function Split({ id, children }: { id?: string; children: string }) {
  return <h2 id={id} className="split">{children}</h2>
}

function Arrow() {
  return <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="square" aria-hidden="true"><path d="M4 12h15M13 6l6 6-6 6" /></svg>
}

/** A section's name: a small dot and the label. The dot is orange only where a person acts. */
function Kicker({ children, person }: { children: string; person?: boolean }) {
  return <p className="kicker" data-person={person || undefined}><i aria-hidden="true" />{children}</p>
}

export default function Overview({ theme, setTheme }: { theme: Theme; setTheme: (t: Theme) => void }) {
  const page = useRef<HTMLDivElement>(null)
  const [current, setCurrent] = useState('')
  const [allFaq, setAllFaq] = useState(false)
  const moreFaq = () => {
    setAllFaq(true)
    requestAnimationFrame(() => {
      document.querySelectorAll<HTMLElement>('.faq-list summary')[FAQ_FIRST]?.focus({ preventScroll: true }) // the button is gone: carry on at the first new question
      ScrollTrigger.refresh()
    })
  }

  useGSAP(() => {
    const root = page.current!
    const q = <T extends Element>(s: string) => [...root.querySelectorAll<T>(s)]

    // ----- the hero opening: the intro class is set by index.html's harness; play it after first paint -----
    const d = document.documentElement
    if (d.classList.contains('intro')) {
      requestAnimationFrame(() => requestAnimationFrame(() => d.classList.remove('intro')))
    }

    const mm = gsap.matchMedia()

    // ----- smooth scroll: one clock for Lenis and ScrollTrigger (people who ask for calm keep native scrolling) -----
    mm.add('(prefers-reduced-motion: no-preference)', () => {
      const lenis = new Lenis({ lerp: 0.1, wheelMultiplier: 0.95, anchors: true })
      ;(window as unknown as { __lenis?: Lenis }).__lenis = lenis
      lenis.on('scroll', ScrollTrigger.update)
      const tick = (t: number) => lenis.raf(t * 1000)
      gsap.ticker.add(tick)
      gsap.ticker.lagSmoothing(0)
      return () => { gsap.ticker.remove(tick); lenis.destroy(); delete (window as unknown as { __lenis?: Lenis }).__lenis }
    })

    // ----- reading progress: a hairline across the top, scrubbed by the page -----
    gsap.to('.progress i', { scaleX: 1, ease: 'none', scrollTrigger: { start: 0, end: 'max', scrub: 0.2 } })

    // ----- entrances: every block arrives once, in reading order, 60ms apart -----
    ScrollTrigger.batch(q('.rv'), {
      start: 'top 90%', once: true, interval: 0.08,
      onEnter: (els) => els.forEach((el, i) => {
        const e = el as HTMLElement
        e.style.transitionDelay = `${Math.min(i, 6) * 70}ms`
        e.setAttribute('data-in', '')
        // a card that tilts with the pointer owns its transform once it has arrived
        if (e.classList.contains('tilt')) window.setTimeout(() => { e.classList.remove('rv'); e.style.transitionDelay = '' }, 1300)
      }),
    })
    const fail = window.setTimeout(() => q('.rv').forEach((el) => el.setAttribute('data-in', '')), 9000)

    // ----- which section is on screen: the nav marks it -----
    NAV.forEach((n) => {
      const el = document.getElementById(n.href.slice(1))
      if (el) ScrollTrigger.create({ trigger: el, start: 'top 45%', end: () => `bottom+=${n.href === '#blueprint' ? heldFor() : 0} 45%`, onToggle: (s) => setCurrent((c) => (s.isActive ? n.href.slice(1) : c === n.href.slice(1) ? '' : c)) })
    })

    // ----- scroll-linked layers, only for people who have not asked for calm -----
    mm.add('(prefers-reduced-motion: no-preference)', () => {
      // atmosphere: the hero's drafting grid drifts slower than the page
      gsap.to('.aurora', { yPercent: 18, ease: 'none', scrollTrigger: { trigger: '.hero', start: 'top top', end: 'bottom top', scrub: true } })
      // the statement: each word fills in as it crosses the reading line
      gsap.fromTo('.statement .w', { opacity: 0.5, y: 26 }, { opacity: 1, y: 0, ease: 'none', stagger: 0.12,
        scrollTrigger: { trigger: '.statement', start: 'top 78%', end: 'bottom 52%', scrub: true } })
      // the gates: a line draws across them as you scroll, and each lamp lights when the line reaches it
      const gatesEl = q<HTMLElement>('.gates')[0]
      if (gatesEl) {
        const gs = q<HTMLElement>('.gate')
        ScrollTrigger.create({ trigger: gatesEl, start: 'top 78%', end: 'bottom 55%', scrub: true,
          onUpdate: (t) => { gatesEl.style.setProperty('--p', String(t.progress)); gs.forEach((g, i) => g.toggleAttribute('data-lit', t.progress > (i + 0.35) / gs.length)) } })
      }
      // the boundary wall draws down between host and container
      gsap.fromTo('.wall i', { scaleY: 0 }, { scaleY: 1, ease: 'none', transformOrigin: 'top', scrollTrigger: { trigger: '.boundary', start: 'top 75%', end: 'center 55%', scrub: true } })
    })
    mm.add('(prefers-reduced-motion: reduce)', () => { q('.gate').forEach((g) => g.setAttribute('data-lit', '')) })

    // ----- more scroll motion (people who ask for calm get none of it) -----
    mm.add('(prefers-reduced-motion: no-preference)', () => {
      const lenis = (window as unknown as { __lenis?: Lenis }).__lenis

      // hero: the copy leaves as one block, a little faster than the page, so the panels beside it gain depth. It moves
      // on the CSS `translate` property: `transform` belongs to the entrance transitions, and sharing it made scrolling back lag.
      gsap.fromTo('.hero-in', { '--hy': '0px' }, { '--hy': '-90px', ease: 'none', scrollTrigger: { trigger: '.hero', start: 'top top', end: 'bottom top', scrub: true, invalidateOnRefresh: true } })
      // the figures count up once, as the opening finishes
      q<HTMLElement>('.stats dd').forEach((dd, i) => {
        const to = Number(dd.textContent)
        if (!Number.isFinite(to)) return
        gsap.fromTo(dd, { textContent: 0 }, { textContent: to, duration: 1.6, delay: 1.5 + i * 0.12, ease: 'power3.out', snap: { textContent: 1 } })
      })

      // marquee: two rows run against each other; your scroll speed pushes them faster and leans them (jelly scroll)
      const rows = q<HTMLElement>('.mq-track')
      if (rows.length) {
        const loops = rows.map((r) => gsap.fromTo(r, { xPercent: r.dataset.rev ? -50 : 0 }, { xPercent: r.dataset.rev ? 0 : -50, duration: 64, ease: 'none', repeat: -1 }))
        const sks = rows.map((r) => gsap.quickTo(r, 'skewX', { duration: 0.5, ease: 'power3.out' }))
        let v = 0
        const onScroll = (l: Lenis) => { v = l.velocity }
        lenis?.on('scroll', onScroll)
        const tick = () => {
          const k = Math.max(-14, Math.min(14, v))
          loops.forEach((l) => l.timeScale(1 + Math.abs(k) * 0.7))
          sks.forEach((f, i) => f(-k * (i ? -0.7 : 0.7)))
          v *= 0.9
        }
        gsap.ticker.add(tick)
        return () => { gsap.ticker.remove(tick); lenis?.off('scroll', onScroll); loops.forEach((l) => l.kill()) }
      }
    })

    // ----- text: SplitText headings (masked lines, words rise and turn), and the hero's line blurs in word by word -----
    mm.add('(prefers-reduced-motion: no-preference)', () => {
      q<HTMLElement>('.split').forEach((h) => {
        SplitText.create(h, {
          type: 'lines,words', mask: 'lines', autoSplit: true,
          onSplit: (self) => gsap.from(self.words, { yPercent: 118, rotate: 7, transformOrigin: '0% 100%', duration: 1.1, ease: 'expo.out', stagger: 0.055,
            scrollTrigger: { trigger: h, start: 'top 88%', once: true } }),
        })
      })
      const lede = q<HTMLElement>('.hero .lede')[0]
      if (lede) SplitText.create(lede, { type: 'words', aria: 'none', autoSplit: true, onSplit: (self) => gsap.from(self.words, { opacity: 0, filter: 'blur(10px)', y: 12, duration: 0.9, ease: 'power3.out', stagger: 0.035, delay: 0.7 }) })
    })

    mm.add('(prefers-reduced-motion: no-preference)', () => {
      // capabilities: the panel tips up flat as it arrives, while the tabs slide in from the side
      const caps = { trigger: '.caps', start: 'top 98%', end: 'top 55%', scrub: 0.6 }
      gsap.fromTo('.caps-panels', { rotateX: 18, y: 90, scale: 0.95, transformPerspective: 1200, transformOrigin: '50% 100%' }, { rotateX: 0, y: 0, scale: 1, ease: 'none', scrollTrigger: caps })
      gsap.fromTo('.caps-tabs', { x: -50 }, { x: 0, ease: 'none', scrollTrigger: { ...caps } })

      // safety: the host and the container slide together while the wall draws between them
      q<HTMLElement>('.zone').forEach((z, i) => gsap.fromTo(z, { '--zx': `${i ? 90 : -90}px` }, { '--zx': '0px', ease: 'none', scrollTrigger: { trigger: '.boundary', start: 'top 92%', end: 'top 45%', scrub: 0.8 } }))

      // the sign-off: the dark band opens from a rounded card to the full width
      gsap.fromTo('.final', { clipPath: 'inset(0 0 0 round 56px 56px 0 0)' }, { clipPath: 'inset(0 0 0 round 0px 0px 0 0)', ease: 'none', scrollTrigger: { trigger: '.final', start: 'top 98%', end: 'top 30%', scrub: true } })

      // the band's light follows the cursor
      const band = q<HTMLElement>('.final')[0]
      if (band && matchMedia('(hover: hover)').matches) {
        const mv = (e: PointerEvent) => { const r = band.getBoundingClientRect(); band.style.setProperty('--fx', String((e.clientX - r.left) * 0.25)); band.style.setProperty('--fy', String((e.clientY - r.top) * 0.18)) }
        band.addEventListener('pointermove', mv)
        return () => band.removeEventListener('pointermove', mv)
      }
    })

    // ----- pointer layer (hover-capable devices): the primary buttons lean toward the cursor -----
    mm.add('(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)', () => {
      const off: (() => void)[] = []
      q<HTMLElement>('.magnet').forEach((b) => {
        const x = gsap.quickTo(b, 'x', { duration: 0.4, ease: 'power3.out' }), y = gsap.quickTo(b, 'y', { duration: 0.4, ease: 'power3.out' })
        const move = (e: PointerEvent) => { const r = b.getBoundingClientRect(); x((e.clientX - (r.left + r.width / 2)) * 0.18); y((e.clientY - (r.top + r.height / 2)) * 0.28) }
        const leave = () => { x(0); y(0) }
        b.addEventListener('pointermove', move); b.addEventListener('pointerleave', leave)
        off.push(() => { b.removeEventListener('pointermove', move); b.removeEventListener('pointerleave', leave) })
      })
      // cards lean toward the cursor, in perspective, and a sheen follows it (max 5 degrees; interruptible by nature)
      q<HTMLElement>('.tilt').forEach((c) => {
        const rx = gsap.quickTo(c, 'rotationX', { duration: 0.5, ease: 'power3.out' }), ry = gsap.quickTo(c, 'rotationY', { duration: 0.5, ease: 'power3.out' })
        let armed = false
        const move = (e: PointerEvent) => { if (c.classList.contains('rv')) return; if (!armed) { armed = true; gsap.set(c, { transformPerspective: 900, transformOrigin: '50% 50%' }) }; const r = c.getBoundingClientRect(); const px = (e.clientX - r.left) / r.width - 0.5, py = (e.clientY - r.top) / r.height - 0.5; ry(px * 12); rx(-py * 12) }
        const leave = () => { rx(0); ry(0) }
        c.addEventListener('pointermove', move); c.addEventListener('pointerleave', leave)
        off.push(() => { c.removeEventListener('pointermove', move); c.removeEventListener('pointerleave', leave) })
      })
      return () => off.forEach((f) => f())
    })

    // fonts change line breaks, and with them every trigger's position
    // fonts, split text and the figures all change heights after the first measure: measure again
    const again = () => ScrollTrigger.refresh()
    document.fonts.ready.then(again)
    addEventListener('load', again)
    const t1 = window.setTimeout(again, 900), t2 = window.setTimeout(again, 2600)
    return () => { clearTimeout(fail); clearTimeout(t1); clearTimeout(t2); removeEventListener('load', again); mm.revert() }
  }, { scope: page })

  return (
    <div ref={page} className="landing">
      <a className="skip" href="#main">Skip to content</a>
      <SiteHeader nav={NAV} current={current} theme={theme} setTheme={setTheme} />
      <div className="progress" aria-hidden="true"><i /></div>

      <main id="main">
        {/* ---------- 1. the hero: one ticket travelling the declared line ---------- */}
        <section className="hero" id="top" aria-labelledby="hero-title">
          <div className="aurora" aria-hidden="true"><Aurora /></div>
          <div className="wrap hero-in">
            <h1 id="hero-title">
              <span className="ln"><span>Tickets in</span></span>
              <span className="ln soft"><span>Reviewed PRs out</span></span>
            </h1>
            <p className="lede">A team of AI agents that works every ticket along a declared line, and stops for a person at the three gates that matter. A proof of concept: a person reviews every PR.</p>
            <div className="actions">
              <a className="btn btn-primary magnet" href={CONSOLE_URL}><Roll>Open the console</Roll><Arrow /></a>
              <a className="btn btn-ghost" href="#blueprint"><Roll>Follow a ticket</Roll></a>
            </div>
            <HeroStage />
            <dl className="stats" aria-label="At a glance">
              <div><dt>Stations on the line</dt><dd>{STATES.length}</dd></div>
              <div><dt>Agents on the team</dt><dd>19</dd></div>
              <div data-person><dt>Gates a person owns</dt><dd>3</dd></div>
            </dl>
          </div>
        </section>

        {/* ---------- a marquee of the stations: it runs faster and leans with your scroll ---------- */}
        <section className="marquee" aria-hidden="true">
          {[false, true].map((rev) => (
            <div className="mq-track" data-rev={rev || undefined} key={String(rev)}>
              {[0, 1].map((k) => (
                <ul key={k}>{(rev ? [...STATES].reverse() : STATES).map((st2) => <li key={st2.key} data-human={st2.human || undefined}>{st2.name}<i /></li>)}</ul>
              ))}
            </div>
          ))}
        </section>

        {/* ---------- 2. the argument, read at scroll pace ---------- */}
        <section className="statement" aria-label="Why a factory">
          <div className="wrap">
            <Kicker>Why a factory</Kicker>
            <p>{STATEMENT.split(' ').map((w, i) => <span key={i}><span className="w">{w}</span>{' '}</span>)}</p>
          </div>
        </section>

        {/* ---------- 3. how it works: four chapters, one at a time ---------- */}
        <HowItWorks />

        {/* ---------- 4. the register: every capability, once ---------- */}
        <section className="section" id="capabilities" aria-labelledby="cap-title">
          <div className="wrap">
            <div className="head rv">
              <Kicker>Capabilities</Kicker>
              <Split id="cap-title">Thirty-two things the line&nbsp;does</Split>
              <p className="sub">Each one is declared in the repository, recorded in the run store and visible in the console. A mark in <span className="gate-word">orange</span> means a person decides there.</p>
            </div>
            <Capabilities />
          </div>
        </section>

        {/* ---------- 5. guardrails and knowledge ---------- */}
        <section className="section" id="guardrails" aria-labelledby="guard-title">
          <div className="wrap">
            <div className="head head-fig rv">
              <figure className="hl" aria-label="A stack of three sieves: move the pointer to lift one clear of the stack"><Sieve play intensity={0.7} /></figure>
              <Kicker>Guardrails and knowledge</Kicker>
              <Split id="guard-title">Private by default, informed by your&nbsp;docs</Split>
              <p className="sub">Personal data in tickets, answers and documents is masked before a model sees them, and the documents you upload are retrieved as background, so the questions and the spec use your own terms.</p>
            </div>
            <div className="rv"><Guardrails /></div>
          </div>
        </section>

        {/* ---------- the Security Lab: a change attacked beside main ---------- */}
        <section className="section" id="security" aria-labelledby="lab-title">
          <div className="wrap">
            <div className="head rv">
              <Kicker>Security Lab</Kicker>
              <Split id="lab-title">It attacks the change before you review&nbsp;it</Split>
              <p className="sub">A scanner tells you what might be wrong. The factory tries it: the same attack on main and on the change, in a copy that is thrown away afterwards.</p>
            </div>
            <div className="rv"><SecurityLab /></div>
          </div>
        </section>

        {/* ---------- 6. the three gates ---------- */}
        <section className="section" id="gates" aria-labelledby="gates-title">
          <div className="wrap">
            <div className="head rv">
              <Kicker person>You decide</Kicker>
              <Split id="gates-title">Every gate is owned by a&nbsp;person</Split>
              <p className="sub">The line stops and a lamp turns orange wherever the factory waits for someone. Approving the spec and the pull request are always there; the question round fades as the factory learns your work, and the plan gate relaxes as it earns trust on a repo.</p>
            </div>
            <ol className="gates">
              {[
                ['Before the spec', 'Answer the questions', 'One comment, at most five numbered questions, and fewer as the factory learns your work. No reply in 24 hours brings a reminder; 72 hours marks it blocked.'],
                ['Before any code', 'Approve the spec', 'The creator replies /approve. Any other reply is treated as feedback and the spec is revised.'],
                ['Before it ships', 'Review the pull request', 'The PR arrives with the Lead’s report: results per criterion, the perf comparison and risks. You merge, or you don’t.'],
              ].map(([when, title, text], i) => (
                <li key={title} className="gate rv" style={{ '--i': i } as CSSProperties}>
                  <span className="lamp" aria-hidden="true" />
                  <p className="when">{when}</p>
                  <h3>{title}</h3>
                  <p>{text.split('/approve').map((part, k, all) => k < all.length - 1 ? <span key={k}>{part}<code>/approve</code></span> : <span key={k}>{part}</span>)}</p>
                </li>
              ))}
            </ol>
            <div className="trust rv" role="group" aria-labelledby="trust-title">
              <p className="trust-title" id="trust-title">The plan gate, by trust level</p>
              <ol>
                <li><span className="lvl">L0</span><div><b>Supervised</b><p>Every plan waits for <code>/approve-plan</code>. Where every user and repo starts.</p></div></li>
                <li><span className="lvl">L1</span><div><b>Spot-check</b><p>Small plans go ahead after a two-hour veto window, once five plans pass unedited.</p></div></li>
                <li><span className="lvl">L2</span><div><b>Autonomous</b><p>Plans are posted for information, unless one touches a temporary decision or another risk that needs you. The pull request is still the gate.</p></div></li>
              </ol>
            </div>
          </div>
        </section>

        {/* ---------- 7. how it learns, and what it measures ---------- */}
        <section className="section" id="learn" aria-labelledby="learn-title">
          <div className="wrap">
            <div className="head rv">
              <Kicker>How it learns</Kicker>
              <Split id="learn-title">It learns at three speeds, and every run is&nbsp;graded</Split>
              <p className="sub">Only the slowest loop changes the factory, and always through a pull request a person merges.</p>
            </div>
            <ol className="speeds">
              {[
                ['Minutes', 'Within a ticket', 'Fix this ticket.', 'When verification fails, only the failing evidence goes back to Dev, up to three times.'],
                ['Hours', 'Across tickets', 'Remember what worked.', 'The Lead writes lessons after each ticket; a lesson goes live once it helps, and retires when it stops helping.'],
                ['Days', 'The factory itself', 'Improve the factory.', 'Repeated low scores become an improver pull request, checked against a benchmark before anyone sees it.'],
              ].map(([unit, speed, h, p], i) => (
                <li key={h} className="speed rv" style={{ '--i': i, '--w': `${[18, 52, 100][i]}%` } as CSSProperties}>
                  <p className="meas"><span>{speed}</span><em>{unit}</em></p>
                  <i className="bar" aria-hidden="true" />
                  <h3>{h}</h3>
                  <p>{p}</p>
                </li>
              ))}
            </ol>
            <ul className="scorers rv" aria-label="The eight scorers">
              {[['Stage compliance', 'Did the run follow the blueprint?'], ['Spec coverage', 'Is every criterion tested?'], ['Redundant tests', 'Does each new test earn its place?'], ['Verbosity', 'Are questions and reports short?'], ['Human feedback', 'What did the reviewer say?'], ['Scope creep', 'Did it do only what was asked?'], ['Pattern conformance', 'Does it follow the repo’s habits?'], ['Assumption accuracy', 'Were its guesses right?']].map(([b, q]) => (
                <li key={b}><b>{b}</b><span>{q}</span></li>
              ))}
            </ul>
          </div>
        </section>

        {/* ---------- 8. the boundary ---------- */}
        <section className="section" id="safety" aria-labelledby="safety-title">
          <div className="wrap">
            <div className="head head-fig rv">
              <figure className="hl" aria-label="A vault door: move the pointer across it to turn the dial"><Vault intensity={0.6} /></figure>
              <Kicker>Safety</Kicker>
              <Split id="safety-title">Agents reason on the host. Their commands run in a box with no&nbsp;keys</Split>
            </div>
            <div className="boundary">
              <div className="zone lit rv">
                <p className="tag">The host</p>
                <h3>Holds the keys, writes to the tracker and&nbsp;GitHub</h3>
                <ul>
                  <li>Every API key lives in the macOS Keychain; only the orchestrator reads it.</li>
                  <li>Agents return JSON. Only the orchestrator posts comments, changes status and opens PRs.</li>
                  <li>Personal data in tickets, answers and documents is masked before it leaves for a model.</li>
                  <li>State, runs, lessons, documents and the code graph stay on the host.</li>
                </ul>
              </div>
              <div className="wall" aria-hidden="true"><i /><span>docker exec</span></div>
              <div className="zone lit rv">
                <p className="tag">The container, one per ticket</p>
                <h3>Runs the agents’ commands, then is thrown&nbsp;away</h3>
                <ul>
                  <li>bash, files and tests run here, on a mounted git worktree.</li>
                  <li>No secrets, CPU and memory limits, network limited to PyPI, npm and GitHub.</li>
                  <li>The red team’s target is a container too: a copy of the app with made-up accounts, deleted afterwards.</li>
                </ul>
              </div>
            </div>
          </div>
        </section>

        {/* ---------- 9. faq ---------- */}
        <section className="section" id="faq" aria-labelledby="faq-title">
          <div className="wrap faq">
            <div className="faq-head rv">
              <Kicker>FAQ</Kicker>
              <Split id="faq-title">What people ask&nbsp;first</Split>
              <p className="sub">Everything else, from the data model to the scorers, is in the build plan.</p>
              <a className="btn btn-ghost" href="/plan.html"><Roll>Read the build plan</Roll></a>
            </div>
            <div className="faq-list rv">
              {FAQ.slice(0, allFaq ? undefined : FAQ_FIRST).map(([q, a]) => <details key={q}><summary>{q}</summary><p>{a}</p></details>)}
              {allFaq ? (
                <details>
                  <summary>How is it built?</summary>
                  <p>Seven layers in one repository. Change the repo and you change the factory.</p>
                  <ol className="faq-rows">{LAYERS.map(([n, t, d]) => <li key={n}><span className="n">{n}</span><b>{t}</b><span>{d}</span></li>)}</ol>
                </details>
              ) : (
                <button type="button" className="btn btn-ghost faq-more" onClick={moreFaq}><Roll>{`Show ${FAQ.length + 1 - FAQ_FIRST} more questions`}</Roll></button>
              )}
            </div>
          </div>
        </section>

        {/* ---------- 10. sign-off ---------- */}
        <section className="final" aria-labelledby="final-title">
          <div className="wrap">
            <div className="signoff">
              <h2 id="final-title" className="rv">Follow one ticket to a reviewed pull&nbsp;request</h2>
              <div className="actions rv">
                <a className="btn btn-primary magnet" href={CONSOLE_URL}><Roll>Open the console</Roll><Arrow /></a>
                <a className="btn btn-ghost" href="/plan.html"><Roll>Read the build plan</Roll></a>
              </div>
              <figure className="report tilt rv lit" aria-labelledby="report-cap">
                <div className="report-head"><span className="mono">report.md</span><span>PR #214 · Add CSV export to the task list</span></div>
                <table>
                  <caption id="report-cap" className="sr-only">Example Lead report for ticket FACT-12: what each agent did</caption>
                  <thead><tr><th scope="col">Agent</th><th scope="col">Attempts</th><th scope="col">Result</th></tr></thead>
                  <tbody>
                    <tr><td>PM + TPM</td><td>1</td><td>Spec approved, 6 criteria</td></tr>
                    <tr><td>Lead</td><td>1</td><td>plan.json, 3 subtasks</td></tr>
                    <tr><td>Dev</td><td>2</td><td>+212 −18, 7 tests</td></tr>
                    <tr><td>QA, E2E, Perf, Security</td><td>2</td><td><span className="pass-word">All passing</span></td></tr>
                  </tbody>
                </table>
                <figcaption><span className="pass-word">6 of 6 acceptance criteria passed.</span> <span className="gate-word">Waiting on a reviewer.</span> An example of the report the Lead attaches to every PR.</figcaption>
              </figure>
            </div>
            <footer className="foot">
              <span className="wordmark"><Mark size={20} />Software Factory</span>
              <span>A proof of concept, built on the factory layer stack from Zach Lloyd’s talk (Warp).</span>
              <a href="#top">Back to top</a>
            </footer>
          </div>
        </section>
      </main>
    </div>
  )
}
