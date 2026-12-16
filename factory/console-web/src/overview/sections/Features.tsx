// Everything on the line: one card per major capability, grouped by what it is for. Colour keeps the site's meanings:
// ink = the factory at work, orange = a person acts or decides, so only the cards that wait on someone carry it.
import type { CSSProperties } from 'react'

type F = { tag: string; title: string; text: string; code?: string; person?: boolean; isNew?: boolean; wide?: boolean }

const GROUPS: { id: string; name: string; items: F[] }[] = [
  {
    id: 'understand', name: 'Understand the ask',
    items: [
      { tag: 'clarify', title: 'Learned clarification', text: 'Predicts each answer before asking, then asks less as its guesses keep matching your work.', code: 'C0 → C1 → C2', person: true },
      { tag: 'guardrails', title: 'Input guardrails', text: 'Emails, phones, card numbers, IDs and secrets are masked before any model sees the ticket.', code: '[EMAIL_1]', isNew: true },
      { tag: 'knowledge', title: 'Knowledge base', text: 'Upload your docs. They are chunked, embedded and retrieved to sharpen the questions and the spec.', code: 'factory kb add', isNew: true },
    ],
  },
  {
    id: 'build', name: 'Build and verify',
    items: [
      { tag: 'verify', title: 'Four-way verification', text: 'QA, end-to-end, performance and security run at once. A failure returns only its evidence.', code: 'retries ≤ 3' },
      { tag: 'sealed', title: 'Sealed scenarios', text: 'QA writes acceptance scenarios from the spec that the Dev agent never sees.', code: 'sha256 sealed' },
      { tag: 'missions', title: 'Missions', text: 'A ticket too big for one change is split into milestones you approve once.', code: '/approve-mission', person: true },
    ],
  },
  {
    id: 'ship', name: 'Ship and run',
    items: [
      { tag: 'release', title: 'Canary and rollback', text: 'Deploys to staging, watches the error budget and rolls back by itself, opening an incident.', code: 'budget 1%' },
      { tag: 'chores', title: 'Chore recipes', text: 'Dependency bumps, lint fixes and docs sync run on their own lane with their own budget.', code: 'recipes/*.yaml' },
      { tag: 'charters', title: 'Charters', text: 'Standing goals that watch a signal and file tickets. They never edit code.', code: 'sentry-clean' },
    ],
  },
  {
    id: 'control', name: 'Stay in control',
    items: [
      { tag: 'gates', title: 'Human gates and trust', text: 'You approve the spec and review every PR. Plan approval relaxes only as a repo earns trust.', code: 'L0 · L1 · L2', person: true },
      { tag: 'steer', title: 'Steer, pause, hand off', text: 'Send a note the next agent reads, pause a ticket, or take the worktree into your own session.', code: 'factory steer' },
      { tag: 'policy', title: 'Hooks and budgets', text: 'Deterministic checks on transitions and edits, a per-ticket budget and a daily spend cap.', code: 'hard $30 · daily $100' },
    ],
  },
  {
    id: 'improve', name: 'Measure and improve',
    items: [
      { tag: 'scorers', title: 'Six scorers', text: 'Every run is graded on compliance, coverage, redundancy, verbosity, feedback and scope.', code: 'code check + judge' },
      { tag: 'benchmarks', title: 'Benchmarks', text: 'Replay real tickets against model and skill variants. The winner becomes the default through a PR.', code: 'factory bench' },
      { tag: 'improver', title: 'Self-improvement', text: 'Repeated low scores become a pull request against the factory itself. A person merges it.', code: 'factory improve', person: true },
    ],
  },
  {
    id: 'access', name: 'Run it your way',
    items: [
      { tag: 'sandbox', title: 'Sandbox per ticket', text: 'Commands run in a throwaway container with no secrets and an allowlisted network.', code: 'docker · no keys' },
      { tag: 'redteam', title: 'Red team', text: 'A separate team attacks a staging copy and files a Critical bug when it gets in.', code: 'plants + probes' },
      { tag: 'access', title: 'Console, CLI and MCP', text: 'Operate it from the console, the terminal or any Claude Code session, on your tailnet.', code: 'factory console' },
    ],
  },
]

export const FEATURE_COUNT = GROUPS.reduce((n, g) => n + g.items.length, 0)

export default function Features() {
  return (
    <div className="features">
      {GROUPS.map((g, gi) => (
        <section key={g.id} className="fgroup reveal" style={{ '--i': gi } as CSSProperties} aria-labelledby={`fg-${g.id}`}>
          <h3 id={`fg-${g.id}`}><span aria-hidden="true">{String(gi + 1).padStart(2, '0')}</span>{g.name}</h3>
          <ul>
            {g.items.map((f, i) => (
              <li key={f.tag} className="feat lit" data-person={f.person || undefined} data-new={f.isNew || undefined} style={{ '--i': i } as CSSProperties}>
                <p className="ftag"><i aria-hidden="true" />{f.tag}{f.isNew && <em>New</em>}</p>
                <h4>{f.title}</h4>
                <p>{f.text}</p>
                {f.code && <code>{f.code}</code>}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  )
}
