// The hero: the factory line as a control board.
//
// Seven stations - Jira, PM + TPM, you, Dev ×2, four verifiers, a reviewer, main - sit on one
// line. Tickets ride the track between them and queue inside a station without overlapping.
// The Lead routes work from above: on every handoff a dot runs down its route to the station.
// Amber stations wait on a person. When a verifier fails, the ticket goes back to Dev along the
// return arc carrying only the failing evidence, and comes back as attempt 2.
//
// Agents are instruments, not characters: a role monogram with a status lamp.
// A seeded simulation (same every visit), one clock, paused off screen; reduced motion shows the
// seeded still. Wide screens draw an SVG board; phones get a compact list of the same state.
import { useEffect, useRef, useState } from 'react'
import './agent-network.css'

type Tone = 'plan' | 'gate' | 'pass'
type Stage = { id: string; name: string; who: string[]; human?: boolean; io?: 'in' | 'out'; tone: Tone; hold: [number, number]; cap: number; verb: string }
const STAGES: Stage[] = [
  { id: 'jira', name: 'Jira', who: [], io: 'in', tone: 'plan', hold: [1.4, 2.2], cap: 1, verb: 'picked up from Jira' },
  { id: 'clarify', name: 'PM + TPM', who: ['PM', 'TPM'], tone: 'plan', hold: [2.6, 3.6], cap: 2, verb: 'PM and TPM draft the questions and the spec' },
  { id: 'you', name: 'You', who: ['You'], human: true, tone: 'gate', hold: [3.0, 4.4], cap: 9, verb: 'waits on you: answers, then /approve' },
  { id: 'build', name: 'Dev ×2', who: ['Dev', 'Dev'], tone: 'plan', hold: [2.8, 3.8], cap: 2, verb: 'Dev writes the tests first, then the diff' },
  { id: 'verify', name: 'Verifiers', who: ['QA', 'E2E', 'Perf', 'Sec'], tone: 'plan', hold: [2.4, 3.2], cap: 2, verb: 'QA, E2E, Perf and Security run at once' },
  { id: 'review', name: 'Reviewer', who: ['Reviewer'], human: true, tone: 'gate', hold: [3.0, 4.2], cap: 9, verb: 'PR opened with the report, waits on a reviewer' },
  { id: 'merged', name: 'main', who: [], io: 'out', tone: 'pass', hold: [1.6, 1.6], cap: 99, verb: 'merged' },
]
const VERIFY = 4, BUILD = 3, LAST = STAGES.length - 1
const MOVE = 1.25          // seconds for a handoff along the track
const CHECKS = ['QA', 'E2E', 'Perf', 'Security']

// seeded randomness: the board plays the same shift on every visit
function mulberry32(a: number) {
  return () => { a |= 0; a = (a + 0x6d2b79f5) | 0; let t = Math.imul(a ^ (a >>> 15), 1 | a); t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t; return ((t ^ (t >>> 14)) >>> 0) / 4294967296 }
}

type T = { id: number; stage: number; from: number; hold: number; t: number; moving: boolean; back: boolean; attempt: number }
type Pulse = { stage: number; t: number }
type Sim = { tickets: T[]; pulses: Pulse[]; next: number; merged: number; log: string; route: string; rng: () => number; failed: { check: number; ticket: number } | null }

const seed = (): Sim => ({
  tickets: ([[18, 0, 0.9], [17, 1, 1.4], [16, 2, 1.8], [15, 2, 3.4], [14, 3, 1.2], [13, 4, 2.0], [12, 5, 2.6], [11, 6, 0.6]] as const)
    .map(([id, stage, hold]) => ({ id, stage, from: stage, hold, t: 1, moving: false, back: false, attempt: id === 13 ? 2 : 1 })),
  pulses: [], next: 19, merged: 0, rng: mulberry32(20261209), failed: null,
  log: 'FACT-13 · attempt 2: the four verifiers run again', route: 'FACT-14 → Dev',
})

