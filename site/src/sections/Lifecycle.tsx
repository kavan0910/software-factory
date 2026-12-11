// Round 6, the lifecycle track: the same declared line, past the pull request and beyond one ticket.
// Four lanes as hairline cards, each with its path as one mono line (the step where a person acts
// is the only coloured word); then the smaller additions as a quiet two-column list.
import type { CSSProperties } from 'react'
import './lifecycle.css'

type Step = string | { person: string }
const LANES: { title: string; flow: Step[]; text: string }[] = [
  { title: 'Release', flow: ['merged', 'deploy', 'canary', 'released'],
    text: 'A bad canary rolls itself back.' },
  { title: 'Incidents', flow: ['alert', 'hot-fix ticket', { person: 'review' }],
    text: 'An alert becomes a ticket with a reproduction.' },
  { title: 'Missions', flow: [{ person: '/approve-mission' }, 'milestones'],
    text: 'Big work splits into milestones you approve once.' },
  { title: 'Standing goals', flow: ['charter', 'objectives', 'tickets'],
    text: 'A goal it watches and files tickets for.' },
]

export default function Lifecycle() {
  return (
    <>
      <ol className="lc-lanes">
        {LANES.map((l, i) => (
          <li key={l.title} className="lc-lane reveal lit" style={{ '--i': i } as CSSProperties}>
            <h3>{l.title}</h3>
            <p className="lc-flow">
              <span className="sr-only">{l.flow.map(s => (typeof s === 'string' ? s : s.person)).join(', then ')}</span>
              {l.flow.map((s, k) => (
                <span key={k} aria-hidden="true">
                  {k > 0 ? <span className="lc-arrow">→</span> : null}
                  {typeof s === 'string' ? s : <span className="lc-person">{s.person}</span>}
                </span>
              ))}
            </p>
            <p className="lc-text">{l.text}</p>
          </li>
        ))}
      </ol>
      <p className="lc-also reveal">Also: acceptance tests Dev never sees, chores on a schedule, your own rules as hooks, and <code>@factory fix this</code> from any review comment.</p>
    </>
  )
}
