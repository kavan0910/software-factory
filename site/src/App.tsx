import { useEffect, useLayoutEffect, useRef, useState, type CSSProperties } from 'react'
import AgentNetwork from './hero/AgentNetwork'
import FactoryRun from './hero/FactoryRun'
import Clarify from './sections/Clarify'
import Lifecycle from './sections/Lifecycle'

type Theme = 'light' | 'dark'

const NAV = [
  { href: '#blueprint', label: 'The blueprint' },
  { href: '#team', label: 'The team' },
  { href: '#gates', label: 'Gates' },
  { href: '#learn', label: 'How it learns' },
  { href: '#faq', label: 'FAQ' },
]

// the declared path: each state, its line in stages/blueprint.yaml, and what happens there
const STATES: { name: string; key: string; yaml: [string, string][]; text: string; human?: boolean }[] = [
  { name: 'Intake', key: 'intake', yaml: [['poll', '3m'], ['next', 'clarify']], text: 'The poller picks up a ticket assigned to the Factory Bot. Plain code: no model is called.' },
  { name: 'Clarify', key: 'clarify', yaml: [['agents', '[pm, tpm]'], ['questions', '≤5']], text: 'PM and TPM draft at most five numbered questions, posted as one short comment.' },
  { name: 'Awaiting the creator', key: 'awaiting-creator', yaml: [['gate', 'creator'], ['remind', '24h'], ['block', '72h']], text: 'The ticket creator answers. A reminder goes out at 24 hours; at 72 the ticket is marked blocked.', human: true },
  { name: 'Spec', key: 'spec', yaml: [['agent', 'pm'], ['criteria', 'given/when/then']], text: 'The answers become a spec of 15 lines or fewer, with Given/When/Then acceptance criteria.' },
  { name: 'Approve', key: 'approve', yaml: [['gate', 'creator'], ['command', '/approve']], text: 'The creator replies /approve. No code is written before this; any other reply revises the spec.', human: true },
  { name: 'Plan', key: 'plan', yaml: [['agent', 'lead'], ['writes', 'plan.json']], text: 'The Lead splits the work into subtasks with owners and decides where the blueprint offers a choice.' },
  { name: 'Implement', key: 'implement', yaml: [['agent', 'dev'], ['tests', 'first']], text: 'Dev agents write the tests first, implement in their own worktree, then review their own diff.' },
  { name: 'Verify', key: 'verify', yaml: [['parallel', '[qa, e2e, perf, sec]'], ['sealed', 'yes'], ['retries', '3']], text: 'Four verifiers run at once, plus acceptance scenarios QA sealed from the spec that Dev never saw. A failure sends back only its evidence, up to three times.' },
  { name: 'Report', key: 'report', yaml: [['agent', 'lead'], ['writes', 'report.md']], text: 'The Lead alone writes the report: what each agent did, results per criterion, risks.' },
  { name: 'Pull request', key: 'pull-request', yaml: [['by', 'orchestrator'], ['attach', 'report.md']], text: 'The orchestrator opens the PR with the report attached and links it in Jira.' },
  { name: 'Review', key: 'review', yaml: [['gate', 'reviewer']], text: 'A person reviews and merges. The factory never merges its own work.', human: true },
  { name: 'Deploy', key: 'deploy', yaml: [['to', 'staging'], ['agent', 'release']], text: 'After the merge, the Release agent deploys the change to staging.' },
  { name: 'Canary', key: 'canary', yaml: [['error-budget', '1%'], ['rollback', 'auto']], text: 'The change runs on a canary. If errors break the budget, it rolls back on its own and opens an incident ticket.' },
  { name: 'Released', key: 'released', yaml: [['writes', 'release.md']], text: 'Promoted, with a short release note linked back to the ticket.' },
  { name: 'Monitor', key: 'monitor', yaml: [['days', '14'], ['feeds', '[revert-rate, mttr]']], text: 'For 14 days, reverts, incidents and linked bugs feed the revert-rate and recovery-time metrics and the retro.' },
]

// the route is read in four stretches; who acts at each state
const BP_GROUPS: [string, number, number][] = [['Understand', 0, 5], ['Build', 5, 9], ['Review', 9, 11], ['Ship', 11, 15]]
const BP_WHO = ['The poller, plain code', 'PM and TPM', 'You, the creator', 'PM', 'You, the creator', 'Lead', 'Dev', 'QA, E2E, Perf and Security', 'Lead', 'The orchestrator', 'You, the reviewer', 'Release', 'Release', 'Release', 'Scorers']

// the crew, one row per stretch of the line: who works there, and the file it hands on
const ROSTER: { grp: string; when: string; out: string; rows: [string, string, string][] }[] = [
  { grp: 'Clarify', when: 'before any code', out: 'spec.md', rows: [
    ['PM', 'Finds the ambiguity, writes the spec', 'Sonnet 5.5'],
    ['TPM', 'Sizes the ticket, splits big ones', 'Sonnet 5.5'],
  ] },
  { grp: 'Build', when: 'in its own worktree', out: 'diff + tests', rows: [
    ['Dev ×1–2', 'Tests first, then reviews its own diff', 'Opus 5.5'],
  ] },
  { grp: 'Verify', when: 'all four at once', out: 'results ×4', rows: [
    ['QA', 'Checks each criterion, seals scenarios', 'Sonnet 5.5'],
    ['E2E', 'Playwright specs, with video', 'Sonnet 5.5'],
    ['Perf', 'Fails anything 10% slower', 'Sonnet 5.5'],
    ['Security', 'Reviews the diff for risk', 'Sonnet 5.5'],
  ] },
  { grp: 'Ship and run', when: 'after the merge', out: 'release.md', rows: [
    ['Release', 'Deploys, watches the canary', 'Sonnet 5.5'],
    ['Incident', 'Alert to hot-fix ticket', 'Opus 5.5'],
    ['Charter', 'Holds a goal, never edits code', 'Opus 5.5'],
  ] },
  { grp: 'Score', when: 'after each run', out: 'improvement PRs', rows: [
    ['Scorers ×6', 'Grade every finished run', 'Haiku 5.5'],
    ['Improver', 'Opens PRs against the factory', 'Opus 5.5'],
  ] },
]

