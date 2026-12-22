// The one place on the page where a person acts: what is waiting, and the orange control that lets it through. The hero
// and How it works share it. One button changes its own words, so a press never moves focus or the things around it.
import { forwardRef } from 'react'

export function Check() {
  return <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M5 13l4 4L19 7" /></svg>
}

type Props = { ask: string; settled: string; act: string; acted: string; done: boolean; onAct: () => void; className?: string }

const GateBar = forwardRef<HTMLDivElement, Props>(function GateBar({ ask, settled, act, acted, done, onAct, className = '' }, ref) {
  const on = (v: boolean) => ({ 'data-on': v || undefined, 'aria-hidden': !v || undefined })
  return (
    <div className={`gatebar ${className}`} ref={ref}>
      <p><span {...on(!done)}>{ask}</span><span {...on(done)}>{settled}</span></p>
      <button type="button" aria-disabled={done || undefined} onClick={() => { if (!done) onAct() }}>
        <span {...on(!done)}>{act}</span>
        <span {...on(done)}><Check />{acted}</span>
      </button>
    </div>
  )
})
export default GateBar
