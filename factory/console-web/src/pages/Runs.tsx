import { useEffect, useState } from "react";
import { ago, clock, get, label, post, tidy, useLive, usd, type TicketRow } from "../api";
import type { Go } from "../App";
import { useAuth } from "../auth";
import { useRef } from "react";
import { Changes } from "./Changes";
import { Icon, Markdown, MiniLine, Plate, Skeleton, Waits, type LineShape } from "../ui";

type Detail = {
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

type Mission = {
  milestones: { id: string; title: string; goal: string; status: string; sealed: { status?: string; count?: number } }[];
  children: { id: string; title: string; milestone: string; depends_on: string[]; ticket: string | null; repo?: string; state: string | null; status: string }[];
};

type StepError = { state: string; kind: string; message: string; count: number; at: number; retry_at: number | null; held: boolean };

type HookBlock = { from: string; to: string; hooks: string[]; reason: string; at: number };

/** What the person does at each gate, in one plain sentence (the gate's own description is in its tooltip). */
const YOUR_MOVE: Record<string, { title: string; how: string; command?: string }> = {
  "awaiting-creator": { title: "Answer the questions", how: "The factory asked in the thread. Reply with numbered answers; it writes the spec from them." },
  "awaiting-approval": { title: "Approve the spec", how: "Read the spec under Artifacts. Approve it, or reply with what to change and it revises.", command: "/approve" },
  "awaiting-plan-approval": { title: "Approve the plan", how: "Read the plan under Artifacts. Approve it, or comment on a line and the Lead revises it.", command: "/approve-plan" },
  "awaiting-mission-approval": { title: "Approve the mission", how: "The ticket is too big for one pull request, so it was split into milestones (below). Approve them, or reply to revise.", command: "/approve-mission" },
  "awaiting-review": { title: "Review the pull request", how: "Review it where it lives. Requested changes come back to the Dev; merging is yours alone." },
  blocked: { title: "Unblock it", how: "Nobody replied in time, so the ticket stopped. Reply in the thread and it picks up where it left off." },
  escalated: { title: "Decide what happens next", how: "The factory stopped here. A reply or a note does not restart it: read the latest comment, then run `factory resume <ticket> --here` to carry on where it stopped, or `factory resume <ticket>` to start again from clarify." },
  "over-budget": { title: "Raise the budget or stop", how: "The ticket reached its hard budget. Steer it with a narrower plan, or leave it stopped." },
  "handed-off": { title: "It is in your session", how: "The ticket was handed to a person's own Claude Code session. Hand it back when you're done." },
};

type Filter = "all" | "waiting" | "moving" | "finished";

/** What a person may do to a ticket is their role in its project, not an account-wide switch. */
const acts = (d: { your_role: string | null }) => d.your_role === "manager" || d.your_role === "operator";

export function Runs({ version, go, selected, toast, now, start }: { version?: string; go: Go; selected?: string; toast: (m: string) => void; now?: number; start?: () => void }) {
  const { data: rows, error } = useLive<TicketRow[]>("/api/tickets", version);
  const several = useAuth().projects.length > 1;
  const { data: shape } = useLive<LineShape>(rows ? "/api/blueprint" : null, "static");
  const [filter, setFilter] = useState<Filter>("all");
  const key = selected ?? rows?.[0]?.key;
  // On narrow screens the detail sits under the list: bring it into view when a ticket is chosen.
  useEffect(() => {
    if (selected && window.innerWidth < 1200) document.getElementById("run-detail")?.scrollIntoView({ block: "start" });
  }, [selected]);
  const shown = (rows ?? []).filter((r) =>
    filter === "all" ? true : filter === "waiting" ? r.human && !r.terminal : filter === "moving" ? !r.human && !r.terminal : r.terminal);
  const counts = {
    all: rows?.length ?? 0,
    waiting: rows?.filter((r) => r.human && !r.terminal).length ?? 0,
    moving: rows?.filter((r) => !r.human && !r.terminal).length ?? 0,
    finished: rows?.filter((r) => r.terminal).length ?? 0,
  };

  return (
    <>
      <section className="head">
        <div>
          <p className="page">Runs</p>
          <h1>Every ticket the factory has taken</h1>
          <p className="lede">Where each one is and what it cost. Open one for its thread, agents and artifacts, or to steer it.</p>
        </div>
      </section>
      {error && <div className="empty" role="alert"><h2>The console can't read the runs</h2><p>{error}</p></div>}
      {!rows && !error && (
        <div className="split"><div className="card"><Skeleton lines={6} /></div><div className="card"><Skeleton lines={8} /></div></div>
      )}
      {rows && rows.length === 0 && (
        <div className="empty">
          <h2>No ticket has reached the factory yet</h2>
          <p>Start one here, or assign a ticket to the Factory Bot in the tracker. It shows up at intake within seconds.</p>
          {start && <button className="btn" onClick={start}><Icon name="plus" size={16} />Start a ticket</button>}
        </div>
      )}
      {rows && rows.length > 0 && (
        <div className="split">
          <section className="card flush" aria-label="All runs">
            <div className="board-filter">
              <div className="seg" role="group" aria-label="Show">
                {([["all", "All"], ["waiting", "Waiting on a person"], ["moving", "Moving"], ["finished", "Finished"]] as const).map(([f, name]) => (
                  <button key={f} type="button" aria-pressed={filter === f} onClick={() => setFilter(f)}>
                    {f === "waiting" && <Icon name="person" size={13} />}{name} <span className="faint">{counts[f]}</span>
                  </button>
                ))}
              </div>
            </div>
            <div className="table-wrap">
              <table className="board">
                <thead>
                  <tr><th style={{ minWidth: 200 }}>Ticket</th><th>Station</th><th className="num">Cost, updated</th></tr>
                </thead>
                <tbody>
                  {shown.map((r) => {
                    const waits = r.human && !r.terminal;
                    return (
                      <tr key={r.key} className={`click${r.key === key ? " sel" : ""}${waits ? " person" : ""}`} tabIndex={0}
                        aria-selected={r.key === key} aria-label={`${r.key}: ${r.title}, at ${label(r.state)}`}
                        onClick={() => go("runs", r.key)}
                        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go("runs", r.key); } }}>
                        <td>
                          <div className="title" title={r.title}>{r.title}</div>
                          <div className="who"><Plate k={r.key} tone={r.terminal ? "done" : waits ? "person" : "line"} /><span className="src">{source(r.source)}{several && r.project_name ? ` · ${r.project_name}` : ""}</span></div>
                        </td>
                        <td>
                          <StateChip state={r.state} human={r.human} terminal={r.terminal} paused={r.paused} />
                          <MiniLine bp={shape} state={r.state} />
                          {r.pr && <div><a className="pr" href={r.pr.url} target="_blank" rel="noreferrer" onClick={(e) => e.stopPropagation()}>PR #{r.pr.number}{r.draft ? ", draft" : ""}</a></div>}
                        </td>
                        <td className="num">{usd(r.cost_usd, 3)}<div className="faint" style={{ marginTop: 4 }} title={new Date(r.updated_at * 1000).toLocaleString()}>{ago(r.updated_at, now)}</div></td>
                      </tr>
                    );
                  })}
                  {shown.length === 0 && <tr><td colSpan={3} className="muted" style={{ padding: 20 }}>No ticket here right now.</td></tr>}
                </tbody>
              </table>
            </div>
          </section>
          {key && <TicketDetail ticketKey={key} version={version} toast={toast} now={now} />}
        </div>
      )}
    </>
  );
}

