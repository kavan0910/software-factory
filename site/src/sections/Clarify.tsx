// Round 5, learned clarification: the factory asks less as it learns your work.
// One creator's history on the pilot repo, small features. Each ticket is a column:
// amber squares are questions the creator answered (a person acts), blueprint squares are
// assumptions they approved in the spec. Filled = PM's prediction was right, crossed = wrong.
// The line above is the prediction hit rate over the last 8 tickets, the evidence that moves
// the level. An illustration of the mechanism, not results.
import { useEffect, useRef, useState, type CSSProperties } from 'react'
import './clarify.css'

type Lvl = 0 | 1 | 2
type Tk = { id: string; title: string; lvl: Lvl; q: number; a: number; miss: number; kind: 'q' | 'a'; line: string; predicted: string; actual?: string; note?: string }

// q = questions asked, a = assumptions stated, miss = predictions that were wrong
const T: Tk[] = [
  { id: 'FACT-04', title: 'Add due dates to tasks', lvl: 0, q: 5, a: 0, miss: 3, kind: 'q', line: 'How should overdue tasks be marked?', predicted: 'Red, everywhere', actual: 'Only in the list, not on the board' },
  { id: 'FACT-05', title: 'Filter tasks by assignee', lvl: 0, q: 4, a: 0, miss: 1, kind: 'q', line: 'Which assignee options does the filter need?', predicted: 'Everyone, plus “unassigned”' },
  { id: 'FACT-06', title: 'Archive finished projects', lvl: 0, q: 5, a: 0, miss: 1, kind: 'q', line: 'Where should archived projects appear in search?', predicted: 'Nowhere', actual: 'Yes, behind a toggle' },
  { id: 'FACT-07', title: 'Bulk-assign tasks', lvl: 0, q: 4, a: 0, miss: 0, kind: 'q', line: 'How many tasks can one bulk action cover?', predicted: 'No limit' },
  { id: 'FACT-08', title: 'Sort tasks by priority', lvl: 0, q: 3, a: 0, miss: 0, kind: 'q', line: 'How are tasks with the same priority ordered?', predicted: 'By due date' },
  { id: 'FACT-09', title: 'Comments on tasks', lvl: 0, q: 4, a: 0, miss: 0, kind: 'q', line: 'What formatting do comments support?', predicted: 'Plain text first' },
  { id: 'FACT-10', title: 'Duplicate a task', lvl: 0, q: 4, a: 0, miss: 0, kind: 'q', line: 'Which fields does a duplicate keep?', predicted: 'All, including the assignee' },
  { id: 'FACT-11', title: 'Pin tasks to the top', lvl: 1, q: 2, a: 3, miss: 0, kind: 'a', line: 'Pins are per person, not shared', predicted: 'Assumed', note: 'Hit rate passed 80%: only blocking questions now' },
  { id: 'FACT-12', title: 'Add CSV export to the task list', lvl: 1, q: 1, a: 4, miss: 0, kind: 'a', line: 'Header row, ISO dates, UTF-8', predicted: 'From an earlier answer on FACT-05' },
  { id: 'FACT-13', title: 'Recurring tasks', lvl: 1, q: 2, a: 3, miss: 0, kind: 'q', line: 'Which repeat intervals are needed first?', predicted: 'Weekly and monthly' },
  { id: 'FACT-14', title: 'Keyboard shortcuts', lvl: 2, q: 0, a: 5, miss: 0, kind: 'a', line: 'Shortcuts listed behind “?”', predicted: 'Assumed', note: 'Hit rate passed 90%: no question round' },
  { id: 'FACT-15', title: 'Empty states', lvl: 2, q: 0, a: 4, miss: 0, kind: 'a', line: 'Copy follows the existing tone', predicted: 'Assumed' },
  { id: 'FACT-16', title: 'Sign in with Google', lvl: 2, q: 1, a: 4, miss: 0, kind: 'q', line: 'Who should be able to sign in with Google?', predicted: 'Your company domain only', note: 'Touches auth, so it asked anyway' },
  { id: 'FACT-17', title: 'Labels on tasks', lvl: 2, q: 0, a: 3, miss: 0, kind: 'a', line: 'Labels reuse the existing chip', predicted: 'Assumed' },
  { id: 'FACT-18', title: 'Due-date reminders', lvl: 2, q: 0, a: 4, miss: 1, kind: 'a', line: 'Remind the day before at 9:00', predicted: 'Assumed', actual: '9:00 in the assignee’s time zone, weekdays only', note: 'Corrected at /approve: steps down to C1' },
  { id: 'FACT-19', title: 'Snooze a reminder', lvl: 1, q: 2, a: 2, miss: 0, kind: 'q', line: 'Which days can a reminder be snoozed to?', predicted: 'Weekdays only', note: 'Still asks about the reminder rule it got wrong on FACT-18' },
]
const LEVEL = ['Ask', 'Only blockers', 'State assumptions'] as const

