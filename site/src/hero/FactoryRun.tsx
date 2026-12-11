import { Check, Meter, Spinner, Stage, Swap, Window, type Act } from '../kit'
import './run.css'

// The factory console's Blueprint screen: one ticket travels the declared
// state graph. Beats (about 12s):
// 1. FACT-12 waits at the amber /approve gate (a person acts there).
// 2. Dana replies /approve; the gate settles and the ticket moves to Plan,
//    then Build.
// 3. Verify: four verifiers run in parallel. Perf fails on attempt 1; Dev fixes
//    from the failing evidence only, and attempt 2 passes (the report says 2 attempts).
// 4. Payoff: PR #214 opens with the Lead's report and waits at the amber
//    review gate. It holds, dims, and the next run starts from the gate.
//
// Colour meanings: amber = a human acts (gates only), green = a check
// passed. Everything else is the ink ramp. One number is big: checks passing.

type V = 0 | 1 | 2 | 3 // idle, running, passed, failed (will retry)
type S = { step: number; attempt: number; verify: [V, V, V, V]; log: number; dim: boolean }

// Answers, /approve and Review are the three gates where a person acts
const NODES = ['Answers', 'Spec', '/approve', 'Plan', 'Build', 'Verify', 'Pull request', 'Review'] as const
const GATES = new Set([0, 2, 7])
const VERIFIERS = [
  { name: 'QA', what: '6/6 criteria', fail: '' },
  { name: 'E2E', what: '3 specs, video', fail: '' },
  { name: 'Perf', what: 'p95 within 10%', fail: 'p95 +14%, retrying' },
  { name: 'Security', what: 'no findings', fail: '' },
] as const
const LOG = [
  'Waiting on Dana to reply /approve',
  'Dana replied /approve',
  'Lead wrote plan.json: 3 subtasks',
  'Dev: 7 tests first, then 4 files (+212 −18)',
  'Four verifiers running in parallel',
  'Perf failed (p95 +14%), Dev fixes it',
  'Attempt 2 of 3: verifiers re-run',
  'PR #214 opened, Lead report attached',
  'PR #214 waiting on a reviewer',
] as const

const initial: S = { step: 2, attempt: 1, verify: [0, 0, 0, 0], log: 0, dim: false }
const poster: S = { step: 7, attempt: 2, verify: [2, 2, 2, 2], log: 8, dim: false }

async function script(a: Act<S>) {
  await a.wait(1600)
  a.mark('approve')
  a.put({ log: 1 })
  await a.wait(700)
  a.put({ step: 3, log: 2 })
  await a.wait(1200)
  a.put({ step: 4, log: 3 })
  await a.wait(1400)
  a.mark('verify')
  a.put({ step: 5, verify: [1, 1, 1, 1], log: 4 })
  const order: [number, V][] = [[0, 2], [3, 2], [2, 3], [1, 2]]
  let v: [V, V, V, V] = [1, 1, 1, 1]
  for (const [i, to] of order) {
    await a.wait(560)
    v = v.map((x, j) => (j === i ? to : x)) as [V, V, V, V]
    a.put({ verify: v, ...(to === 3 ? { log: 5 } : {}) })
  }
  await a.wait(1300)
  a.mark('retry')
  // attempt 2: every verifier re-runs, then passes one by one
  v = [1, 1, 1, 1]
  a.put({ verify: v, attempt: 2, log: 6 })
  for (const i of [0, 3, 1, 2]) {
    await a.wait(420)
    v = v.map((x, j) => (j === i ? 2 : x)) as [V, V, V, V]
    a.put({ verify: v })
  }
  await a.wait(500)
  a.mark('pr')
  a.put({ step: 6, log: 7 })
  await a.wait(1400)
  a.put({ step: 7, log: 8 })
}

export default function FactoryRun({ theme }: { theme: 'light' | 'dark' }) {
  // plays once and holds its result: nothing here is live, so it doesn't loop
  return (
    <Stage<S>
      width={760}
      height={540}
      compact={{ below: 640, width: 358, height: 700 }}
      theme={theme}
      initial={initial}
      poster={poster}
      script={script}
      play="once"
      className="fr"
      fill
    >
      {(s, _rect, layout) => (
        <Window title="Example run, from Answers" className="fr-win">
          <div className="fr-body" data-dim={s.dim || undefined}>
            <div className="fr-head">
              <span className="fr-id">FACT-12</span>
              <span className="fr-title">Add CSV export to the task list</span>
            </div>

            {layout === 'compact' ? <Rail step={s.step} /> : <Graph step={s.step} />}

            <div className="fr-panels">
              <div className="fr-verify" aria-label="Verifiers">
                {VERIFIERS.map((x, i) => (
                  <div key={x.name} className="fr-vrow" data-state={s.verify[i]}>
                    <span className="fr-vmark">
                      <Spinner size={14} className="fr-spin" />
                      <Check on={s.verify[i] === 2} size={14} className="fr-check" />
                    </span>
                    <span className="fr-vname">{x.name}</span>
                    <span className="fr-vwhat">{s.verify[i] === 2 ? x.what : s.verify[i] === 3 ? x.fail : s.verify[i] === 1 ? 'running' : 'waiting'}</span>
                  </div>
                ))}
              </div>
              <div className="fr-run">
                <div className="fr-cost">
                  <span className="fr-amount">{s.verify.filter(x => x === 2).length}</span>
                  <span className="fr-cur">/4</span>
                  <span className="fr-cap">checks passing · attempt {s.attempt} of&nbsp;3</span>
                </div>
                <Meter value={s.verify.filter(x => x === 2).length / 4} tone="success" className="fr-meter" />
                <ol className="fr-history" aria-hidden="true">
                  {[s.log - 3, s.log - 2, s.log - 1].filter(k => k >= 0).concat([-1, -1, -1]).slice(0, 3).map((k, i) => (
                    <li key={i} data-on={k >= 0 || undefined}>{k >= 0 ? LOG[k] : '\u00a0'}</li>
                  ))}
                </ol>
                <div className="fr-log" data-human={s.log === 0 || s.log === 8 || undefined}>
                  <Swap id={s.log}>{LOG[s.log]}</Swap>
                </div>
              </div>
            </div>
          </div>
        </Window>
      )}
    </Stage>
  )
}

function Graph({ step }: { step: number }) {
  const pct = (step / (NODES.length - 1)) * 100
  return (
    <div className="fr-graph">
      <div className="fr-track" aria-hidden="true">
        <span className="fr-fill" style={{ transform: `scaleX(${pct / 100})` }} />
      </div>
      <ol className="fr-nodes">
        {NODES.map((n, i) => (
          <li key={n} className="fr-node" data-gate={GATES.has(i) || undefined} data-done={i < step || undefined} data-at={i === step || undefined}>
            <span className="fr-dot" />
            <span className="fr-label">{n}</span>
          </li>
        ))}
      </ol>
    </div>
  )
}

function Rail({ step }: { step: number }) {
  return (
    <ol className="fr-rail">
      {NODES.map((n, i) => (
        <li key={n} className="fr-rnode" data-gate={GATES.has(i) || undefined} data-done={i < step || undefined} data-at={i === step || undefined}>
          <span className="fr-dot" />
          <span className="fr-label">{n}</span>
        </li>
      ))}
    </ol>
  )
}