const source = (s: string) => (s.startsWith("charter:") ? `filed by charter ${s.slice(8)}` : s.startsWith("recipe:") ? `filed by recipe ${s.slice(7)}` : `from the ${s}`);

export function StateChip({ state, human, terminal, paused }: { state: string; human: boolean; terminal?: boolean; paused?: boolean }) {
  const cls = terminal ? "chip quiet" : human ? "chip person" : "chip line";
  const waits = human && !terminal;
  return (
    <span style={{ display: "inline-flex", gap: 6, flexWrap: "wrap" }}>
      <span className={cls} title={waits ? "Waits on a person" : terminal ? "Finished" : "The factory is working on it"}>
        {waits && <Waits size={13} />}
        {label(state)}
      </span>
      {paused && <span className="chip person"><Icon name="pause" size={13} />Paused</span>}
    </span>
  );
}

const TABS = ["Timeline", "Thread", "Changes", "Agents", "Artifacts", "Scores", "Predictions"] as const;

function TicketDetail({ ticketKey, version, toast, now }: { ticketKey: string; version?: string; toast: (m: string) => void; now?: number }) {
  const { data: d, error, reload } = useLive<Detail>(`/api/tickets/${encodeURIComponent(ticketKey)}`, version);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Timeline");
  if (error)
    return (
      <div className="card empty" role="alert">
        <h2>No ticket called {ticketKey}</h2>
        <p>It may have been typed wrong, or it hasn't reached the factory yet. Ticket ids look like FACT-7.</p>
        <a className="btn" href="#/runs">Back to all runs</a>
      </div>
    );
  if (!d) return <div className="card" aria-busy="true"><Skeleton lines={2} /><div style={{ height: 24 }} /><Skeleton lines={6} /></div>;
  const pr = d.flags.pr as { number: number; url: string } | undefined;
  const terminal = ["done", "rejected"].includes(d.state);
  const waits = d.human && !terminal;
  const passed = d.scores.filter((s) => s.passed).length;
  const count: Partial<Record<(typeof TABS)[number], string>> = {
    Changes: d.flags.changed?.length ? String(d.flags.verify?.changed_files?.length || d.flags.changed.length) : undefined,
    Thread: String(d.comments.length), Agents: String(d.runs.length),
    Scores: d.scores.length ? `${passed}/${d.scores.length}` : undefined, Predictions: d.predictions.length ? String(d.predictions.length) : undefined,
  };

  return (
    <section className="card detail" id="run-detail" aria-label={`${d.key} detail`}>
      <a className="back" href="#/runs">All runs</a>
      <div className="detail-head">
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="meta">
            <Plate k={d.key} tone={terminal ? "done" : waits ? "person" : "line"} />
            <span>{d.type}</span>
            {d.work_type && <span className="tag" style={{ margin: 0 }}>{d.work_type}</span>}
            {d.size && <span className="tag" style={{ margin: 0 }} title="Size">{d.size}</span>}
            <span className="status-end"><StateChip state={d.state} human={d.human} terminal={terminal} paused={d.paused} /></span>
          </div>
          <h2>{d.title}</h2>
        </div>
      </div>

      <Route d={d} />

      <dl className="facts">
        {d.project_name && <div><dt>Project</dt><dd>{d.project_name}</dd></div>}
        {d.repos.length > 0 && <div><dt>{d.repos.length > 1 ? "Repos" : "Repo"}</dt><dd className="mono">{d.repos.join(", ")}</dd></div>}
        <div><dt>Creator</dt><dd>{d.creator}</dd></div>
        <div><dt>Spent</dt><dd className="mono">{usd(d.cost_usd, 3)}</dd></div>
        {pr && <div><dt>Pull request</dt><dd><a href={pr.url} target="_blank" rel="noreferrer">#{pr.number}{d.flags.draft ? ", draft" : ""}</a></dd></div>}
        {d.hook_runs.length > 0 && <div><dt>Hooks</dt><dd>{d.hook_runs.filter((r) => r.ok).length} passed, {d.hook_runs.filter((r) => !r.ok).length} failed</dd></div>}
      </dl>
      {(d.flags.clarify_level || d.flags.sealed) && (
        <dl className="kv" style={{ marginBottom: 18 }}>
          {d.flags.clarify_level && (<><dt>Clarification</dt><dd>{cap(tidy(d.flags.clarify_reason))}<span className="tag" title="Clarification level">{d.flags.clarify_level}</span></dd></>)}
          {d.flags.sealed && (<><dt>Sealed scenarios</dt><dd>{sealedLine(d.flags.sealed, d.flags.verify?.sealed)}</dd></>)}
        </dl>
      )}

      {acts(d) && d.flags.hook_block && d.flags.hook_block.from === d.state && <HookHold d={d} block={d.flags.hook_block} toast={toast} reload={reload} />}
      {d.flags.error && d.flags.error.state === d.state && <StepProblem d={d} error={d.flags.error} toast={toast} reload={reload} now={now} />}
      {acts(d) && <Actions d={d} waits={waits} toast={toast} reload={reload} />}
      {d.mission ? <MissionPanel m={d.mission} /> : d.flags.mission_plan?.milestones ? <MissionPanel m={planned(d.flags.mission_plan)} /> : null}

      <div className="tabs" role="tablist" aria-label={`${d.key} records`}>
        {TABS.map((t) => (
          <button key={t} role="tab" id={`tab-${t}`} aria-selected={tab === t} aria-controls="tabpanel" onClick={() => setTab(t)}>
            {t}{count[t] ? <span className="n">{count[t]}</span> : null}
          </button>
        ))}
      </div>
      <div role="tabpanel" id="tabpanel" aria-labelledby={`tab-${tab}`}>
        {tab === "Timeline" && <Timeline d={d} now={now} />}
        {tab === "Thread" && <Thread d={d} />}
        {tab === "Changes" && <Changes ticketKey={d.key} version={version} prUrl={pr?.url.startsWith("http") ? pr.url : undefined} checked={{ spec: d.spec, verify: d.flags.verify }} />}
        {tab === "Agents" && <Agents d={d} />}
        {tab === "Artifacts" && <Artifacts d={d} />}
        {tab === "Scores" && <ScoresTab d={d} />}
        {tab === "Predictions" && <Predictions d={d} />}
      </div>
    </section>
  );
}

const cap = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);