// ---------------------------------------------------------------- wide board geometry (SVG units)
const W = 1280, H = 508
const COL = (i: number) => 98 + i * 180.7
const CARD = { y: 150, h: 234, w: 162 }
const TRACK = 424, BUS = 116, LEAD = { x: 640, y: 58 }
const QY = (k: number) => 314 + k * 32                    // queue slots inside a station (two visible)
const RIDE = TRACK - 22                                   // tickets ride just above the rail, clear of the docks
const ease = (k: number) => (k < 0.5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2)

// a ticket's path: down to the track, along it, up into the next station (or the return arc below it)
function ridePoint(tk: T, slot: number): { x: number; y: number } {
  const a = { x: COL(tk.from), y: QY(0) }, b = { x: COL(tk.stage), y: QY(Math.min(slot, 1)) }
  const k = ease(tk.t)
  if (tk.back) {
    // the return arc: a dip below the track from Verify back to Dev
    const c = { x: (a.x + b.x) / 2, y: TRACK + 110 }
    const p0 = { x: a.x, y: TRACK }, p2 = { x: b.x, y: TRACK }
    if (k < 0.15) { const u = k / 0.15; return { x: a.x, y: a.y + (TRACK - a.y) * u } }
    if (k > 0.85) { const u = (k - 0.85) / 0.15; return { x: b.x, y: TRACK + (b.y - TRACK) * u } }
    const u = (k - 0.15) / 0.7, n = 1 - u
    return { x: n * n * p0.x + 2 * n * u * c.x + u * u * p2.x, y: n * n * p0.y + 2 * n * u * c.y + u * u * p2.y }
  }
  const down = RIDE - a.y, along = Math.abs(b.x - a.x), up = RIDE - b.y, total = down + along + up
  let d = k * total
  if (d < down) return { x: a.x, y: a.y + d }
  d -= down
  if (d < along) return { x: a.x + Math.sign(b.x - a.x) * d, y: RIDE }
  d -= along
  return { x: b.x, y: RIDE - d }
}

// the Lead's route to a station: down to the bus, along it, down to the station's top
const routeD = (i: number) => `M${LEAD.x} ${LEAD.y + 30} V${BUS} H${COL(i)} V${CARD.y}`
function routePoint(i: number, t: number) {
  const seg = [BUS - (LEAD.y + 30), Math.abs(COL(i) - LEAD.x), CARD.y - BUS]
  let d = t * (seg[0] + seg[1] + seg[2])
  if (d < seg[0]) return { x: LEAD.x, y: LEAD.y + 30 + d }
  d -= seg[0]
  if (d < seg[1]) return { x: LEAD.x + Math.sign(COL(i) - LEAD.x) * d, y: BUS }
  d -= seg[1]
  return { x: COL(i), y: BUS + d }
}

function Glyph({ g }: { g: 'ticket' | 'merge' | 'person' }) {
  if (g === 'ticket') return <path d="M-11 -7h22v5a2.5 2.5 0 0 0 0 4v5h-22v-5a2.5 2.5 0 0 0 0 -4z" />
  if (g === 'merge') return <path d="M-6 -9v18 M-6 -4c0 6 12 4 12 11 M6 7v2" />
  return <><circle cy="-4" r="5" /><path d="M-9 10a9 8 0 0 1 18 0" /></>
}

