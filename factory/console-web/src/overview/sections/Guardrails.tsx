// Input guardrails and the knowledge base, shown working. Left: one ticket, with the personal data highlighted;
// the switch shows what a model is sent instead (the same placeholders guardrails.py produces). Right: the document
// pipeline, and the passages it hands the PM for that ticket. The text is an illustration of the mechanism.
import { useEffect, useRef, useState } from 'react'

// [kind, raw, placeholder]; text between spans is plain
const TICKET: (string | [string, string, string])[] = [
  'Let customers request a refund from the invoice page. Reach out to ',
  ['name', 'Priya Raman', '[NAME_1]'],
  ' at ',
  ['email', 'priya.raman@acme.io', '[EMAIL_1]'],
  ' or ',
  ['phone', '+1 (415) 555-0132', '[PHONE_1]'],
  '. Test with card ',
  ['card', '4111 1111 1111 1111', '[CREDIT_CARD_1]'],
  ' from ',
  ['ip', '203.0.113.42', '[IP_1]'],
  '.',
]

const STEPS: [string, string][] = [
  ['Upload', '.md .txt .html .docx .pdf'],
  ['Mask', 'personal data out first'],
  ['Chunk', 'by heading, 1200 chars, 150 overlap'],
  ['Embed', '512-dim vectors, local'],
  ['Store', 'SQLite, beside the state'],
  ['Retrieve', 'top 4 by cosine'],
]

const HITS: [number, string, string, string][] = [
  [0.52, 'billing.md', 'Billing > Refunds', 'A refund is allowed within 30 days of the invoice. Refunds go back to the original payment method.'],
  [0.31, 'support-playbook.md', 'Escalations', 'Escalate a disputed refund to [NAME_2] on the finance team.'],
  [0.19, 'glossary.md', 'Terms', 'Invoice window: the period in which a customer can still act on an invoice.'],
]

export default function Guardrails() {
  const [masked, setMasked] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const touched = useRef(false)

  // play once when it scrolls into view, unless the person already used the switch
  useEffect(() => {
    const el = root.current
    if (!el || matchMedia('(prefers-reduced-motion: reduce)').matches || !('IntersectionObserver' in window)) return
    let timer = 0
    const io = new IntersectionObserver(([e]) => {
      if (!e.isIntersecting) return
      io.disconnect()
      timer = window.setTimeout(() => { if (!touched.current) setMasked(true) }, 1400)
    }, { threshold: 0.45 })
    io.observe(el)
    return () => { io.disconnect(); clearTimeout(timer) }
  }, [])

  return (
    <div className="guard" ref={root}>
      <figure className="g-ticket lit">
        <div className="g-bar">
          <span className="mono">FACT-31 · description</span>
          <div className="g-switch" role="group" aria-label="View">
            <button type="button" aria-pressed={!masked} onClick={() => { touched.current = true; setMasked(false) }}>What you wrote</button>
            <button type="button" aria-pressed={masked} onClick={() => { touched.current = true; setMasked(true) }}>What the model sees</button>
          </div>
        </div>
        <p className="g-text" aria-live="polite">
          {TICKET.map((p, i) => typeof p === 'string' ? <span key={i}>{p}</span> : (
            <span key={i} className="g-span" data-kind={p[0]} data-masked={masked || undefined} style={{ '--d': (i - 1) / 2 } as React.CSSProperties}>
              <span className="raw">{p[1]}</span>
              <span className="ph" aria-hidden={!masked}>{p[2]}</span>
            </span>
          ))}
        </p>
        <figcaption>
          <b>5 values masked</b> before the PM, TPM or Lead is called. The same value always gets the same placeholder, so the model can still follow who is who. Only counts are logged, never the values.
        </figcaption>
      </figure>

      <div className="g-kb">
        <ol className="g-steps" aria-label="Document pipeline">
          {STEPS.map(([n, d], i) => <li key={n} style={{ '--i': i } as React.CSSProperties}><b>{n}</b><span>{d}</span></li>)}
        </ol>
        <div className="g-hits lit">
          <p className="g-q"><span className="mono">search</span>“How long do customers have to ask for a refund?”</p>
          <ol>
            {HITS.map(([s, src, sec, text]) => (
              <li key={src}>
                <span className="g-score" style={{ '--s': s } as React.CSSProperties}><i /><b>{s.toFixed(2)}</b></span>
                <p><b>{src}</b> › {sec}</p>
                <p className="g-pass">{text}</p>
              </li>
            ))}
          </ol>
          <p className="g-note">Documents are masked before they are stored, so retrieval never returns raw personal data. The default embedder is local and matches words, not meaning; a model-backed one slots in behind the same interface.</p>
        </div>
      </div>
    </div>
  )
}