const LAYERS = [
  ['00', 'Factory as code', 'factory.yaml, agents, stages, skills, scorers and benchmarks, all versioned in git.'],
  ['01', 'Data and context', 'SQLite state, every transcript under runs/, lessons in a local vector store, a code graph.'],
  ['02', 'Compute', 'One Docker container per ticket, network limited to an allowlist, no secrets inside.'],
  ['03', 'Inference', 'A harness over the Agent SDK and Claude Code; benchmarks set the model for each stage.'],
  ['04', 'Improvement', 'Metrics, six scorers, per-stage benchmarks and an improver that opens PRs.'],
  ['05', 'Orchestration', 'The blueprint as an enforced state graph, rework limits, live steering and handoff.'],
  ['06', 'Access', 'A Jira poller, GitHub PRs, a factory MCP server and CLI, a local console.'],
]

const PHASES = [
  ['0', 2, 'Setup', 'Tools, keys in the Keychain, the pilot app and the factory repo skeleton.'],
  ['1', 5, 'Spine', 'The blueprint engine, the Jira loop, recording and usage telemetry.'],
  ['2', 7, 'Build and verify', 'The agent team takes a ticket to a reviewable PR with a full report.'],
  ['3', 5, 'Improvement loop', 'Metrics, scorers, lessons and the improver agent.'],
  ['4', 4, 'Benchmarks', 'Replay real tickets and compare models on quality.'],
  ['5', 5, 'Console and MCP', 'Runs, Blueprint and Dashboard screens; steer from Claude Code.'],
  ['6', 3, 'Demo readiness', 'Seed runs, a golden demo ticket and a recorded fallback.'],
  ['7', 4, 'Red team', 'A separate team tries to break into a staging copy and files what it finds.'],
  ['8', 4, 'Verification and policy', 'Sealed acceptance scenarios, and hooks on states and tool calls.'],
  ['9', 6, 'Missions and charters', 'Big tickets split into milestones; standing goals that file tickets.'],
  ['10', 6, 'Past the merge', 'Deploy, canary and rollback, the incident lane and outcome metrics.'],
  ['11', 4, 'Everyday operations', 'Chore recipes, commentable artifacts and @factory in pull requests.'],
] as const

const FAQ = [
  ['Does it merge its own pull requests?', 'No. A person reviews and merges every PR. Before any code is written, the ticket creator also approves the spec with /approve, and plans need approval until the factory has earned trust on that repo.'],
  ['Can I steer a run while it’s going?', 'Yes. From the console or any Claude Code session you can send a note that the agent reads at its next turn, pause the run, or hand the worktree over to your own session and resume from the handoff files.'],
  ['Which models does it use?', 'Opus 5.5 for the Lead and Dev, Sonnet 5.5 for the specialists and Haiku 5.5 for scoring. These are starting points: benchmarks on your own past tickets decide the model for each stage.'],
  ['Where does it run?', 'Locally on a Mac for this proof of concept. Only Jira, GitHub and the model API are outside. Agent commands run inside a throwaway container per ticket.'],
  ['What happens to a ticket that’s too big?', 'The TPM sizes every ticket during clarification. One that is too big becomes a mission: the Lead splits it into milestones and child tickets, you approve the split once with /approve-mission, and each child runs the normal line.'],
  ['What does it need from us?', 'A Jira sandbox project with a Factory Bot user, two private GitHub repos (the pilot app and the factory) and an API key for the models.'],
  ['Are these results yet?', 'Not yet. This is the design for a proof of concept. Its numbers will come from seeded runs on the pilot app; the figures quoted from Warp are theirs, from Zach Lloyd’s talk.'],
]