export default function AgentNetwork() {
  const calm = typeof matchMedia !== 'undefined' && matchMedia('(prefers-reduced-motion: reduce)').matches
  const [compact, setCompact] = useState(() => typeof matchMedia !== 'undefined' && matchMedia('(max-width: 900px)').matches)
  const [, setFrame] = useState(0)
  const ref = useRef<HTMLDivElement>(null)
  const sim = useRef<Sim>(seed())

  useEffect(() => {
    const mq = matchMedia('(max-width: 900px)'); const on = () => setCompact(mq.matches)
    mq.addEventListener('change', on); return () => mq.removeEventListener('change', on)
  }, [])

  useEffect(() => {
    if (calm) return
    let raf = 0, last = 0, acc = 0, visible = true
    const io = new IntersectionObserver(([e]) => { visible = e.isIntersecting }, { rootMargin: '80px' })
    if (ref.current) io.observe(ref.current)
    const S = sim.current
    const r = (a: number, b: number) => a + S.rng() * (b - a)
    const count = (i: number, self: T) => S.tickets.filter(o => o !== self && o.stage === i).length
    const step = (dt: number) => {
      S.pulses = S.pulses.filter(p => (p.t += dt / 0.9) < 1)
      for (const tk of S.tickets) {
        if (tk.moving) { tk.t += dt / MOVE; if (tk.t >= 1) { tk.t = 1; tk.moving = false; if (tk.back && S.failed?.ticket === tk.id) S.failed = null; tk.back = false } continue }
        tk.hold -= dt
        if (tk.hold > 0) continue
        if (tk.stage === LAST) { tk.stage = -1; continue }
        let to = tk.stage + 1, back = false
        // a verifier fails on some first attempts: back to Dev with only the failing evidence
        if (tk.stage === VERIFY && tk.attempt === 1 && S.rng() < 0.35) { to = BUILD; back = true }
        if (count(to, tk) >= STAGES[to].cap) { tk.hold = 0.3; continue }   // next station busy: wait
        tk.from = tk.stage; tk.stage = to; tk.t = 0; tk.moving = true; tk.back = back
        tk.hold = MOVE + r(...STAGES[to].hold)
        if (back) {
          tk.attempt = 2
          const check = Math.floor(S.rng() * 4)
          S.failed = { check, ticket: tk.id }
          S.log = `FACT-${tk.id} · ${CHECKS[check]} failed: back to Dev with only its evidence`
        } else {
          S.log = `FACT-${tk.id} · ${tk.attempt > 1 && to === VERIFY ? 'attempt 2: the four verifiers run again' : STAGES[to].verb}`
        }
        if (!STAGES[to].io) { S.pulses.push({ stage: to, t: 0 }); S.route = `FACT-${tk.id} → ${STAGES[to].name}` }
        if (to === LAST) S.merged++
      }
      S.tickets = S.tickets.filter(tk => tk.stage >= 0)
      if (!S.tickets.some(tk => tk.stage === 0) && S.tickets.length < 9) {
        S.tickets.push({ id: S.next++, stage: 0, from: 0, t: 1, moving: false, back: false, hold: r(...STAGES[0].hold), attempt: 1 })
      }
    }
    const loop = (now: number) => {
      raf = requestAnimationFrame(loop)
      const dt = last ? Math.min(0.1, (now - last) / 1000) : 0; last = now
      if (!visible || document.hidden) return
      step(dt); acc += dt
      if (acc >= 1 / 45) { acc = 0; setFrame(f => f + 1) }
    }
    raf = requestAnimationFrame(loop)
    return () => { cancelAnimationFrame(raf); io.disconnect() }
  }, [calm])

  const S = sim.current
  const live = S.tickets
  const at = (i: number) => live.filter(tk => tk.stage === i && !tk.moving).sort((a, b) => a.id - b.id)
  const waiting = live.filter(tk => !tk.moving && STAGES[tk.stage].human).length
  const returning = live.some(tk => tk.moving && tk.back)

  const status = (
    <div className="an-status">
      <p className="an-log"><span className="an-log-dot" aria-hidden="true" />{S.log}</p>
      <p className="an-counts">
        <span>{live.filter(tk => tk.stage < LAST).length} in flight</span>
        <span data-tone="gate">{waiting} waiting on a person</span>
        <span data-tone="pass">{S.merged} merged</span>
        <span className="an-sim">a simulated shift</span>
      </p>
    </div>
  )

  if (compact) {
    // phones: the same live state as a short list, one row per station
    return (
      <div className="an an-compact" ref={ref} data-calm={calm || undefined}>
        <p className="an-lead-row"><span className="an-tile an-tile-lead">Lead</span><span>routing <b>{S.route}</b></span></p>
        <ol className="an-list" aria-label="The factory line right now">
          {STAGES.map((st, i) => {
            const here = live.filter(tk => tk.stage === i)
            return (
              <li key={st.id} data-tone={st.tone} data-busy={here.length > 0 || undefined}>
                <span className="an-li-name"><span className="an-num">{i + 1}</span>{st.name}{st.human && here.length ? <em className="an-li-wait">{st.id === 'you' ? 'waiting on you' : 'waiting on a reviewer'}</em> : null}</span>
                <span className="an-li-who" aria-hidden="true">{st.who.length ? st.who.map((w, j) => <span key={j} className="an-tile" data-human={st.human || undefined} data-on={here.length > (st.who.length === 2 ? j : 0) || undefined}>{st.human ? <svg width="14" height="14" viewBox="-12 -12 24 24" aria-hidden="true"><Glyph g="person" /></svg> : w}</span>) : null}</span>
                <span className="an-li-tickets">{here.slice(0, 3).map(tk => <span key={tk.id} className="an-chip" data-tone={st.tone} data-try={tk.attempt > 1 || undefined}>FACT-{tk.id}</span>)}{here.length > 3 ? <span className="an-more">+{here.length - 3}</span> : null}</span>
              </li>
            )
          })}
        </ol>
        {status}
      </div>
    )
  }

  return (
    <div className="an" ref={ref} data-calm={calm || undefined}>
      <svg className="an-svg" viewBox={`0 0 ${W} ${H}`} role="img" aria-labelledby="an-title an-desc">
        <title id="an-title">The factory line, working several tickets at once</title>
        <desc id="an-desc">Seven stations on one line: Jira, PM and TPM, you, two Devs, four verifiers, a reviewer, and main. The Lead routes each ticket from above. Tickets wait at the amber stations for a person; a ticket that fails verification goes back to Dev with only its failing evidence.</desc>

        {/* the Lead's routing bus */}
        <path className="an-bus" d={`M${COL(1)} ${BUS} H${COL(5)} M${LEAD.x} ${LEAD.y + 30} V${BUS}`} />
        {STAGES.map((st, i) => (i === 0 || i === LAST) ? null : <path key={st.id} className="an-drop" data-busy={at(i).length > 0 || undefined} data-tone={st.tone} d={`M${COL(i)} ${BUS} V${CARD.y}`} />)}
        {S.pulses.map((p, k) => { const q = routePoint(p.stage, ease(p.t)); return <circle key={k} className="an-pulse" data-tone={STAGES[p.stage].tone} cx={q.x} cy={q.y} r="5" /> })}

        {/* the Lead */}
        <g className="an-lead" transform={`translate(${LEAD.x} ${LEAD.y})`} data-working={S.pulses.length > 0 || undefined}>
          <rect className="an-lead-card" x="-170" y="-30" width="340" height="60" rx="16" />
          <rect className="an-tile-r" x="-156" y="-18" width="58" height="36" rx="9" />
          <text className="an-mono-t" x="-127" y="6" textAnchor="middle">Lead</text>
          <text className="an-lead-route" x="-84" y="7">{S.route}</text>
          <circle className="an-lamp" cx="150" cy="0" r="5" data-on={S.pulses.length > 0 || undefined} />
        </g>

        {/* the track, with a dock under every station, and the return arc for failed checks */}
        <path className="an-track" d={`M${COL(0)} ${TRACK} H${COL(LAST)}`} />
        <path className="an-return" data-on={returning || undefined} d={`M${COL(VERIFY)} ${TRACK} Q ${(COL(VERIFY) + COL(BUILD)) / 2} ${TRACK + 110} ${COL(BUILD)} ${TRACK}`} />
        <text className="an-return-l" data-on={returning || undefined} x={(COL(VERIFY) + COL(BUILD)) / 2} y={TRACK + 76} textAnchor="middle">failing evidence only</text>
        {STAGES.map((st, i) => <circle key={st.id} className="an-dock" data-tone={st.tone} cx={COL(i)} cy={TRACK} r="6" />)}

        {/* stations */}
        {STAGES.map((st, i) => {
          const x = COL(i), here = at(i), n = here.length
          return (
            <g key={st.id} className="an-station" data-tone={st.tone} data-busy={n > 0 || undefined}>
              <rect className="an-card" x={x - CARD.w / 2} y={CARD.y} width={CARD.w} height={CARD.h} rx="18" />
              <text className="an-name" x={x - CARD.w / 2 + 16} y={CARD.y + 32}><tspan className="an-num">{i + 1}</tspan> {st.name}</text>
              {st.io ? (
                <g className="an-io" transform={`translate(${x} ${CARD.y + 98})`}>
                  <rect x="-30" y="-24" width="60" height="48" rx="12" />
                  <g transform="scale(1.5)"><Glyph g={st.io === 'in' ? 'ticket' : 'merge'} /></g>
                </g>
              ) : st.who.map((w, j) => {
                const cols = st.who.length === 4 ? 2 : st.who.length, row = st.who.length === 4 ? Math.floor(j / 2) : 0, col = st.who.length === 4 ? j % 2 : j
                const tw = st.human ? 64 : 58, th = st.human ? 64 : 40, gap = 10
                const tx = x - (cols * tw + (cols - 1) * gap) / 2 + col * (tw + gap), ty = CARD.y + 52 + row * (th + gap) + (st.human || st.who.length === 4 ? 0 : 12)
                const on = n > (st.who.length === 2 ? j : 0)
                const failed = i === VERIFY && S.failed?.check === j
                return (
                  <g key={j} className="an-agent" data-human={st.human || undefined} data-on={on || undefined} data-failed={failed || undefined} transform={`translate(${tx} ${ty})`}>
                    <rect className="an-tile-r" width={tw} height={th} rx={st.human ? 32 : 10} />
                    {st.human ? <g transform={`translate(${tw / 2} ${th / 2 + 2}) scale(1.6)`} className="an-person"><Glyph g="person" /></g>
                      : <text className="an-mono-t" x={tw / 2} y={th / 2 + 6} textAnchor="middle">{w}</text>}
                    {failed ? <path className="an-fail-x" d={`M${tw - 11} 3l8 8m0 -8l-8 8`} />
                      : <circle className="an-lamp" cx={st.human ? 54 : tw - 7} cy={st.human ? 10 : 7} r="4" data-on={on || undefined} data-human={st.human || undefined} />}
                  </g>
                )
              })}
              {st.human && n > 0 ? <text className="an-wait" x={x} y={CARD.y + 138} textAnchor="middle">{st.id === 'you' ? 'waiting on you' : 'waiting on a reviewer'}</text> : null}
              {st.io === 'out' ? <text className="an-wait an-wait-pass" x={x} y={CARD.y + 138} textAnchor="middle">{S.merged} merged</text> : null}
              {n > 2 ? <text className="an-more-t" x={x} y={QY(2) - 4} textAnchor="middle">+{n - 2} more</text> : null}
            </g>
          )
        })}

        {/* tickets: queued inside a station (never overlapping), or riding the track */}
        {live.map(tk => {
          const here = at(tk.stage), slot = here.indexOf(tk)
          if (!tk.moving && slot > 1) return null
          const p = tk.moving ? ridePoint(tk, here.length) : { x: COL(tk.stage), y: QY(slot) }
          const tone = tk.moving ? (tk.back ? 'back' : 'plan') : STAGES[tk.stage].tone
          const wide = tk.attempt > 1
          return (
            <g key={tk.id} className="an-ticket" data-tone={tone} data-moving={tk.moving || undefined} transform={`translate(${p.x.toFixed(1)} ${p.y.toFixed(1)})`}>
              <rect x={wide ? -60 : -50} y="-13" width={wide ? 120 : 100} height="26" rx="8" />
              <text textAnchor="middle" y="5">FACT-{tk.id}{wide ? <tspan className="an-try"> try 2</tspan> : null}</text>
            </g>
          )
        })}
      </svg>
      {status}
    </div>
  )
}
