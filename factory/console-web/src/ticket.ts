/** What /api/tickets/{key} answers with. */
export type Detail = {
  key: string; title: string; description: string; state: string; human: boolean; creator: string; type: string;
  work_type: string | null; size: string | null; round: number; paused: boolean; cost_usd: number;
  spec: { summary: string; criteria: { given: string; when: string; then: string }[]; assumptions: string[] } | null;
  plan: { size: string; subtasks: { id: string; title: string; owner: string; files: string[] }[] } | null;
  project: string | null; project_name: string | null; repos: string[]; your_role: string | null;
  flags: Record<string, any>;
  transitions: { from_state: string | null; to_state: string; why: string; at: number }[];
  runs: { id: number; agent: string; stage: string; attempt: number; model: string; tokens_in: number; tokens_out: number; tokens_cached: number; cost_usd: number; seconds: number; status: string; at: number }[];
  predictions: { round: number; qno: number; question: string; predicted: string | null; confidence: number | null; actual: string | null; matched: number | null; leading: boolean; sealed_hash: string }[];
  comments: { id: string; author: string; body: string; at: number; bot: boolean }[];
  scores: { scorer: string; score: number; threshold: number; passed: number; reason: string; evidence: string[] }[];
  notes: { id: number; note: string; by: string; at: number; read_at: number | null; read_by: string | null }[];
  artifacts: string[];
  mission: Mission | null;
  hook_runs: { id: number; hook: string; scope: string; event: string; ok: boolean; blocking: boolean; output: string; at: number; detail: Record<string, string> }[];
};

/** flags.error: the last step failed. The factory retries by itself, until it is held and a person has to look. */
export type StepError = { state: string; kind: string; message: string; count: number; at: number; retry_at: number | null; held: boolean };
export const stepError = (d: Detail): StepError | null => (d.flags.error && d.flags.error.state === d.state ? d.flags.error : null);

export type Mission = {
  milestones: { id: string; title: string; goal: string; status: string; sealed: { status?: string; count?: number } }[];
  children: { id: string; title: string; milestone: string; depends_on: string[]; ticket: string | null; repo?: string; state: string | null; status: string }[];
};
