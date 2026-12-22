// The facts the page draws. Every line here is true of the repository: the states are stages/blueprint.yaml, the agents
// are factory/agents/*.yaml, the capabilities are commands and files that exist.

export type State = { name: string; short: string; key: string; yaml: [string, string][]; text: string; who: string; human?: boolean }

export const STATES: State[] = [
  { name: 'Intake', short: 'Intake', key: 'intake', yaml: [['poll', '3m'], ['next', 'clarify']], who: 'The poller, plain code', text: 'The poller picks up a ticket assigned to the Factory Bot. Plain code: no model is called.' },
  { name: 'Clarify', short: 'Clarify', key: 'clarify', yaml: [['agents', '[pm, tpm]'], ['questions', '≤5']], who: 'PM and TPM', text: 'PM and TPM draft at most five numbered questions, with documents you uploaded as background. Posted as one short comment.' },
  { name: 'Awaiting the creator', short: 'Answers', key: 'awaiting-creator', yaml: [['gate', 'creator'], ['remind', '24h'], ['block', '72h']], who: 'You, the creator', human: true, text: 'The ticket creator answers. A reminder goes out at 24 hours; at 72 the ticket is marked blocked.' },
  { name: 'Spec', short: 'Spec', key: 'spec', yaml: [['agent', 'pm'], ['criteria', 'given/when/then']], who: 'PM', text: 'The answers become a spec of 15 lines or fewer, with Given/When/Then acceptance criteria.' },
  { name: 'Approve', short: 'Approve', key: 'approve', yaml: [['gate', 'creator'], ['command', '/approve']], who: 'You, the creator', human: true, text: 'The creator replies /approve. No code is written before this; any other reply revises the spec.' },
  { name: 'Plan', short: 'Plan', key: 'plan', yaml: [['agent', 'lead'], ['writes', 'plan.json']], who: 'Lead', text: 'The Lead splits the work into subtasks with owners and decides where the blueprint offers a choice.' },
  { name: 'Implement', short: 'Build', key: 'implement', yaml: [['agent', 'dev'], ['tests', 'first']], who: 'Dev', text: 'Dev agents write the tests first, implement in their own worktree, then review their own diff.' },
  { name: 'Verify', short: 'Verify', key: 'verify', yaml: [['parallel', '[qa, e2e, perf, sec]'], ['sealed', 'yes'], ['retries', '3']], who: 'QA, E2E, Perf and Security', text: 'Four verifiers run at once, plus acceptance scenarios QA sealed from the spec that Dev never saw. A failure sends back only its evidence, up to three times.' },
  { name: 'Report', short: 'Report', key: 'report', yaml: [['agent', 'lead'], ['writes', 'report.md']], who: 'Lead', text: 'The Lead alone writes the report: what each agent did, results per criterion, risks.' },
  { name: 'Pull request', short: 'PR', key: 'pull-request', yaml: [['by', 'orchestrator'], ['attach', 'report.md']], who: 'The orchestrator', text: 'The orchestrator opens the PR with the report attached and links it in Jira.' },
  { name: 'Review', short: 'Review', key: 'review', yaml: [['gate', 'reviewer']], who: 'You, the reviewer', human: true, text: 'A person reviews and merges. The factory never merges its own work.' },
  { name: 'Deploy', short: 'Deploy', key: 'deploy', yaml: [['to', 'staging'], ['agent', 'release']], who: 'Release', text: 'After the merge, the Release agent deploys the change to staging.' },
  { name: 'Canary', short: 'Canary', key: 'canary', yaml: [['error-budget', '1%'], ['rollback', 'auto']], who: 'Release', text: 'The change runs on a canary. If errors break the budget, it rolls back on its own and opens an incident ticket.' },
  { name: 'Released', short: 'Released', key: 'released', yaml: [['writes', 'release.md']], who: 'Release', text: 'Promoted, with a short release note linked back to the ticket.' },
  { name: 'Monitor', short: 'Monitor', key: 'monitor', yaml: [['days', '14'], ['feeds', '[revert-rate, mttr]']], who: 'Scorers', text: 'For 14 days, reverts, incidents and linked bugs feed the revert-rate and recovery-time metrics and the retro.' },
]

// the route is read in four stretches
export const GROUPS: [string, number, number][] = [['Understand', 0, 5], ['Build', 5, 9], ['Review', 9, 11], ['Ship', 11, 15]]