// rolling prediction hit rate over the last 8 tickets (questions + assumptions)
const RATE = T.map((_, i) => {
  const w = T.slice(Math.max(0, i - 7), i + 1)
  const total = w.reduce((n, t) => n + t.q + t.a, 0), miss = w.reduce((n, t) => n + t.miss, 0)
  return Math.round(((total - miss) / total) * 100)
})
const MAXQ = 5 // squares per column

export default function Clarify() {
  const [at, setAt] = useState(T.length - 1)
  const [shown, setShown] = useState(T.length)     // columns drawn so far (the entrance builds them left to right)
  const ref = useRef<HTMLDivElement>(null)   // the chart: the entrance starts when it is in view

  // one orchestrated entrance: the history builds ticket by ticket and the selection follows it
  useEffect(() => {
    const el = ref.current
    if (!el || matchMedia('(prefers-reduced-motion: reduce)').matches || !('IntersectionObserver' in window)) return
    setShown(0); setAt(0)
    let t = 0
    const io = new IntersectionObserver(([e]) => {
      if (!e.isIntersecting) return
      io.disconnect()
      let i = 0
      const step = () => { i++; setShown(i); setAt(i - 1); if (i < T.length) t = window.setTimeout(step, 150) }
      t = window.setTimeout(step, 250)
    }, { threshold: 0.4 })
    io.observe(el)
    const fail = window.setTimeout(() => { setShown(T.length); setAt(T.length - 1) }, 9000)
    return () => { io.disconnect(); clearTimeout(t); clearTimeout(fail) }
  }, [])

  const tk = T[at]
  const right = tk.q + tk.a - tk.miss
  // hit-rate line in a 0..100 box, one point per column centre
  // the line spans 30–100% so the climb and the 80/90% thresholds read clearly
  const y = (r: number) => ((100 - r) / 70) * 100
  const pts = RATE.slice(0, shown).map((r, i) => `${((i + 0.5) / T.length) * 100},${y(r)}`).join(' ')

  return (
    <div className="clarify">
      <div className="cl-chart" aria-hidden="true" ref={ref}>
        <div className="cl-bands">
          {T.map((t, i) => {
            const first = i === 0 || T[i - 1].lvl !== t.lvl
            const down = i > 0 && T[i - 1].lvl > t.lvl
            return (
              <span key={t.id} data-lvl={t.lvl} data-down={down || undefined}>
                {first ? <em className="cl-band-l">{down ? '↓ ' : ''}<span className="cl-band-c">C{t.lvl}</span>{down ? null : <b> {['Ask', 'Blockers', 'Assume'][t.lvl]}</b>}</em> : null}
              </span>
            )
          })}
        </div>
        <div className="cl-rate">
          <svg viewBox="0 0 100 100" preserveAspectRatio="none">
            <line x1="0" x2="100" y1={y(80)} y2={y(80)} className="cl-th" />
            <line x1="0" x2="100" y1={y(90)} y2={y(90)} className="cl-th" />
            <polyline points={pts} className="cl-line" vectorEffect="non-scaling-stroke" />
          </svg>
          <span className="cl-th-l cl-th-below" style={{ top: `${y(80)}%` }}>C1 at 80%</span>
          <span className="cl-th-l" style={{ top: `${y(90)}%` }}>C2 at 90%</span>
        </div>
        <div className="cl-cols">
          {T.map((t, i) => {
            const items = [...Array(t.q).fill('q'), ...Array(t.a).fill('a')] as ('q' | 'a')[]
            // misses are the last items of their kind (a wrong question answer on early tickets, a corrected assumption on FACT-18)
            const missKind = t.a > 0 && t.lvl === 2 ? 'a' : 'q'
            let left = t.miss
            const marks = items.map((k, j) => {
              const isMiss = left > 0 && k === missKind && items.slice(j + 1).filter(x => x === missKind).length < left
              if (isMiss) left--
              return { k, miss: isMiss }
            }).reverse()
            return (
              <button key={t.id} type="button" tabIndex={-1} className="cl-col" data-on={i < shown || undefined} data-at={i === at || undefined} onClick={() => setAt(i)} style={{ '--i': i } as CSSProperties}>
                <span className="cl-stack">
                  {Array.from({ length: MAXQ - Math.min(MAXQ, items.length) }).map((_, j) => <i key={'e' + j} className="cl-sq" data-k="empty" />)}
                  {marks.slice(0, MAXQ).map((m, j) => <i key={j} className="cl-sq" data-k={m.k} data-miss={m.miss || undefined} />)}
                </span>
                <span className="cl-n">{i + 1}</span>
              </button>
            )
          })}
        </div>
      </div>

      <div className="cl-legend" aria-hidden="true">
        <span><i className="cl-sq" data-k="q" />A question you answer</span>
        <span><i className="cl-sq" data-k="a" />An assumption you approve</span>
        <span><i className="cl-sq" data-k="q" data-miss />The sealed guess was wrong</span>
        <span><svg width="22" height="10" aria-hidden="true"><path d="M1 8 L8 4 L14 6 L21 1" fill="none" stroke="var(--plan)" strokeWidth="2" /></svg>Hit rate, last 8 tickets</span>
      </div>

      <label className="cl-scrub">
        <span className="sr-only">Ticket in the history</span>
        <span className="cl-ends" aria-hidden="true"><span>Ticket 1</span><span>Ticket 16</span></span>
        <input type="range" min={0} max={T.length - 1} step={1} value={at}
          onChange={e => { setShown(T.length); setAt(Number(e.target.value)) }}
          aria-valuetext={`${tk.id}, ${tk.title}. level C${tk.lvl}, ${LEVEL[tk.lvl]}. ${tk.q} questions, ${tk.a} assumptions, ${right} of ${tk.q + tk.a} predictions right. Hit rate ${RATE[at]}%.`} />
      </label>

      <article className="cl-card lit" aria-live="polite">
        <header className="cl-card-h">
          <span className="mono">{tk.id}</span>
          <span className="cl-title">{tk.title}</span>
          <span className="cl-lvl" data-lvl={tk.lvl}><code>C{tk.lvl}</code>{LEVEL[tk.lvl]}</span>
        </header>
        <div className="cl-figs">
          <p><b>{tk.q}</b><span>asked</span></p>
          <p><b>{tk.a}</b><span>assumed</span></p>
          <p><b>{right}<small> of {tk.q + tk.a}</small></b><span>guessed right</span></p>
          <p><b>{RATE[at]}%</b><span>hit rate, last {Math.min(8, at + 1)}</span></p>
        </div>
        <div className="cl-example" data-kind={tk.kind}>
          <p className="cl-ex-l">{tk.kind === 'q' ? 'A question it asked' : 'An assumption in the spec'}</p>
          <p className="cl-ex-t">{tk.line}</p>
          {tk.kind === 'q' ? <p className="cl-sealed"><svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true"><rect x="5" y="11" width="14" height="9" rx="2" /><path d="M8 11V8a4 4 0 0 1 8 0v3" /></svg>Sealed guess, never shown in Jira: {tk.predicted}</p> : null}
          <p className="cl-ex-p">
            {tk.kind === 'a' && tk.predicted !== 'Assumed' ? <>{tk.predicted}. </> : null}
            {tk.actual ? <span className="cl-miss">Actual: {tk.actual}</span> : <span className="cl-hit">{tk.kind === 'q' ? 'Matched the reply' : 'Approved as written'}</span>}
          </p>
        </div>
        {tk.note ? <p className="cl-note" data-down={tk.note.includes('steps down') || undefined}>{tk.note}</p> : <p className="cl-note cl-note-quiet">Drag the slider or pick a column to read any ticket.</p>}
      </article>

      <div className="sr-only"><table>
        <caption>Clarification history for one creator on the pilot repo, small features</caption>
        <thead><tr><th scope="col">Ticket</th><th scope="col">Level</th><th scope="col">Questions</th><th scope="col">Assumptions</th><th scope="col">Wrong predictions</th><th scope="col">Hit rate, last 8</th></tr></thead>
        <tbody>{T.map((t, i) => <tr key={t.id}><th scope="row">{t.id} {t.title}</th><td>C{t.lvl}, {LEVEL[t.lvl]}</td><td>{t.q}</td><td>{t.a}</td><td>{t.miss}</td><td>{RATE[i]}%</td></tr>)}</tbody>
      </table></div>
    </div>
  )
}