function useTheme(): [Theme, () => void] {
  const [t, setT] = useState<Theme>(() => (document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'))
  const toggle = () => {
    const next: Theme = t === 'dark' ? 'light' : 'dark'
    const apply = () => {
      document.documentElement.dataset.theme = next
      try { localStorage.setItem('sf-theme-v2', next) } catch { /* private window */ }
      setT(next)
      window.dispatchEvent(new Event('sf-theme'))
    }
    // the page changes like a light switch, not a fade of every token
    const d = document as Document & { startViewTransition?: (cb: () => void) => unknown }
    if (d.startViewTransition && !matchMedia('(prefers-reduced-motion: reduce)').matches) d.startViewTransition(apply)
    else apply()
  }
  return [t, toggle]
}

function Mark({ size = 20 }: { size?: number }) {
  // a belt through two stations, ending at the orange gate
  return (
    <svg width={size} height={size} viewBox="0 0 20 20" aria-hidden="true">
      <rect x="1.5" y="11.5" width="17" height="3" rx="1.5" fill="none" stroke="var(--plan)" strokeWidth="1.4" />
      <path d="M5 11.5V6h4v5.5" fill="none" stroke="var(--plan)" strokeWidth="1.4" />
      <path d="M12.5 11.5V5.5" stroke="var(--gate)" strokeWidth="1.6" />
      <circle cx="12.5" cy="4" r="1.7" fill="var(--gate)" />
    </svg>
  )
}

function Arrow() {
  return <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="square" aria-hidden="true"><path d="M4 12h15M13 6l6 6-6 6" /></svg>
}

function Label({ children, person }: { children: string; person?: boolean }) {
  return <p className="label" data-person={person || undefined}><i aria-hidden="true" />{children}</p>
}

export default function App() {
  const [theme, toggleTheme] = useTheme()
  const [menu, setMenu] = useState(false)
  const [scrolled, setScrolled] = useState(false)
  const [current, setCurrent] = useState('')
  const [runKey, setRunKey] = useState(0)

  // ---------- the blueprint walk: scroll moves a ticket through the declared states ----------
  const bpTrackRef = useRef<HTMLDivElement>(null)
  const [bpAt, setBpAt] = useState(0)
  const [bpPinned, setBpPinned] = useState(false)
  useEffect(() => {
    const mq = matchMedia('(min-width: 960px) and (prefers-reduced-motion: no-preference)')
    let raf = 0
    const tick = () => {
      raf = 0
      const t = bpTrackRef.current; if (!t || !mq.matches) return
      const r = t.getBoundingClientRect(); const span = r.height - innerHeight
      const p = span > 0 ? Math.min(0.999, Math.max(0, -r.top / span)) : 0
      setBpAt(Math.floor(p * STATES.length))
    }
    const on = () => { if (!raf) raf = requestAnimationFrame(tick) }
    const apply = () => { setBpPinned(mq.matches); on() }
    apply(); mq.addEventListener('change', apply)
    addEventListener('scroll', on, { passive: true }); addEventListener('resize', on)
    return () => { mq.removeEventListener('change', apply); removeEventListener('scroll', on); removeEventListener('resize', on); cancelAnimationFrame(raf) }
  }, [])
  const jumpTo = (i: number) => {
    const t = bpTrackRef.current; if (!t) return
    if (!bpPinned) { setBpAt(i); return }
    const span = t.offsetHeight - innerHeight
    const y = t.getBoundingClientRect().top + scrollY + span * ((i + 0.5) / STATES.length)
    const lenis = (window as unknown as { __lenis?: { scrollTo: (y: number, o?: object) => void } }).__lenis
    if (lenis) lenis.scrollTo(y, { duration: 0.8 }); else scrollTo({ top: y, behavior: 'smooth' })
  }

  const bpLinesRef = useRef<HTMLOListElement>(null)
  useLayoutEffect(() => {
    const ol = bpLinesRef.current; if (!ol) return
    const li = ol.children[bpAt] as HTMLElement | undefined; const win = ol.parentElement; if (!li || !win) return
    const max = Math.max(0, ol.scrollHeight - win.clientHeight)
    const y = Math.min(max, Math.max(0, li.offsetTop + li.offsetHeight / 2 - win.clientHeight / 2))
    ol.style.transform = `translateY(${-y}px)`
  }, [bpAt])

  // mark the section in view in the nav (aria-current)
  useEffect(() => {
    const els = NAV.map(n => document.getElementById(n.href.slice(1))).filter(Boolean) as HTMLElement[]
    let raf = 0
    const tick = () => {
      raf = 0
      const line = innerHeight * 0.4
      let id = ''
      for (const el of els) { const r = el.getBoundingClientRect(); if (r.top <= line && r.bottom > line) id = el.id }
      setCurrent(id); setScrolled(scrollY > 12)
    }
    const on = () => { if (!raf) raf = requestAnimationFrame(tick) }
    tick()
    addEventListener('scroll', on, { passive: true }); addEventListener('resize', on)
    return () => { removeEventListener('scroll', on); removeEventListener('resize', on) }
  }, [])

  // play the opening after first paint (hero-reveals.md #1, expanding frame)
  useEffect(() => {
    const d = document.documentElement
    if (!d.classList.contains('intro')) return
    const id = requestAnimationFrame(() => requestAnimationFrame(() => d.classList.remove('intro')))
    return () => cancelAnimationFrame(id)
  }, [])

  // reveal once, with a failsafe so nothing can stay hidden
  useEffect(() => {
    const els = [...document.querySelectorAll<HTMLElement>('.reveal')]
    const show = (el: Element) => el.setAttribute('data-in', '')
    if (!('IntersectionObserver' in window)) { els.forEach(show); return }
    const io = new IntersectionObserver(entries => entries.forEach(e => { if (e.isIntersecting) { show(e.target); io.unobserve(e.target) } }), { rootMargin: '0px 0px -10% 0px' })
    els.forEach(el => io.observe(el))
    const fail = setTimeout(() => els.forEach(show), 8000)
    return () => { io.disconnect(); clearTimeout(fail) }
  }, [])

  // the statement: words brighten as they cross a line low in the viewport
  const statementRef = useRef<HTMLParagraphElement>(null)
  useEffect(() => {
    const p = statementRef.current
    if (!p) return
    const words = [...p.querySelectorAll<HTMLElement>('.w')]
    let raf = 0
    const tick = () => { raf = 0; const line = innerHeight * 0.82; for (const w of words) w.toggleAttribute('data-on', w.getBoundingClientRect().top < line) }
    const on = () => { if (!raf) raf = requestAnimationFrame(tick) }
    tick()
    addEventListener('scroll', on, { passive: true }); addEventListener('resize', on)
    return () => { removeEventListener('scroll', on); removeEventListener('resize', on) }
  }, [])

  // mobile menu: lock scroll, close on Escape, link and resize
  useEffect(() => {
    document.documentElement.classList.toggle('menu-open', menu)
    document.body.style.overflow = menu ? 'hidden' : ''
    if (!menu) return
    const esc = (e: KeyboardEvent) => e.key === 'Escape' && setMenu(false)
    const rs = () => innerWidth > 960 && setMenu(false)
    addEventListener('keydown', esc); addEventListener('resize', rs)
    return () => { removeEventListener('keydown', esc); removeEventListener('resize', rs) }
  }, [menu])

  const statement = 'An agent you can’t inspect is a liability. A factory is a system you can measure, steer and improve.'
  const st = STATES[bpAt]
  const totalDays = PHASES.reduce((n, p) => n + p[1], 0)

  return (
    <>
      <header className="nav" data-scrolled={scrolled || undefined}>
        <a className="wordmark" href="#top" aria-label="Software Factory, back to top"><Mark />Software Factory</a>
        <nav aria-label="Primary" className="nav-main">
          <ul className="nav-links" id="nav-links">
            {NAV.map((n, i) => (
              <li key={n.href}><a href={n.href} aria-current={current === n.href.slice(1) ? 'true' : undefined} style={{ '--i': i } as CSSProperties} onClick={() => setMenu(false)}>{n.label}</a></li>
            ))}
            <li className="menu-cta" style={{ '--i': NAV.length } as CSSProperties}><a className="btn btn-primary" href="./plan.html">Read the build plan</a></li>
          </ul>
        </nav>
        <div className="nav-actions">
          <button className="icon-btn" type="button" onClick={toggleTheme} aria-label={theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme'}>
            {theme === 'dark' ? (
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden="true"><circle cx="12" cy="12" r="4" /><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></svg>
            ) : (
              <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5Z" /></svg>
            )}
          </button>
          <a className="btn btn-ghost btn-sm nav-cta" href="./plan.html">Read the build plan</a>
          <button className="icon-btn menu-btn" type="button" aria-controls="nav-links" aria-expanded={menu} aria-label={menu ? 'Close menu' : 'Open menu'} onClick={() => setMenu(m => !m)}>
            <span className="bars" aria-hidden="true"><span /><span /><span /></span>
          </button>
        </div>
      </header>

      <main id="main">
        {/* ---------- hero: one ticket becoming a reviewed PR, worked by the agents ---------- */}
        <section className="hero" id="top" aria-labelledby="hero-title">
          <div className="wrap hero-grid hero-split">
            <div className="hero-copy">
              <h1 id="hero-title">
                <span className="line"><span>Tickets in.</span></span>
                <span className="line quiet"><span>Reviewed PRs out.</span></span>
              </h1>
              <p className="lede">A Jira-driven team of AI agents that clarifies, builds, tests and reports on every ticket. Every step is recorded, and it stops for a person at <a className="gate-link" href="#gates">the gates that matter</a>.</p>
              <div className="actions">
                <a className="btn btn-primary" href="#blueprint">Follow a ticket<Arrow /></a>
                <a className="btn btn-ghost" href="#console">Watch the example run</a>
              </div>
            </div>
            <div className="hero-live">
              <AgentNetwork />
            </div>
          </div>
        </section>

        {/* ---------- statement ---------- */}
        <section className="statement" aria-label="Why a factory">
          <div className="wrap">
            <Label>Why a factory</Label>
            <p ref={statementRef}>
              {statement.split('. ').map((sentence, si, all) => (
                <span key={si} className="sentence">
                  {(si < all.length - 1 ? sentence + '.' : sentence).split(' ').map((w, i) => <span key={i}><span className="w">{w}</span>{' '}</span>)}
                </span>
              ))}
            </p>
          </div>
        </section>

        {/* ---------- the console ---------- */}
        <section className="section console-section" id="console" aria-labelledby="console-title">
          <div className="wrap console-grid">
            <div className="head reveal">
              <Label>The console</Label>
              <h2 id="console-title">Every run, on one&nbsp;screen.</h2>
              <p className="sub">The factory console shows where each ticket is, what it is waiting for and who it is waiting on. One example run, from the Answers gate to a pull&nbsp;request.</p>
              <button className="btn btn-ghost btn-sm replay" type="button" onClick={() => setRunKey(k => k + 1)}><svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M3 12a9 9 0 1 0 3-6.7" /><path d="M3 4v5h5" /></svg>Replay the run</button>
            </div>
            <div className="console-shot" role="img" aria-label="The factory console, an example run: ticket FACT-12 waits at the /approve gate, then moves through plan, build and four verifiers. Perf fails once and passes on the second attempt, and a pull request opens and waits for a reviewer.">
              <div aria-hidden="true"><FactoryRun key={runKey} theme={theme} /></div>
            </div>
          </div>
        </section>

        {/* ---------- problem → answer ---------- */}
        <section className="section why" aria-labelledby="why-title">
          <div className="wrap">
            <div className="head reveal">
              <Label>The problem</Label>
              <h2 id="why-title">Agents are easy to start and hard to trust. The factory makes the work visible.</h2>
            </div>
            <ol className="contrast">
              {[
                ['A black box', 'Every step is recorded', 'Each agent call writes its transcript, tokens and artifacts under ', 'runs/<ticket>/<agent>/<attempt>', ', kept for 90 days.', 'runs/FACT-12/dev/2/transcript.jsonl'],
                ['Output nobody checked', 'Every change is verified four ways', 'QA, end-to-end, performance and security run in parallel. A failure sends back only its evidence, so each retry stays small.', '', '', 'verify: parallel(qa, e2e, perf, security)'],
                ['The same mistakes again', 'Every run makes the next one better', 'Scorers grade each run, lessons are stored and retrieved, and an improver proposes changes to the factory itself.', '', '', 'lessons: live after helping twice'],
              ].map(([was, now, a, code, b, tag], i) => (
                <li key={i} className="c-item reveal lit" style={{ '--i': i } as CSSProperties}>
                  <p className="was"><s>{was}</s></p>
                  <h3>{now}</h3>
                  <p>{a}{code ? <code>{code}</code> : null}{b}</p>
                  <p className="c-tag" aria-hidden="true">{tag}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        {/* ---------- the blueprint: scroll walks a ticket through the declared states ---------- */}
        <section className="bp-section" id="blueprint" aria-labelledby="bp-title" data-pinned={bpPinned || undefined}>
          <div className="bp-track" ref={bpTrackRef}>
            <div className="bp-sticky">
              <div className="wrap panel bp">
                <div className="bp-top">
                  <div>
                    <Label>The blueprint</Label>
                    <h2 id="bp-title">A declared path, not a&nbsp;conversation.</h2>
                  </div>
                  <p className="sub">The orchestrator moves each ticket along <code>stages/blueprint.yaml</code> and rejects any move the file doesn’t declare. <span className="gate-word">Orange</span> is where a person acts.</p>
                </div>

                <div className="bp-route" style={{ '--n': STATES.length, '--at': bpAt } as CSSProperties}>
                  <div className="bp-ticket" aria-hidden="true"><span>FACT-12<em>{st.name}</em></span></div>
                  <ol className="bp-stops" aria-label="States">
                    {STATES.map((s, i) => (
                      <li key={s.key} data-done={i < bpAt || undefined} data-at={i === bpAt || undefined} data-human={s.human || undefined}>
                        <button type="button" onClick={() => jumpTo(i)} aria-label={`${i + 1}. ${s.name}`} aria-current={i === bpAt ? 'step' : undefined} title={s.name}><i /></button>
                      </li>
                    ))}
                  </ol>
                  <div className="bp-fill" aria-hidden="true" />
                  <ol className="bp-groups" aria-hidden="true">
                    {BP_GROUPS.map(([g, a, b]) => <li key={g} style={{ gridColumn: `${a + 1} / ${b + 1}` }} data-on={(bpAt >= a && bpAt < b) || undefined}>{g}</li>)}
                  </ol>
                </div>

                <div className="bp-detail">
                  <div className="bp-card" aria-live="polite">
                    <p className="bp-count"><span>{String(bpAt + 1).padStart(2, '0')}</span> / {STATES.length}<em>{BP_GROUPS.find(([, a, b]) => bpAt >= a && bpAt < b)?.[0]}</em></p>
                    <h3 data-human={st.human || undefined}>{st.name}</h3>
                    <p className="bp-text">{st.text}</p>
                    <p className="bp-who"><span>Who acts</span><b data-human={st.human || undefined}>{BP_WHO[bpAt]}</b></p>
                    <div className="bp-step">
                      <button type="button" className="btn btn-ghost" onClick={() => jumpTo(Math.max(0, bpAt - 1))} disabled={bpAt === 0} aria-label="Previous state">←</button>
                      <button type="button" className="btn btn-ghost" onClick={() => jumpTo(Math.min(STATES.length - 1, bpAt + 1))} disabled={bpAt === STATES.length - 1} aria-label="Next state">→</button>
                    </div>
                  </div>
                  <div className="bp-code" role="group" aria-label="stages/blueprint.yaml">
                    <div className="bp-code-bar"><span className="mono">stages/blueprint.yaml</span><span className="bp-hint">line {bpAt + 1}</span></div>
                    <div className="bp-window">
                      <ol className="bp-lines" ref={bpLinesRef}>
                        {STATES.map((s, i) => (
                          <li key={s.key} data-at={i === bpAt || undefined} data-human={s.human || undefined}>
                            <span className="ln" aria-hidden="true">{i + 1}</span>
                            <span className="k">{s.key}:</span>
                            <span className="v">{'{ '}{s.yaml.map(([k, v], j) => <span key={k}><span className="kk">{k}</span>: <span className={k === 'gate' ? 'g' : 'vv'}>{v}</span>{j < s.yaml.length - 1 ? ', ' : ''}</span>)}{' }'}</span>
                          </li>
                        ))}
                      </ol>
                    </div>
                    <p className="bp-foot">From any state: <b>blocked</b> after 72h with no reply, <b>escalated</b> after 3 question rounds or 3 failed loops.</p>
                  </div>
                </div>
              </div>
            </div>
          </div>
        </section>

        {/* ---------- the team ---------- */}
        <section className="section" id="team" aria-labelledby="team-title">
          <div className="wrap">
            <div className="team-head">
              <div className="head reveal">
                <Label>The team</Label>
                <h2 id="team-title">Specialists hand over files, not chat&nbsp;history.</h2>
                <p className="sub">Each agent starts fresh with a typed input. Every handoff is a file under <code>runs/FACT-12/</code>, so any step can be read, scored or replayed.</p>
              </div>
              <div className="lead-card reveal lit">
                <p className="role"><span className="chip">Lead</span>on Opus 5.5</p>
                <h3>One agent coordinates, and only it&nbsp;reports.</h3>
                <p>Plans the subtasks, decides where the blueprint offers a choice, keeps every specialist on the blueprint and writes the single final report.</p>
              </div>
            </div>
            <ol className="crew-list">
              {ROSTER.map((g, gi) => (
                <li key={g.grp} className="crew-row reveal" style={{ '--i': gi } as CSSProperties}>
                  <div className="crew-stage"><h3>{g.grp}</h3><p>{g.when}</p>{new Set(g.rows.map(r => r[2])).size === 1 ? <small>{g.rows[0][2]}</small> : null}</div>
                  <ul className="crew-agents">
                    {g.rows.map(([who, job, model]) => (
                      <li key={who}><b>{who}</b><span>{job}</span>{new Set(g.rows.map(r => r[2])).size > 1 ? <small>{model}</small> : null}</li>
                    ))}
                  </ul>
                  <p className="crew-out"><span aria-hidden="true">→</span><code>{g.out}</code></p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        {/* ---------- human gates ---------- */}
        <section className="section gates-section" id="gates" aria-labelledby="gates-title">
          <div className="wrap panel">
            <div className="head reveal">
              <Label person>Human gates</Label>
              <h2 id="gates-title">Every gate is owned by a&nbsp;person.</h2>
              <p className="sub">The line stops and a lamp turns orange wherever the factory waits for someone. Approving the spec and the pull request are always there; the question round fades as the factory learns your work, and the plan gate relaxes as it earns trust on a repo.</p>
            </div>
            <ol className="gates">
              {[
                ['Before the spec', 'Answer the questions', 'One comment, at most five numbered questions, and fewer as the factory learns your work. No reply in 24 hours brings a reminder; 72 hours marks it blocked.'],
                ['Before any code', 'Approve the spec', 'The creator replies /approve. Any other reply is treated as feedback and the spec is revised.'],
                ['Before it ships', 'Review the pull request', 'The PR arrives with the Lead’s report: results per criterion, the perf comparison and risks. You merge, or you don’t.'],
              ].map(([when, title, text], i) => (
                <li key={title} className="gate reveal lit" style={{ '--i': i } as CSSProperties}>
                  <span className="lamp" aria-hidden="true" />
                  <p className="when">{when}</p>
                  <h3>{title}</h3>
                  <p>{text.split('/approve').map((part, k, all) => k < all.length - 1 ? <span key={k}>{part}<code>/approve</code></span> : <span key={k}>{part}</span>)}</p>
                </li>
              ))}
            </ol>
            <div className="trust reveal" role="group" aria-labelledby="trust-title">
              <p className="trust-title" id="trust-title">The plan gate, by trust level</p>
              <ol>
                <li><span className="lvl"><i aria-hidden="true" />Level 0, supervised</span><p>Every plan waits for <code>/approve-plan</code>. Where every user and repo starts.</p></li>
                <li><span className="lvl"><i aria-hidden="true" />Level 1, spot-check</span><p>Small plans go ahead after a two-hour veto window, once five plans pass unedited.</p></li>
                <li><span className="lvl"><i aria-hidden="true" />Level 2, autonomous</span><p>Plans are posted for information. The pull request is still the gate.</p></li>
              </ol>
            </div>
          </div>
        </section>

        {/* ---------- learned clarification (Round 5) ---------- */}
        <section className="section" id="clarify" aria-labelledby="clarify-title">
          <div className="wrap">
            <div className="head reveal">
              <Label person>Learned clarification</Label>
              <h2 id="clarify-title">It asks less as it learns your&nbsp;work.</h2>
              <p className="sub">It guesses each answer before asking, and keeps the guess sealed so it can’t sway your reply. Once its guesses keep matching, it stops asking and states assumptions you approve.</p>
            </div>
            <div className="reveal"><Clarify /></div>
            <ul className="cl-levels cl-row reveal">
              <li><span className="cl-lvl" data-lvl="0">C0</span><span>Asks. Where everyone starts.</span></li>
              <li><span className="cl-lvl" data-lvl="1">C1</span><span>Only blocking questions, at 80% right.</span></li>
              <li><span className="cl-lvl" data-lvl="2">C2</span><span>States assumptions instead, at 90% right.</span></li>
            </ul>
            <p className="cl-rule-line reveal">Learned per person and repo. It always asks about sign-in, payments, data deletion and security, and one corrected assumption drops it a level. <code>/ask-me</code> and <code>/no-questions</code> override any ticket.</p>
            <p className="cl-foot reveal">An illustration of the mechanism on the pilot app, not measured results.</p>
          </div>
        </section>

        {/* ---------- learning loops ---------- */}
        <section className="section" id="learn" aria-labelledby="learn-title">
          <div className="wrap learn">
            <div className="learn-copy">
              <div className="head reveal">
                <Label>How it learns</Label>
                <h2 id="learn-title">Three loops, at three&nbsp;speeds.</h2>
                <p className="sub">Only the slowest loop changes the factory, and always through a pull request a person merges.</p>
              </div>
              <ol className="loops">
                <li className="loop reveal" style={{ '--i': 0 } as CSSProperties}>
                  <p className="speed"><i aria-hidden="true" />Within a ticket, in minutes</p>
                  <h3>Fix this ticket.</h3>
                  <p>When verification fails, only the failing evidence goes back to Dev, and it tries again, up to three times.</p>
                </li>
                <li className="loop reveal" style={{ '--i': 1 } as CSSProperties}>
                  <p className="speed"><i aria-hidden="true" />Across tickets, over hours</p>
                  <h3>Remember what worked.</h3>
                  <p>The Lead writes lessons after each ticket. A lesson goes live once approved or after helping twice, and is retired if it never helps.</p>
                </li>
                <li className="loop reveal" style={{ '--i': 2 } as CSSProperties}>
                  <p className="speed"><i aria-hidden="true" />The factory itself, over days</p>
                  <h3>Re-engineer the factory.</h3>
                  <p>Scorers and metrics surface patterns; the improver opens a PR against prompts, skills, the blueprint or model choices. It merges only if a benchmark shows no drop in quality.</p>
                </li>
              </ol>
            </div>
            <figure className="orbits reveal" aria-labelledby="orbits-cap">
              <svg viewBox="-220 -220 440 440" aria-hidden="true">
                <circle r="200" className="ring r3" /><circle r="138" className="ring r2" /><circle r="78" className="ring r1" />
                <g className="orbit o3"><circle cx="0" cy="-200" r="7" className="dot d3" /></g>
                <g className="orbit o2"><circle cx="0" cy="-138" r="7" className="dot d2" /></g>
                <g className="orbit o1"><circle cx="0" cy="-78" r="7" className="dot d1" /></g>
                <rect x="-26" y="-18" width="52" height="36" rx="6" className="core" />
                <text y="5" textAnchor="middle" className="core-t">ticket</text>
                <text x="0" y="-86" textAnchor="middle" className="lbl">retry</text>
                <text x="0" y="-146" textAnchor="middle" className="lbl">lessons</text>
                <text x="0" y="-208" textAnchor="middle" className="lbl">improver PR</text>
              </svg>
              <figcaption id="orbits-cap">One lap each: the inner loop turns in minutes, the middle in hours, the outer in days.</figcaption>
            </figure>
          </div>
        </section>

        {/* ---------- past the pull request (Round 6) ---------- */}
        <section className="section" id="lifecycle" aria-labelledby="lifecycle-title">
          <div className="wrap">
            <div className="head reveal">
              <Label>Past the pull request</Label>
              <h2 id="lifecycle-title">The same line, past the merge and beyond one&nbsp;ticket.</h2>
              <p className="sub">It ships, watches and takes on bigger work, through the same gates.</p>
            </div>
            <Lifecycle />
          </div>
        </section>

        {/* ---------- measured ---------- */}
        <section className="section" aria-labelledby="measure-title">
          <div className="wrap">
            <div className="head reveal">
              <Label>Measured</Label>
              <h2 id="measure-title">Every run is graded. Every default is&nbsp;benchmarked.</h2>
            </div>
            <div className="measure">
              <ul className="scorers reveal" aria-label="The six scorers">
                {[
                  ['Stage compliance', 'Did the run follow the blueprint?'],
                  ['Spec coverage', 'Is every criterion tested?'],
                  ['Redundant tests', 'Does each new test earn its place?'],
                  ['Verbosity', 'Are questions and reports short?'],
                  ['Human feedback', 'What did the reviewer say?'],
                  ['Scope creep', 'Did it do only what was asked?'],
                ].map(([b, q], i) => (
                  <li key={b} className="lit" style={{ '--i': i } as CSSProperties}><b>{b}</b><span>{q}</span></li>
                ))}
              </ul>
              <figure className="scatter reveal lit">
                <svg viewBox="0 0 440 280" role="img" aria-labelledby="sc-t sc-d">
                  <title id="sc-t">Benchmark method: quality against effort per ticket</title>
                  <desc id="sc-d">Past tickets are replayed against variants of the factory. A is the current factory, B uses Sonnet to build, C runs without the test-first skill. The target is the upper left: higher quality for less effort.</desc>
                  <rect x="56" y="16" width="368" height="214" className="sc-frame" />
                  <path d="M56 123h368M240 16v214" className="sc-mid" />
                  <rect x="57" y="17" width="182" height="105" className="sc-win" />
                  <text x="68" y="40" className="sc-t">target</text>
                  <text x="240" y="264" className="sc-ax" textAnchor="middle">effort per ticket →</text>
                  <text x="26" y="123" className="sc-ax" textAnchor="middle" transform="rotate(-90 26 123)">quality →</text>
                  <circle cx="306" cy="64" r="8" className="sc-a" /><text x="306" y="94" className="sc-l" textAnchor="middle">A: current</text>
                  <circle cx="150" cy="64" r="8" className="sc-b" /><text x="150" y="94" className="sc-l" textAnchor="middle">B: Sonnet builds</text>
                  <circle cx="330" cy="166" r="8" className="sc-c" /><text x="330" y="196" className="sc-l dim" textAnchor="middle">C: no test-first skill</text>
                  <path d="M296 64 L162 64" className="sc-arrow" />
                </svg>
                <figcaption>The method, drawn as an illustration rather than results: real past tickets are replayed against variants, and the winner becomes the default through a PR.</figcaption>
              </figure>
            </div>
            <p className="metrics reveal">Factory-wide, it also tracks the revert rate within 14 days, human touches per PR, cycle time per stage, the autonomy ratio (work merged with no human edits beyond the gates), code shelf life and incident recovery time.</p>
            <blockquote className="warp reveal">
              <p>The layer stack follows Zach Lloyd’s talk at AI Engineer Code Summit, “Software Engineering Is Becoming Factory Engineering”. Warp reported 40% more PRs merged over seven weeks and its revert rate falling from 0.80% to 0.24%.</p>
              <footer>Those are Warp’s numbers. This proof of concept will report its own.</footer>
            </blockquote>
          </div>
        </section>

        {/* ---------- safety ---------- */}
        <section className="section" id="safety" aria-labelledby="safety-title">
          <div className="wrap">
            <div className="head reveal">
              <Label>Safety</Label>
              <h2 id="safety-title">Agents reason on the host. Their commands run in a box with no&nbsp;keys.</h2>
            </div>
            <div className="boundary reveal">
              <div className="zone host">
                <p className="tag">The host</p>
                <h3>Holds the keys, writes to Jira and&nbsp;GitHub</h3>
                <ul>
                  <li>Every API key lives in the macOS Keychain; only the orchestrator reads it.</li>
                  <li>Agents return JSON. Only the orchestrator posts comments, changes status and opens PRs.</li>
                  <li>State, runs, lessons and the code graph stay on the host.</li>
                </ul>
              </div>
              <div className="wall" aria-hidden="true"><span>docker exec</span></div>
              <div className="zone box">
                <p className="tag">The container, one per ticket</p>
                <h3>Runs the agents’ commands, then is thrown&nbsp;away</h3>
                <ul>
                  <li>bash, files and tests run here, on a mounted git worktree.</li>
                  <li>No secrets, CPU and memory limits, network limited to PyPI, npm and GitHub.</li>
                  <li>A separate red team attacks a staging copy and files a Critical bug when it gets in.</li>
                </ul>
              </div>
            </div>
          </div>
        </section>

        {/* ---------- layers ---------- */}
        <section className="section" aria-labelledby="layers-title">
          <div className="wrap">
            <div className="head reveal">
              <Label>Architecture</Label>
              <h2 id="layers-title">Seven layers, one repository. Change the repo and you change the&nbsp;factory.</h2>
            </div>
            <ol className="layers reveal">
              {LAYERS.map(([n, t, d]) => <li key={n}><span className="n">{n}</span><span className="t">{t}</span><span className="d">{d}</span></li>)}
            </ol>
          </div>
        </section>

        {/* ---------- phases ---------- */}
        <section className="section" aria-labelledby="phases-title">
          <div className="wrap">
            <div className="head reveal">
              <Label>The build</Label>
              <h2 id="phases-title">Twelve phases, each ending in something you can&nbsp;demo.</h2>
              <p className="sub">About ten to eleven weeks for one engineer working with Claude Code, a rough estimate. Each bar is as long as its phase. Demo readiness (phase 6) runs last, so the demo can show the lifecycle phases.</p>
            </div>
            <ol className="phases reveal" aria-label="Build phases">
              {PHASES.map(([n, days, t, x], i) => (
                <li key={n} className="phase" style={{ '--days': days, '--i': i } as CSSProperties}>
                  <span className="bar" aria-hidden="true" />
                  <p className="ph"><span>Phase {n}</span><span>about {days} days</span></p>
                  <h3>{t}</h3>
                  <p>{x}</p>
                </li>
              ))}
            </ol>
            <p className="sr-only">In total, about {totalDays} working days.</p>
          </div>
        </section>

        {/* ---------- faq ---------- */}
        <section className="section" id="faq" aria-labelledby="faq-title">
          <div className="wrap faq">
            <div className="faq-head reveal">
              <Label>FAQ</Label>
              <h2 id="faq-title">What people ask&nbsp;first.</h2>
              <p className="sub">Everything else, from the data model to the scorers, is in the build plan.</p>
              <a className="btn btn-ghost" href="./plan.html">Read the build plan</a>
            </div>
            <div className="faq-list reveal">
              {FAQ.map(([q, a]) => (
                <details key={q}><summary>{q}</summary><p>{a}</p></details>
              ))}
            </div>
          </div>
        </section>

        {/* ---------- final + footer: one dark block ---------- */}
        <section className="final" aria-labelledby="final-title">
          <div className="wrap">
            <div className="final-card">
              <div className="final-grid">
                <div>
                  <h2 id="final-title" className="reveal">Follow one ticket from Jira to a reviewed pull&nbsp;request.</h2>
                  <div className="actions reveal">
                    <a className="btn btn-primary" href="./plan.html">Read the build plan<Arrow /></a>
                    <a className="btn btn-ghost" href="#console">Watch the example run</a>
                  </div>
                </div>
                <figure className="report reveal lit" aria-labelledby="report-cap">
                  <div className="report-head">
                    <span className="mono">report.md</span>
                    <span>PR #214 · Add CSV export to the task list</span>
                  </div>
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
                <span className="wordmark"><Mark size={22} />Software Factory</span>
                <span>A proof of concept, built on the factory layer stack from Zach Lloyd’s talk (Warp).</span>
                <a href="#top">Back to top</a>
              </footer>
            </div>
          </div>
        </section>
      </main>
    </>
  )
}