/** The stations this ticket has passed, in order, ending where it is now. */
function Route({ d }: { d: Detail }) {
  const path: string[] = [];
  for (const t of [...d.transitions].sort((a, b) => a.at - b.at)) {
    if (!path.length && t.from_state) path.push(t.from_state);
    if (path[path.length - 1] !== t.to_state) path.push(t.to_state);
  }
  if (!path.length) path.push(d.state);
  const isHuman = (s: string) => s.startsWith("awaiting") || ["blocked", "escalated", "over-budget", "handed-off"].includes(s);
  const ref = useRef<HTMLOListElement>(null);
  useEffect(() => { if (ref.current) ref.current.scrollLeft = ref.current.scrollWidth; }, [path.length]);
  return (
    <ol className="route" aria-label="Route so far" tabIndex={0} ref={ref}>
      {path.map((s, i) => {
        const now = i === path.length - 1;
        return (
          <li key={`${s}${i}`} className={`${now ? "now" : ""}${isHuman(s) ? " person" : ""}`} aria-current={now ? "step" : undefined}>
            <i aria-hidden="true" />{label(s)}
          </li>
        );
      })}
    </ol>
  );
}

/** Before /approve-mission the mission exists only as a plan: show it the same way, every milestone "planned". */
function planned(p: { milestones: { id: string; title: string; goal: string }[]; children: { id: string; title: string; milestone: string; depends_on: string[] }[] }): Mission {
  return {
    milestones: p.milestones.map((m) => ({ ...m, status: "planned", sealed: {} })),
    children: p.children.map((c) => ({ ...c, ticket: null, state: null, status: "waits for approval" })),
  };
}

