// Input guardrails and the knowledge base, shown working. Left: one ticket with its personal data marked; the switch
// shows what a model is sent instead (the placeholders guardrails.py produces). Right: the document pipeline as a short
// dimension string, and the passages it hands the PM for that ticket. An illustration of the mechanism.
import { useEffect, useRef, useState, type CSSProperties } from 'react'
import { ScrollTrigger } from 'gsap/ScrollTrigger'
import { LayoutGroup, MotionConfig, motion } from 'motion/react'

const TICKET: (string | [string, string, string])[] = [
  'Let customers request a refund from the invoice page. Reach out to ',
  ['name', 'Priya Raman', '[NAME_1]'], ' at ',
  ['email', 'priya.raman@acme.io', '[EMAIL_1]'], ' or ',
  ['phone', '+1 (415) 555-0132', '[PHONE_1]'], '. Test with card ',
  ['card', '4111 1111 1111 1111', '[CREDIT_CARD_1]'], ' from ',
  ['ip', '203.0.113.42', '[IP_1]'], '.',
]
const STEPS: [string, string][] = [['Upload', 'md txt html docx'], ['Mask', 'personal data out'], ['Chunk', 'by heading'], ['Embed', 'local vectors'], ['Store', 'SQLite'], ['Retrieve', 'top 4, cosine']]
const HITS: [number, string, string, string][] = [
  [0.52, 'billing.md', 'Billing › Refunds', 'A refund is allowed within 30 days of the invoice. Refunds go back to the original payment method.'],
  [0.31, 'support-playbook.md', 'Escalations', 'Escalate a disputed refund to [NAME_2] on the finance team.'],
  [0.19, 'glossary.md', 'Terms', 'Invoice window: the period in which a customer can still act on an invoice.'],
]

export default function Guardrails() {
  // Scroll scrubs the masking: the five values are masked one by one as the demo moves up the screen. The switch overrides it.
  const [count, setCount] = useState(0)
  const [manual, setManual] = useState<boolean | null>(null)
  const root = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const el = root.current
    if (!el) return
    if (matchMedia('(prefers-reduced-motion: reduce)').matches) { setCount(5); return }
    const t = ScrollTrigger.create({ trigger: el, start: 'top 72%', end: 'center 38%', scrub: true, onUpdate: (self) => setCount(Math.min(5, Math.floor(self.progress * 5.999))) })
    return () => t.kill()
  }, [])
  const all = manual ?? count >= 5
  let k = -1

  return (
    <MotionConfig reducedMotion="user">
    <div className="guard" ref={root}>
      <figure className="g-ticket lit">
        <div className="g-bar">
          <span className="mono">FACT-31 · description</span>
          <div className="g-switch" role="group" aria-label="View">
            <LayoutGroup id="g-switch">
              {([['What you wrote', false], ['What the model sees', true]] as const).map(([label, v]) => (
                <button key={label} type="button" aria-pressed={all === v} onClick={() => setManual(v)}>
                  {all === v && <motion.span layoutId="g-pill" className="g-pill" transition={{ type: 'spring', stiffness: 460, damping: 38 }} />}
                  <span>{label}</span>
                </button>
              ))}
            </LayoutGroup>
          </div>
        </div>
        <p className="g-text" aria-live="polite">
          {TICKET.map((p, i) => {
            if (typeof p === 'string') return <span key={i}>{p}</span>
            k++
            const on = manual ?? k < count
            return (
              <span key={i} className="g-span" data-masked={on || undefined}>
                <span className="raw">{p[1]}</span><span className="ph" aria-hidden={!on}>{p[2]}</span>
              </span>
            )
          })}
        </p>
        <figcaption><b>5 values masked</b> before the PM, TPM or Lead is called. The same value always gets the same placeholder, so the model can still follow who is who. Only counts are logged, never the values.</figcaption>
      </figure>

      <div className="g-kb">
        <ol className="g-steps" aria-label="Document pipeline">
          {STEPS.map(([n, d], i) => <li key={n} style={{ '--i': i } as CSSProperties}><i aria-hidden="true" /><b>{n}</b><span>{d}</span></li>)}
        </ol>
        <div className="g-hits lit">
          <p className="g-q"><span className="mono">search</span>“How long do customers have to ask for a refund?”</p>
          <ol>
            {HITS.map(([s, src, sec, text]) => (
              <li key={src}>
                <span className="g-score" style={{ '--s': s } as CSSProperties}><b>{s.toFixed(2)}</b><i /></span>
                <p><b>{src}</b> · {sec}</p>
                <p className="g-pass">{text}</p>
              </li>
            ))}
          </ol>
          <p className="g-note">Documents are masked before they are stored, so retrieval never returns raw personal data. The default embedder is local and matches words, not meaning; a model-backed one slots in behind the same interface.</p>
        </div>
      </div>
    </div>
    </MotionConfig>
  )
}