export type Row = { name: string; text: string; where: string; person?: boolean; isNew?: boolean }
export const REGISTER: { group: string; rows: Row[] }[] = [
  { group: 'Understand the ask', rows: [
    { name: 'Learned clarification', text: 'Predicts each answer before asking, then asks less as its guesses keep matching your work.', where: 'C0 → C1 → C2', person: true },
    { name: 'Input guardrails', text: 'Emails, phones, card numbers, IDs and secrets are masked before any model sees the ticket.', where: '[EMAIL_1]', isNew: true },
    { name: 'Knowledge base', text: 'Upload your docs. They are chunked, embedded and retrieved to sharpen the questions and the spec.', where: 'factory kb add', isNew: true },
  ] },
  { group: 'Build and verify', rows: [
    { name: 'Four-way verification', text: 'QA, end-to-end, performance and security run at once. A failure returns only its evidence.', where: 'retries ≤ 3' },
    { name: 'Sealed scenarios', text: 'QA writes acceptance scenarios from the spec that the Dev agent never sees.', where: 'sha256 sealed' },
    { name: 'Missions', text: 'A ticket too big for one change is split into milestones you approve once.', where: '/approve-mission', person: true },
  ] },
  { group: 'Ship and run', rows: [
    { name: 'Canary and rollback', text: 'Deploys to staging, watches the error budget and rolls back by itself, opening an incident.', where: 'error budget 1%' },
    { name: 'Chore recipes', text: 'Dependency bumps, lint fixes and docs sync run on their own lane with their own budget.', where: 'automations/*.yaml' },
    { name: 'Charters', text: 'Standing goals that watch a signal and file tickets. They never edit code.', where: 'charters/*.yaml' },
  ] },
  { group: 'Teams and control', rows: [
    { name: 'Projects and roles', text: 'Each team gets a project with its own repos and people. Roles are per project; one ticket can change several repos.', where: 'PAY → api, web' },
    { name: 'Human gates and trust', text: 'You approve the spec and review every PR. Plan approval relaxes only as a repo earns trust.', where: 'L0 · L1 · L2', person: true },
    { name: 'Steer, pause, hand off', text: 'Send a note the next agent reads, pause a ticket, or take the worktree into your own session.', where: 'factory steer' },
    { name: 'Hooks and budgets', text: 'Deterministic checks on transitions and edits, a per-ticket budget and a daily spend cap.', where: 'hooks: in factory.yaml' },
  ] },
  { group: 'Measure and improve', rows: [
    { name: 'Six scorers', text: 'Every run is graded on compliance, coverage, redundancy, verbosity, feedback and scope.', where: 'scorers/*.yaml' },
    { name: 'Benchmarks', text: 'Replay real tickets against model and skill variants. The winner becomes the default through a PR.', where: 'factory bench' },
    { name: 'Self-improvement', text: 'Repeated low scores become a pull request against the factory itself. A person merges it.', where: 'factory improve', person: true },
  ] },
  { group: 'Safe by construction', rows: [
    { name: 'Sandbox per ticket', text: 'Commands run in a throwaway container with no secrets and an allowlisted network.', where: 'docker · no keys' },
    { name: 'Red team', text: 'A separate team attacks a staging copy and files a Critical bug when it gets in.', where: 'factory redteam' },
    { name: 'Console, CLI and MCP', text: 'Operate it from the console, the terminal or any Claude Code session, on your tailnet.', where: 'factory console' },
  ] },
]

export const FAQ: [string, string][] = [
  ['Does it merge its own pull requests?', 'No. A person reviews and merges every PR. Before any code is written, the ticket creator also approves the spec with /approve, and plans need approval until the factory has earned trust on that repo.'],
  ['Can I steer a run while it’s going?', 'Yes. From the console or any Claude Code session you can send a note that the agent reads at its next turn, pause the run, or hand the worktree over to your own session and resume from the handoff files.'],
  ['What leaves the machine?', 'Ticket text, your answers and retrieved passages go to the model API, after personal data is masked. Documents are masked before they are stored. Agent commands run in a throwaway container with no secrets.'],
  ['Which models does it use?', 'Opus 5.5 for the Lead and Dev, Sonnet 5.5 for the specialists and Haiku 5.5 for scoring. These are starting points: benchmarks on your own past tickets decide the model for each stage.'],
  ['Where does it run?', 'Locally on a Mac for this proof of concept. Only Jira, GitHub and the model API are outside. Agent commands run inside a throwaway container per ticket.'],
  ['What happens to a ticket that’s too big?', 'The TPM sizes every ticket during clarification. One that is too big becomes a mission: the Lead splits it into milestones and child tickets, you approve the split once with /approve-mission, and each child runs the normal line.'],
  ['Can several teams share one factory?', 'Yes. Each team gets a project with its own repos and people. A person sees only the projects they belong to, and what they can do there is their role in that project. Admins see and manage everything, including which repo is used by which project.'],
  ['Who can sign in?', 'Admins create accounts or hand out one-time invite codes. Every change to people or roles asks for confirmation first. Your own model API key and the Jira, Sentry and GitHub connections are added in Settings; tokens stay in the keychain, never in the repo or the logs.'],
  ['What does it need from us?', 'A Jira sandbox project with a Factory Bot user, two private GitHub repos (the pilot app and the factory) and an API key for the models.'],
  ['What does it measure?', 'Every run gets six scores. Factory-wide it also tracks the revert rate within 14 days, human touches per PR, cycle time per stage, the autonomy ratio (work merged with no human edits beyond the gates), code shelf life and incident recovery time.'],
  ['Are these results yet?', 'Not yet. This is the design for a proof of concept. Its numbers will come from seeded runs on the pilot app; the figures quoted from Warp are theirs, from Zach Lloyd’s talk.'],
]

export const LAYERS: [string, string, string][] = [
  ['00', 'Factory as code', 'factory.yaml, agents, stages, skills, scorers and benchmarks, all versioned in git.'],
  ['01', 'Data and context', 'SQLite state, every transcript under runs/, lessons in a local vector store, a code graph.'],
  ['02', 'Compute', 'One Docker container per ticket, network limited to an allowlist, no secrets inside.'],
  ['03', 'Inference', 'A harness over the Agent SDK and Claude Code; benchmarks set the model for each stage.'],
  ['04', 'Improvement', 'Metrics, six scorers, per-stage benchmarks and an improver that opens PRs.'],
  ['05', 'Orchestration', 'The blueprint as an enforced state graph, rework limits, live steering and handoff.'],
  ['06', 'Access', 'A Jira poller, GitHub PRs, a factory MCP server and CLI, a local console.'],
]