function MissionPanel({ m }: { m: Mission }) {
  return (
    <section className="mission" aria-label="Mission">
      <p className="muted" style={{ margin: 0, fontSize: 13 }}>
        {m.milestones.some((x) => x.sealed.status === "sealed")
          ? "Milestones close in order, each only when its sealed checks pass on main."
          : "Milestones close in order, each once its tickets have landed."}
      </p>
      <ol>
        {m.milestones.map((ms) => (
          <li key={ms.id} className="ms">
            <div className="row" style={{ justifyContent: "space-between" }}>
              <b><span className="tag" style={{ margin: "0 8px 0 0" }}>{ms.id}</span>{ms.title}</b>
              <span className="chip quiet">{ms.status}{ms.sealed.status === "sealed" ? `, ${ms.sealed.count} sealed` : ""}</span>
            </div>
            <div className="muted" style={{ fontSize: 13, marginTop: 4 }}>{ms.goal}</div>
            <ul>
              {m.children.filter((c) => c.milestone === ms.id).map((c) => (
                <li key={c.id}>
                  {c.title}: {c.ticket ? <a href={`#/runs/${c.ticket}`}>{c.ticket}</a> : "not filed yet"}
                  {c.depends_on.length ? `, after ${c.depends_on.map((id) => m.children.find((x) => x.id === id)?.title ?? id).join(", ")}` : ""}
                  {c.repo && <span className="chip quiet" title="The repo this ticket changes">{c.repo}</span>}
                  <span className="tag">{c.state ?? c.status}</span>
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ol>
    </section>
  );
}

function sealedLine(s: { status: string; setup?: string; count?: number; criteria?: number[] }, run?: { status: string; passed?: number; total?: number }) {
  if (s.status === "not-configured") return "Not set up for this repo (no sealed command in its profile)";
  if (s.status === "none") return "QA wrote none";
  if (s.status === "unusable") return "Not used: their own setup failed on today's code, twice. Check the criteria by hand";
  const covered = `${s.count} sealed before the Dev started, covering criteria ${(s.criteria ?? []).join(", ")}${s.setup === "ok" ? ", setup proven on main" : ""}`;
  if (!run || run.status !== "ran") return covered;
  return `${covered}. Last verify: ${run.passed} of ${run.total} passed`;
}

function useAct(toast: (m: string) => void, reload: () => void) {
  const [busy, setBusy] = useState(false);
  const act = async (fn: () => Promise<unknown>, msg: string) => {
    setBusy(true);
    try {
      await fn();
      toast(msg);
      reload();
      return true;
    } catch (e) {
      toast(String(e).replace(/^Error: /, ""));
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, act };
}

/** The last step failed: what went wrong, and whether the factory is still trying or waits for a person. */
function StepProblem({ d, error, toast, reload, now }: { d: Detail; error: StepError; toast: (m: string) => void; reload: () => void; now?: number }) {
  const { busy, act } = useAct(toast, reload);
  const mins = error.retry_at ? Math.ceil((error.retry_at - (now ?? Date.now() / 1000)) / 60) : 0;
  const next = error.held
    ? `It failed ${error.count} times in a row, so the factory stopped trying. Fix the cause, then retry.`
    : `Tried ${error.count === 1 ? "once" : `${error.count} times`}. The factory tries again ${mins > 1 ? `in ${mins} minutes` : "in under a minute"}.`;
  return (
    <div className="banner inline" role="status">
      <span><b>{error.held ? "Stopped" : "Having trouble"} at {label(error.state)}.</b> {error.message}<br /><span className="muted">{next}</span></span>
      {acts(d) && (
        <div className="row">
          <button className={`btn small${error.held ? " primary" : ""}`} disabled={busy}
            onClick={() => act(() => post(`/api/tickets/${d.key}/resume`, {}), `${d.key} tries again now`)}>Retry now</button>
        </div>
      )}
    </div>
  );
}

function HookHold({ d, block, toast, reload }: { d: Detail; block: HookBlock; toast: (m: string) => void; reload: () => void }) {
  const [note, setNote] = useState("");
  const { busy, act } = useAct(toast, reload);
  const tpm = block.hooks.some((h) => h.includes("tpm-note"));
  return (
    <div className="banner inline" role="status">
      <span><b>Held at {label(block.from)} by {block.hooks.join(", ")}.</b> The move to {label(block.to)} waits for a person. {block.reason}</span>
      <div className="row">
        {tpm && (
          <input type="text" aria-label="TPM note" value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: "1 1 320px" }}
            placeholder="Rollout order, backfill, and how to roll the migration back" />
        )}
        {tpm && (
          <button className="btn small primary" disabled={busy || note.trim().length < 20}
            title={note.trim().length < 20 ? "At least 20 characters" : undefined}
            onClick={() => act(() => post(`/api/tickets/${d.key}/tpm-note`, { note }), `TPM note added; ${d.key} retries the move`)}>Add TPM note and retry</button>
        )}
        <button className="btn small" disabled={busy}
          onClick={() => act(() => post(`/api/tickets/${d.key}/hooks/retry`, {}), `${d.key} retries the move on the next tick`)}>Retry the move</button>
      </div>
    </div>
  );
}

/** The person's controls. When the ticket waits on a person, "Your move" leads; otherwise steering does. */
function Actions({ d, waits, toast, reload }: { d: Detail; waits: boolean; toast: (m: string) => void; reload: () => void }) {
  const [note, setNote] = useState("");
  const [answer, setAnswer] = useState("");
  const { busy, act } = useAct(toast, reload);
  const unread = d.notes.filter((n) => !n.read_at).length;
  const move = YOUR_MOVE[d.state];

  const reply = (
    <form className="steer" onSubmit={(e) => {
      e.preventDefault();
      if (!answer.trim()) return;
      act(() => post(`/api/tickets/${d.key}/answer`, { text: answer }), `Replied on ${d.key} as ${d.creator}`).then((ok) => ok && setAnswer(""));
    }}>
      <label htmlFor="answer">Reply as {d.creator} in the local tracker</label>
      <textarea id="answer" rows={waits ? 3 : 2} value={answer} onChange={(e) => setAnswer(e.target.value)}
        placeholder={d.state === "awaiting-creator" ? "Numbered answers, for example: 1. Members of the project" : "Your reply"} />
      <div className="row">
        <button className={`btn small${waits && !move?.command ? " primary" : ""}`} disabled={busy || !answer.trim()}><Icon name="send" size={15} />Post reply</button>
        {move?.command && (
          <button type="button" className="btn small person" disabled={busy}
            onClick={() => act(() => post(`/api/tickets/${d.key}/answer`, { text: move.command }), `${move.command} posted on ${d.key}`)}>
            <Icon name="check" size={15} />{move.title}
          </button>
        )}
      </div>
    </form>
  );
  const steer = (
    <form className="steer" onSubmit={(e) => {
      e.preventDefault();
      if (!note.trim()) return;
      act(() => post(`/api/tickets/${d.key}/steer`, { note }), `Note queued for ${d.key}'s next agent turn`).then((ok) => ok && setNote(""));
    }}>
      <label htmlFor="steer-note">Steer: a note the next agent reads{unread ? ` (${unread} waiting to be read)` : ""}. It never reaches the ticket thread.</label>
      <textarea id="steer-note" rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Reuse the existing CSV helper in app/utils." />
      <div className="row">
        <button className={`btn small${waits ? "" : " primary"}`} disabled={busy || !note.trim()}><Icon name="steer" size={15} />Send note</button>
        <button type="button" className="btn small ghost" disabled={busy}
          onClick={() => act(() => post(`/api/tickets/${d.key}/${d.paused ? "resume" : "pause"}`), d.paused ? `${d.key} resumed` : `${d.key} paused`)}>
          <Icon name={d.paused ? "play" : "pause"} size={15} />{d.paused ? "Resume ticket" : "Pause ticket"}
        </button>
      </div>
    </form>
  );

  if (waits)
    return (
      <>
        <section className="yours" aria-labelledby="yours-title">
          <header><Waits size={16} /><h3 id="yours-title">Your move: {move?.title.toLowerCase() ?? "a person acts here"}</h3></header>
          <div className="body">
            <p>{move?.how ?? "This station waits for a person before the ticket can move on."}</p>
            {reply}
          </div>
        </section>
        <details className="more" style={{ marginBottom: 16 }}>
          <summary>Steer or pause the ticket</summary>
          <div style={{ paddingTop: 8 }}>{steer}</div>
        </details>
      </>
    );
  return (
    <div className="stack" style={{ marginBottom: 16 }}>
      {steer}
      <details className="more">
        <summary>Reply in the tracker as {d.creator}</summary>
        <div style={{ paddingTop: 8 }}>{reply}</div>
      </details>
    </div>
  );
}

function Timeline({ d, now }: { d: Detail; now?: number }) {
  // Moves and steering notes in one stream, newest first, so the order always matches the clock.
  const items = [
    ...d.transitions.map((t, i) => ({ at: t.at, i, k: `t${i}`, body: (
      <span>
        {t.from_state ? `${label(t.from_state)} → ` : "entered at "}<span className="to">{label(t.to_state)}</span>
        <span className="why">{tidy(t.why)}, {ago(t.at, now)}</span>
      </span>) })),
    ...d.notes.map((n) => ({ at: n.at, i: n.id, k: `n${n.id}`, body: (
      <span>Note from {n.by}{n.read_at ? `, read by ${n.read_by}` : ", waiting for the next agent turn"}<span className="why">{n.note}</span></span>) })),
  ].sort((a, b) => b.at - a.at || b.i - a.i); // newest first; moves recorded in the same second keep their real order
  if (!items.length) return <p className="muted">Nothing has happened on this ticket yet.</p>;
  // Identical steering notes sent in a row show once, with how many times they were sent.
  const notes = new Map(d.notes.map((n) => [`n${n.id}`, `${n.by}|${n.note}|${!!n.read_at}`]));
  const shown: (typeof items[number] & { times: number })[] = [];
  for (const it of items) {
    const sig = notes.get(it.k);
    const last = shown[shown.length - 1];
    if (sig && last && notes.get(last.k) === sig) last.times++;
    else shown.push({ ...it, times: 1 });
  }
  return (
    <ol className="feed">
      {shown.map((x, j) => {
        const dayOf = (t: number) => new Date(t * 1000).toLocaleDateString([], { weekday: "short", month: "short", day: "numeric" });
        const newDay = j === 0 || dayOf(shown[j - 1].at) !== dayOf(x.at);
        return (
          <li key={x.k} className={newDay ? "day-start" : undefined} data-day={newDay ? dayOf(x.at) : undefined}>
            <span className="t" title={new Date(x.at * 1000).toLocaleString()}>{clock(x.at)}</span>
            <span>{x.body}{x.times > 1 && <span className="tag">sent {x.times} times</span>}</span>
          </li>
        );
      })}
    </ol>
  );
}

function Thread({ d }: { d: Detail }) {
  if (!d.comments.length) return <p className="muted">No comments in the tracker yet. The factory's questions and summaries appear here.</p>;
  return (
    <div>
      {d.comments.map((c) => {
        const who = c.bot ? "Factory Bot" : c.author;
        return (
          <article key={c.id} className={`comment${c.bot ? " bot" : ""}`}>
            <span className="av" aria-hidden="true">{c.bot ? "FB" : who.slice(0, 2).toUpperCase()}</span>
            <div>
              <div className="who"><b>{who}</b> at {clock(c.at)}</div>
              <p>{c.body}</p>
            </div>
          </article>
        );
      })}
    </div>
  );
}

function Agents({ d }: { d: Detail }) {
  const [open, setOpen] = useState<{ agent: string; attempt: number } | null>(null);
  const [rec, setRec] = useState<Record<string, any> | null>(null);
  useEffect(() => {
    if (!open) return;
    setRec(null);
    get<Record<string, any>>(`/api/tickets/${d.key}/runs/${open.agent}/${open.attempt}`).then(setRec, (e) => setRec({ error: String(e) }));
  }, [open, d.key]);
  if (!d.runs.length) return <p className="muted">No agent has worked on this ticket yet.</p>;
  return (
    <>
      <p className="faint" style={{ margin: "0 0 10px", fontSize: 12.5 }}>Open an agent for its typed input, output, system prompt and transcript.</p>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Agent</th><th>Stage</th><th>Model</th><th className="num">In</th><th className="num">Out</th><th className="num">Cost</th><th>Result</th></tr></thead>
          <tbody>
            {d.runs.map((r) => (
              <tr key={r.id} className={`click${open?.agent === r.agent && open.attempt === r.attempt ? " sel" : ""}`} tabIndex={0}
                aria-label={`${r.agent} attempt ${r.attempt}, ${r.stage}, ${r.status}`}
                onClick={() => setOpen({ agent: r.agent, attempt: r.attempt })}
                onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); setOpen({ agent: r.agent, attempt: r.attempt }); } }}>
                <td>{r.agent} <span className="faint">#{r.attempt}</span></td>
                <td>{r.stage}</td>
                <td className="mono faint">{r.model.replace("claude-", "")}</td>
                <td className="num">{r.tokens_in.toLocaleString()}</td>
                <td className="num">{r.tokens_out.toLocaleString()}</td>
                <td className="num">{usd(r.cost_usd)}</td>
                <td>{r.status === "ok" ? <span className="chip pass"><Icon name="check" size={13} />ok</span> : <span className="chip fail"><Icon name="x" size={13} />{r.status}</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {open && (
        <div style={{ marginTop: 18, display: "grid", gap: 12 }}>
          <h3 style={{ margin: 0, fontSize: 14, fontWeight: 600 }}>{open.agent} #{open.attempt}: the record</h3>
          {!rec ? <Skeleton lines={4} /> : rec.error ? <p className="error">{rec.error}</p> : (
            <>
              <Block title="Input (typed handoff)" text={rec["input.json"]} />
              <Block title="Output" text={rec["output.json"] ?? rec["output.invalid.json"]} />
              {rec["error.txt"] && <Block title="Schema error" text={rec["error.txt"]} />}
              <details><summary className="muted">System prompt, {(rec.system_prompt as string).length.toLocaleString()} characters</summary><Block text={rec.system_prompt} /></details>
              <details><summary className="muted">Transcript, {(rec.transcript as unknown[]).length} messages</summary><Block text={JSON.stringify(rec.transcript, null, 2)} /></details>
            </>
          )}
        </div>
      )}
    </>
  );
}

function Block({ title, text }: { title?: string; text?: string }) {
  if (!text) return null;
  let shown = text;
  try { shown = JSON.stringify(JSON.parse(text), null, 2); } catch { /* not JSON */ }
  return (
    <div>
      {title && <div className="muted" style={{ fontSize: 13, marginBottom: 6 }}>{title}</div>}
      <pre className="block json" tabIndex={0} aria-label={title ?? "Record"}>{shown}</pre>
    </div>
  );
}

type Version = { kind: string; version: number; owner: string; body: string; created_at: number;
  comments: { id: number; line: number | null; type: string; body: string; by: string; read_at: number | null; read_by: string | null }[] };

function dedupe<T extends { type: string; body: string; by: string }>(cs: T[]): [T, number][] {
  const out: [T, number][] = [];
  for (const c of cs) {
    const hit = out.find(([o]) => o.type === c.type && o.body === c.body && o.by === c.by);
    if (hit) hit[1]++; else out.push([c, 1]);
  }
  return out;
}

function Versioned({ d }: { d: Detail }) {
  const [vs, setVs] = useState<Version[] | null>(null);
  const [sel, setSel] = useState<string | null>(null);
  const [line, setLine] = useState<number | null>(null);
  const [type, setType] = useState("change");
  const [text, setText] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const load = () => get<Version[]>(`/api/tickets/${d.key}/versions`).then(setVs, () => setVs([]));
  useEffect(() => { load(); }, [d.key, d.state]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!vs || !vs.length) return null;
  const cur = vs.find((v) => `${v.kind} v${v.version}` === sel) ?? vs[vs.length - 1];
  return (
    <section aria-label="Versioned artifacts">
      <h3 style={{ margin: "0 0 4px", fontSize: 14, fontWeight: 600 }}>Versioned artifacts</h3>
      <p className="muted" style={{ fontSize: 13, margin: "0 0 10px" }}>Pick a line to comment on. The owning agent ({cur.owner}) reads it at its next turn; a change or blocker on a waiting spec or plan revises it.</p>
      <div className="seg" role="group" aria-label="Version" style={{ marginBottom: 4 }}>
        {vs.map((v) => { const id = `${v.kind} v${v.version}`; return <button key={id} type="button" aria-pressed={v === cur} onClick={() => { setSel(id); setLine(null); }}>{id}{v.comments.length ? <span className="faint">{v.comments.length}</span> : null}</button>; })}
      </div>
      <ol className="lines">
        {cur.body.split("\n").map((ln, i) => (
          <li key={i} className={line === i + 1 ? "sel" : undefined}>
            <button type="button" onClick={() => setLine(i + 1)} title={`Comment on line ${i + 1}`} aria-pressed={line === i + 1}>
              <span className="n" aria-hidden="true" /><span className="tx"><span className="sr">Line {i + 1}: </span>{ln || " "}</span>
            </button>
            {dedupe(cur.comments.filter((c) => c.line === i + 1)).map(([c, n]) => <div key={c.id} className="cm"><span className="tag" style={{ margin: "0 6px 0 0" }}>{c.type}</span>{c.by}: {c.body}{c.read_by ? ` (read by ${c.read_by})` : ""}{n > 1 ? ` ×${n}` : ""}</div>)}
          </li>
        ))}
      </ol>
      {acts(d) && <form className="row" onSubmit={async (e) => {
        e.preventDefault();
        try {
          await post(`/api/tickets/${d.key}/artifacts/${cur.kind}/${cur.version}/comments`, { line, type, body: text });
          setText(""); setMsg("Comment sent"); load();
        } catch (err) { setMsg(String(err).replace(/^Error: /, "")); }
      }}>
        <select aria-label="Comment type" value={type} onChange={(e) => setType(e.target.value)}>
          <option value="change">Change</option><option value="question">Question</option><option value="blocker">Blocker</option>
        </select>
        <input type="text" aria-label="Comment" value={text} onChange={(e) => setText(e.target.value)} style={{ flex: "1 1 260px", width: "auto" }}
          placeholder={line ? `On line ${line}` : "On the whole artifact, or pick a line"} />
        <button className="btn small" disabled={!text.trim()}>Comment</button>
        {msg && <span className="muted" role="status">{msg}</span>}
      </form>}
    </section>
  );
}

function Artifacts({ d }: { d: Detail }) {
  const [path, setPath] = useState<string | null>(d.artifacts.includes("report.md") ? "report.md" : d.artifacts[0] ?? null);
  const [text, setText] = useState<string | null>(null);
  useEffect(() => {
    if (!path) return;
    setText(null);
    get<{ text: string }>(`/api/tickets/${d.key}/artifact?path=${encodeURIComponent(path)}`).then((r) => setText(r.text), (e) => setText(String(e)));
  }, [path, d.key]);
  if (!d.artifacts.length && !d.spec) return <p className="muted">No artifacts yet: the spec, plan, diff and report appear as the ticket moves.</p>;
  return (
    <div className="stack">
      <Versioned d={d} />
      {d.spec && (
        <section className="spec">
          <h3>Spec</h3>
          <p style={{ margin: "0 0 8px" }}>{d.spec.summary}</p>
          <ol>{d.spec.criteria.map((c, i) => <li key={i}>Given {c.given}, when {c.when}, then {c.then}.</li>)}</ol>
          {d.spec.assumptions.length > 0 && <p className="muted" style={{ margin: "8px 0 0" }}>Assumptions: {d.spec.assumptions.join("; ")}</p>}
        </section>
      )}
      {d.plan && (
        <section className="spec">
          <h3>Plan, size {d.plan.size}</h3>
          <ol>{d.plan.subtasks.map((s) => <li key={s.id}><span className="tag" style={{ margin: "0 6px 0 0" }}>{s.owner}</span>{s.title} <span className="faint mono">{s.files.join(", ")}</span></li>)}</ol>
        </section>
      )}
      {d.artifacts.length > 0 && (
        <section>
          <div className="tabs" role="tablist" aria-label="Files">
            {d.artifacts.map((a) => <button key={a} role="tab" aria-selected={a === path} onClick={() => setPath(a)}><Icon name="doc" size={14} />{a}</button>)}
          </div>
          {text === null ? <Skeleton lines={6} /> : path?.endsWith(".md") ? <Markdown text={text} /> : <pre className="block" tabIndex={0} aria-label={path ?? "artifact"}>{text}</pre>}
        </section>
      )}
    </div>
  );
}

function ScoresTab({ d }: { d: Detail }) {
  if (!d.scores.length) return <p className="muted">Not scored yet: the scorers run when the PR opens and again at merge.</p>;
  return (
    <div className="table-wrap">
      <table>
        <thead><tr><th>Scorer</th><th className="num">Score</th><th>Result</th><th>Reason</th></tr></thead>
        <tbody>
          {d.scores.map((s) => (
            <tr key={s.scorer}>
              <td>{cap(label(s.scorer.replace(/_/g, "-")))}</td>
              <td className="num">{s.score.toFixed(2)} <span className="faint">/ {s.threshold.toFixed(2)}</span></td>
              <td>{s.passed ? <span className="chip pass"><Icon name="check" size={13} />pass</span> : <span className="chip fail"><Icon name="x" size={13} />fail</span>}</td>
              <td className="muted" style={{ overflowWrap: "anywhere" }}>{s.reason}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function Predictions({ d }: { d: Detail }) {
  if (!d.predictions.length) return <p className="muted">No questions were asked on this ticket.</p>;
  return (
    <>
      <p className="muted" style={{ marginTop: 0 }}>Each question was sealed with the PM's predicted answer before it was posted. A prediction shows here only after the creator replied, so it can't sway the answer.</p>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Question</th><th>Predicted</th><th>Creator said</th><th>Match</th></tr></thead>
          <tbody>
            {d.predictions.map((p) => (
              <tr key={`${p.round}.${p.qno}`}>
                <td><span className="tag" style={{ margin: "0 8px 0 0" }}>{p.round}.{p.qno}</span>{p.question}{p.leading && <div style={{ marginTop: 6 }}><span className="chip fail"><Icon name="x" size={13} />leading wording</span></div>}</td>
                <td className="muted">{p.predicted ?? <span className="faint">sealed ({p.sealed_hash}…)</span>}</td>
                <td>{p.actual ?? <span className="faint">no reply yet</span>}</td>
                <td>{p.matched === null ? <span className="faint" aria-label="not decided">–</span> : p.matched ? <span className="chip pass"><Icon name="check" size={13} />match</span> : <span className="chip quiet">miss</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
