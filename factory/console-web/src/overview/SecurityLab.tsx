// The Security Lab, shown working. Left: one change, and the same attacks run on main and on the change. The switch turns
// between the two; the difference is what stops the change. Right: the steps in order, and what the lab never does.
// An illustration of the mechanism (redteam/retest.py), with a made-up change.
import { useState, type CSSProperties } from 'react'
import { LayoutGroup, MotionConfig, motion } from 'motion/react'

const ROUTES: { route: string; as: string; main: boolean; change: boolean }[] = [
  { route: 'GET /tasks/{id}', as: 'as a person outside the project', main: true, change: false },
  { route: 'PATCH /tasks/{id}', as: 'as a person outside the project', main: true, change: true },
  { route: 'GET /projects/{id}', as: 'as a person outside the project', main: true, change: true },
]
const STEPS: [string, string][] = [['Map', 'routes and pages it touches'], ['Copy', 'a throwaway build'], ['Attack', 'with made-up users'], ['Compare', 'the same on main'], ['Stop', 'before the PR'], ['Retest', 'on later changes']]
const RULES: [string, string][] = [
  ['Proof, not suspicion', 'Only a critical or high flaw that an attack proves, and that the change brought in, stops the line. The rest is advice in the report.'],
  ['A gap is never a pass', 'An attack that could not run is listed as not checked. It is never counted as clean.'],
  ['Two sides, then a verdict', 'In a source review one agent argues the flaw is real and another that it is not. A judge decides, and an unsure one waits for a person.'],
  ['Kept private', 'Only throwaway copies are attacked. Proofs stay in the factory, shown to people whose role in the project allows it.'],
]

export default function SecurityLab() {
  const [change, setChange] = useState(true)
  return (
    <MotionConfig reducedMotion="user">
      <div className="guard">
        <figure className="g-ticket lit">
          <div className="g-bar">
            <span className="mono">Example · “Speed up task loading”</span>
            <div className="g-switch" role="group" aria-label="Which code is attacked">
              <LayoutGroup id="lab-switch">
                {([['On main', false], ['On this change', true]] as const).map(([label, v]) => (
                  <button key={label} type="button" aria-pressed={change === v} onClick={() => setChange(v)}>
                    {change === v && <motion.span layoutId="lab-pill" className="g-pill" transition={{ type: 'spring', stiffness: 460, damping: 38 }} />}
                    <span>{label}</span>
                  </button>
                ))}
              </LayoutGroup>
            </div>
          </div>
          <ul className="lab-routes" aria-live="polite">
            {ROUTES.map((r) => {
              const held = change ? r.change : r.main
              return <li key={r.route}><div><code>{r.route}</code><span>{r.as}</span></div><b data-broke={!held || undefined}>{held ? 'Attack refused' : 'Attack works'}</b></li>
            })}
          </ul>
          <figcaption><b>{change ? 'This change is stopped.' : 'Main holds.'}</b> {change ? 'The first attack is refused on main and works here, so the change removed a check. It goes back to Dev with the failing route.' : 'All three attacks are refused, so a break on the change is the change’s own.'}</figcaption>
        </figure>

        <div className="g-kb">
          <ol className="g-steps lab-steps" aria-label="How a change is attacked">
            {STEPS.map(([n, d], i) => <li key={n} style={{ '--i': i } as CSSProperties}><i aria-hidden="true" /><b>{n}</b><span>{d}</span></li>)}
          </ol>
          <dl className="lab-rules">
            {RULES.map(([t, d]) => <div key={t}><dt>{t}</dt><dd>{d}</dd></div>)}
          </dl>
        </div>
      </div>
    </MotionConfig>
  )
}
