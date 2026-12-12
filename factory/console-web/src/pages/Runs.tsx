import { useEffect, useState } from "react";
import { ago, clock, get, label, post, tidy, useLive, usd, type TicketRow } from "../api";
import type { Go } from "../App";

type Detail = {
  key: string; title: string; description: string; state: string; human: boolean; creator: string; type: string;
  work_type: string | null; size: string | null; round: number; paused: boolean; cost_usd: number;
  spec: { summary: string; criteria: { given: string; when: string; then: string }[]; assumptions: string[] } | null;
  plan: { size: string; subtasks: { id: string; title: string; owner: string; files: string[] }[] } | null;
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
  children: { id: string; title: string; milestone: string; depends_on: string[]; ticket: string | null; state: string | null; status: string }[];
};

type HookBlock = { from: string; to: string; hooks: string[]; reason: string; at: number };

export function Runs({ version, go, selected, toast, now }: { version?: string; go: Go; selected?: string; toast: (m: string) => void; now?: number }) {
  const { data: rows, error } = useLive<TicketRow[]>("/api/tickets", version);
  const key = selected ?? rows?.[0]?.key;

  return (
    <>
      <section className="head">
        <div>
          <h1>Runs</h1>
          <p>Every ticket the factory has taken, where it is and what it cost. Open one for its thread, agents and artifacts, or to steer it.</p>
        </div>
      </section>
      {error && <p className="error">{error}</p>}
      {rows && rows.length === 0 && <div className="empty">No ticket has reached the factory yet. Start one from the top bar.</div>}
      {rows && rows.length > 0 && (
        <div className="split">
          <div className="card" style={{ padding: 0 }}>
            <div className="table-wrap">
              <table className="runs-table">
                <thead>
                  <tr><th>Ticket</th><th>Station</th><th className="num">Cost</th><th>Updated</th></tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr
                      key={r.key}
                      className={`click${r.key === key ? " sel" : ""}`}
                      tabIndex={0}
                      aria-selected={r.key === key}
                      onClick={() => go("runs", r.key)}
                      onKeyDown={(e) => e.key === "Enter" && go("runs", r.key)}
                    >
                      <td>
                        <div><span className="mono" style={{ fontWeight: 500 }}>{r.key}</span> <span className="faint" style={{ fontSize: 12.5 }}>via {r.source}</span></div>
                        <div className="muted run-title" style={{ fontSize: 13, overflowWrap: "anywhere" }}>{r.title}</div>
                      </td>
                      <td><StateChip state={r.state} human={r.human} terminal={r.terminal} paused={r.paused} />
                        {r.pr && <div style={{ marginTop: 6, fontSize: 12.5 }}><a href={r.pr.url} target="_blank" rel="noreferrer">PR #{r.pr.number}{r.draft ? " (draft)" : ""}</a></div>}
                      </td>
                      <td className="num">{usd(r.cost_usd, 3)}</td>
                      <td className="faint" style={{ whiteSpace: "nowrap" }}>{ago(r.updated_at, now)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
          {key && <TicketDetail ticketKey={key} version={version} toast={toast} now={now} />}
        </div>
      )}
    </>
  );
}

export function StateChip({ state, human, terminal, paused }: { state: string; human: boolean; terminal?: boolean; paused?: boolean }) {
  const cls = terminal ? "chip quiet" : human ? "chip person" : "chip line";
  const waits = human && !terminal;
  return (
    <span style={{ display: "inline-flex", gap: 6, flexWrap: "wrap" }}>
      <span className={cls} title={waits ? "Waits on a person" : "The factory is working on it"}>
        {waits && (
          <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-label="waits on a person" role="img">
            <circle cx="12" cy="8" r="4" /><path d="M4 21c1.5-4 4.5-6 8-6s6.5 2 8 6" />
          </svg>
        )}
        {label(state)}
      </span>
      {paused && <span className="chip person">Paused</span>}
    </span>
  );
}

const TABS = ["Timeline", "Thread", "Agents", "Artifacts", "Scores", "Predictions"] as const;

function TicketDetail({ ticketKey, version, toast, now }: { ticketKey: string; version?: string; toast: (m: string) => void; now?: number }) {
  const { data: d, error, reload } = useLive<Detail>(`/api/tickets/${encodeURIComponent(ticketKey)}`, version);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Timeline");
  if (error)
    return (
      <div className="card state-card" role="alert">
        <h2>No ticket called {ticketKey}</h2>
        <p className="muted">It may have been typed wrong, or it hasn't reached the factory yet. Ticket ids look like FACT-7.</p>
        <a className="btn" href="#/runs">Back to all runs</a>
      </div>
    );
  if (!d) return <div className="card muted">Loading {ticketKey}…</div>;
  const pr = d.flags.pr as { number: number; url: string } | undefined;

  return (
    <div className="card" aria-label={`${d.key} detail`}>
      <div className="detail-head">
        <div style={{ minWidth: 0, flex: 1 }}>
          <div className="mono faint" style={{ fontSize: 12.5 }}>{d.key} · {d.type} · {d.work_type ?? "work type not set"} {d.size ? `· ${d.size}` : ""}</div>
          <h2>{d.title}</h2>
        </div>
        <StateChip state={d.state} human={d.human} paused={d.paused} />
      </div>
      <dl className="kv" style={{ margin: "14px 0 16px" }}>
        <dt>Creator</dt><dd>{d.creator}</dd>
        <dt>Spent</dt><dd className="mono">{usd(d.cost_usd, 3)}</dd>
        {pr && (<><dt>Pull request</dt><dd><a href={pr.url} target="_blank" rel="noreferrer">#{pr.number}</a>{d.flags.draft ? " (draft)" : ""}</dd></>)}
        {d.flags.clarify_level && (<><dt>Clarification</dt><dd><span className="mono">{d.flags.clarify_level}</span> · {tidy(d.flags.clarify_reason)}</dd></>)}
        {d.flags.sealed && (<><dt>Sealed scenarios</dt><dd>{sealedLine(d.flags.sealed, d.flags.verify?.sealed)}</dd></>)}
        {d.hook_runs.length > 0 && (<><dt>Hooks</dt><dd>{d.hook_runs.filter((r) => r.ok).length} passed · {d.hook_runs.filter((r) => !r.ok).length} failed</dd></>)}
      </dl>

      {d.flags.hook_block && d.flags.hook_block.from === d.state && <HookHold d={d} block={d.flags.hook_block} toast={toast} reload={reload} />}
      {d.mission && <MissionPanel m={d.mission} />}
      <Actions d={d} toast={toast} reload={reload} />

      <div className="tabs" role="tablist" style={{ marginTop: 18 }}>
        {TABS.map((t) => (
          <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}>
            {t}
            {t === "Agents" ? ` ${d.runs.length}` : t === "Thread" ? ` ${d.comments.length}` : t === "Scores" && d.scores.length ? ` ${d.scores.filter((s) => s.passed).length}/${d.scores.length}` : ""}
          </button>
        ))}
      </div>
      {tab === "Timeline" && <Timeline d={d} now={now} />}
      {tab === "Thread" && <Thread d={d} />}
      {tab === "Agents" && <Agents d={d} />}
      {tab === "Artifacts" && <Artifacts d={d} />}
      {tab === "Scores" && <ScoresTab d={d} />}
      {tab === "Predictions" && <Predictions d={d} />}
    </div>
  );
}

function MissionPanel({ m }: { m: Mission }) {
  return (
    <div className="card" style={{ margin: "0 0 14px" }} aria-label="Mission">
      <div className="muted" style={{ fontSize: 13, marginBottom: 6 }}>Mission: milestones close in order, each only when its sealed checks pass on main.</div>
      {m.milestones.map((ms) => (
        <div key={ms.id} style={{ marginBottom: 8 }}>
          <b>{ms.id} · {ms.title}</b> <span className="mono faint">{ms.status}{ms.sealed.status === "sealed" ? ` · ${ms.sealed.count} sealed` : ""}</span>
          <div className="muted" style={{ fontSize: 13 }}>{ms.goal}</div>
          <ul style={{ margin: "4px 0 0", paddingLeft: 18, fontSize: 13 }}>
            {m.children.filter((c) => c.milestone === ms.id).map((c) => (
              <li key={c.id}>
                {c.id} · {c.ticket ? <a href={`#/runs/${c.ticket}`}>{c.ticket}</a> : "not filed yet"} · {c.title}
                {c.depends_on.length ? ` (after ${c.depends_on.join(", ")})` : ""} · <span className="mono">{c.state ?? c.status}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </div>
  );
}

function sealedLine(s: { status: string; count?: number; criteria?: number[] }, run?: { status: string; passed?: number; total?: number }) {
  if (s.status === "not-configured") return "Not set up for this repo (no sealed command in its profile)";
  if (s.status === "none") return "QA wrote none";
  const covered = `${s.count} sealed before the Dev started, covering criteria ${(s.criteria ?? []).join(", ")}`;
  if (!run || run.status !== "ran") return covered;
  return `${covered} · last verify: ${run.passed}/${run.total} passed`;
}

function HookHold({ d, block, toast, reload }: { d: Detail; block: HookBlock; toast: (m: string) => void; reload: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const act = async (path: string, body: unknown, msg: string) => {
    setBusy(true);
    try {
      await post(path, body);
      toast(msg);
      reload();
    } catch (e) {
      toast(String(e).replace(/^Error: /, ""));
    } finally {
      setBusy(false);
    }
  };
  const tpm = block.hooks.some((h) => h.includes("tpm-note"));
  return (
    <div className="banner" role="status" style={{ margin: "0 0 14px" }}>
      <b>Held at {label(block.from)} by {block.hooks.join(", ")}.</b> The move to {label(block.to)} waits for a person. {block.reason}
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
        {tpm && (
          <input type="text" aria-label="TPM note" value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: "1 1 320px" }}
            placeholder="Rollout order, backfill, and how to roll the migration back" />
        )}
        {tpm && (
          <button className="btn small primary" disabled={busy || note.trim().length < 20}
            onClick={() => act(`/api/tickets/${d.key}/tpm-note`, { note }, `TPM note added; ${d.key} retries the move`)}>Add TPM note and retry</button>
        )}
        <button className="btn small" disabled={busy}
          onClick={() => act(`/api/tickets/${d.key}/hooks/retry`, {}, `${d.key} retries the move on the next tick`)}>Retry</button>
      </div>
    </div>
  );
}

function Actions({ d, toast, reload }: { d: Detail; toast: (m: string) => void; reload: () => void }) {
  const [note, setNote] = useState("");
  const [answer, setAnswer] = useState("");
  const [busy, setBusy] = useState(false);
  const act = async (fn: () => Promise<unknown>, msg: string) => {
    setBusy(true);
    try {
      await fn();
      toast(msg);
      reload();
    } catch (e) {
      toast(String(e).replace(/^Error: /, ""));
    } finally {
      setBusy(false);
    }
  };
  const unread = d.notes.filter((n) => !n.read_at).length;
  return (
    <div className="grid" style={{ gap: 12 }}>
      <form
        className="steer span-6"
        onSubmit={(e) => {
          e.preventDefault();
          if (!note.trim()) return;
          act(() => post(`/api/tickets/${d.key}/steer`, { note }), `Note queued for ${d.key}'s next agent turn`).then(() => setNote(""));
        }}
      >
        <label htmlFor="steer-note" className="muted" style={{ fontSize: 13 }}>
          Steer: a note the next agent reads{unread ? ` (${unread} waiting)` : ""}. It never reaches the ticket thread.
        </label>
        <textarea id="steer-note" rows={2} value={note} onChange={(e) => setNote(e.target.value)} placeholder="Reuse the existing CSV helper in app/utils." />
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button className="btn small primary" disabled={busy || !note.trim()}>Send note</button>
          <button type="button" className="btn small" disabled={busy}
            onClick={() => act(() => post(`/api/tickets/${d.key}/${d.paused ? "resume" : "pause"}`), d.paused ? `${d.key} resumed` : `${d.key} paused`)}>
            {d.paused ? "Resume ticket" : "Pause ticket"}
          </button>
        </div>
      </form>
      <form
        className="steer span-6"
        onSubmit={(e) => {
          e.preventDefault();
          if (!answer.trim()) return;
          act(() => post(`/api/tickets/${d.key}/answer`, { text: answer }), `Replied on ${d.key} as ${d.creator}`).then(() => setAnswer(""));
        }}
      >
        <label htmlFor="answer" className="muted" style={{ fontSize: 13 }}>Reply as {d.creator} (local tracker): answers, /approve or /approve-plan.</label>
        <textarea id="answer" rows={2} value={answer} onChange={(e) => setAnswer(e.target.value)} placeholder={"1. members of the project"} />
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <button className="btn small" disabled={busy || !answer.trim()}>Post reply</button>
          {d.state === "awaiting-approval" && <button type="button" className="btn small" disabled={busy} onClick={() => act(() => post(`/api/tickets/${d.key}/answer`, { text: "/approve" }), "Spec approved")}>/approve</button>}
          {d.state === "awaiting-plan-approval" && <button type="button" className="btn small" disabled={busy} onClick={() => act(() => post(`/api/tickets/${d.key}/answer`, { text: "/approve-plan" }), "Plan approved")}>/approve-plan</button>}
        </div>
      </form>
    </div>
  );
}

function Timeline({ d, now }: { d: Detail; now?: number }) {
  // Moves and steering notes in one stream, newest first, so the order always matches the clock.
  const items = [
    ...d.transitions.map((t, i) => ({ at: t.at, k: `t${i}`, body: (
      <span>
        {t.from_state ? `${label(t.from_state)} → ` : "entered at "}<b style={{ fontWeight: 500 }}>{label(t.to_state)}</b>
        <span className="why">{tidy(t.why)} · {ago(t.at, now)}</span>
      </span>) })),
    ...d.notes.map((n) => ({ at: n.at, k: `n${n.id}`, body: (
      <span>Note from {n.by}{n.read_at ? `, read by ${n.read_by}` : ", waiting for the next agent turn"}<span className="why">{n.note}</span></span>) })),
  ].sort((a, b) => b.at - a.at);
  return (
    <ol className="feed">
      {items.map((x) => <li key={x.k}><span className="t">{clock(x.at)}</span>{x.body}</li>)}
    </ol>
  );
}

function Thread({ d }: { d: Detail }) {
  if (!d.comments.length) return <p className="muted">No comments in the tracker yet.</p>;
  return (
    <div>
      {d.comments.map((c) => (
        <div key={c.id} className={`comment${c.bot ? " bot" : ""}`}>
          <div className="who">{c.bot ? "Factory Bot" : c.author} · {clock(c.at)}</div>
          <p>{c.body}</p>
        </div>
      ))}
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
  return (
    <>
      <div className="table-wrap">
        <table>
          <thead><tr><th>Agent</th><th>Stage</th><th>Model</th><th className="num">In</th><th className="num">Out</th><th className="num">Cost</th><th>Result</th></tr></thead>
          <tbody>
            {d.runs.map((r) => (
              <tr key={r.id} className={`click${open?.agent === r.agent && open.attempt === r.attempt ? " sel" : ""}`} tabIndex={0}
                onClick={() => setOpen({ agent: r.agent, attempt: r.attempt })}
                onKeyDown={(e) => e.key === "Enter" && setOpen({ agent: r.agent, attempt: r.attempt })}>
                <td>{r.agent} <span className="faint">#{r.attempt}</span></td>
                <td>{r.stage}</td>
                <td className="mono faint">{r.model.replace("claude-", "")}</td>
                <td className="num">{r.tokens_in.toLocaleString()}</td>
                <td className="num">{r.tokens_out.toLocaleString()}</td>
                <td className="num">{usd(r.cost_usd)}</td>
                <td>{r.status === "ok" ? <span className="chip pass">✓ ok</span> : <span className="chip fail">✕ {r.status}</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {open && (
        <div style={{ marginTop: 16, display: "grid", gap: 12 }}>
          <h3 style={{ margin: 0, fontSize: 14 }}>{open.agent} #{open.attempt}: the record</h3>
          {!rec ? <p className="muted">Loading…</p> : rec.error ? <p className="error">{rec.error}</p> : (
            <>
              <Block title="Input (typed handoff)" text={rec["input.json"]} />
              <Block title="Output" text={rec["output.json"] ?? rec["output.invalid.json"]} />
              {rec["error.txt"] && <Block title="Schema error" text={rec["error.txt"]} />}
              <details><summary className="muted">System prompt ({(rec.system_prompt as string).length.toLocaleString()} characters)</summary><Block text={rec.system_prompt} /></details>
              <details><summary className="muted">Transcript ({(rec.transcript as unknown[]).length} messages)</summary><Block text={JSON.stringify(rec.transcript, null, 2)} /></details>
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
      <pre className="block" tabIndex={0}>{shown}</pre>
    </div>
  );
}

type Version = { kind: string; version: number; owner: string; body: string; created_at: number;
  comments: { id: number; line: number | null; type: string; body: string; by: string; read_at: number | null; read_by: string | null }[] };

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
    <div className="card" aria-label="Versioned artifacts">
      <div className="muted" style={{ fontSize: 13, marginBottom: 6 }}>Versioned artifacts. Pick a line to comment; the owning agent ({cur.owner}) reads it at its next turn, and a change or blocker on a waiting spec or plan revises it.</div>
      <div className="tabs" role="tablist">
        {vs.map((v) => { const id = `${v.kind} v${v.version}`; return <button key={id} role="tab" aria-selected={v === cur} onClick={() => { setSel(id); setLine(null); }}>{id}{v.comments.length ? ` · ${v.comments.length}` : ""}</button>; })}
      </div>
      <ol className="mono" style={{ fontSize: 12.5, paddingLeft: 36, margin: "8px 0" }}>
        {cur.body.split("\n").map((ln, i) => (
          <li key={i} onClick={() => setLine(i + 1)} style={{ cursor: "pointer", background: line === i + 1 ? "var(--line-soft, rgba(127,127,127,.15))" : undefined, whiteSpace: "pre-wrap" }}>
            {ln || " "}
            {cur.comments.filter((c) => c.line === i + 1).map((c) => <div key={c.id} className="muted" style={{ fontFamily: "inherit" }}>↳ {c.type} by {c.by}: {c.body}{c.read_by ? ` (read by ${c.read_by})` : ""}</div>)}
          </li>
        ))}
      </ol>
      <form style={{ display: "flex", gap: 8, flexWrap: "wrap" }} onSubmit={async (e) => {
        e.preventDefault();
        try {
          await post(`/api/tickets/${d.key}/artifacts/${cur.kind}/${cur.version}/comments`, { line, type, body: text });
          setText(""); setMsg("Comment sent"); load();
        } catch (err) { setMsg(String(err).replace(/^Error: /, "")); }
      }}>
        <select aria-label="Comment type" value={type} onChange={(e) => setType(e.target.value)}>
          <option value="change">change</option><option value="question">question</option><option value="blocker">blocker</option>
        </select>
        <input type="text" aria-label="Comment" value={text} onChange={(e) => setText(e.target.value)} style={{ flex: "1 1 280px" }}
          placeholder={line ? `On line ${line}` : "On the whole artifact (or click a line)"} />
        <button className="btn small" disabled={!text.trim()}>Comment</button>
        {msg && <span className="muted" role="status">{msg}</span>}
      </form>
    </div>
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
    <div style={{ display: "grid", gap: 12 }}>
      <Versioned d={d} />
      {d.spec && (
        <div>
          <div className="muted" style={{ fontSize: 13, marginBottom: 6 }}>Spec</div>
          <p style={{ margin: "0 0 6px" }}>{d.spec.summary}</p>
          <ol style={{ margin: 0, paddingLeft: 20 }}>
            {d.spec.criteria.map((c, i) => <li key={i}>Given {c.given}, when {c.when}, then {c.then}.</li>)}
          </ol>
          {d.spec.assumptions.length > 0 && <p className="muted" style={{ margin: "6px 0 0" }}>Assumptions: {d.spec.assumptions.join("; ")}</p>}
        </div>
      )}
      {d.plan && (
        <div>
          <div className="muted" style={{ fontSize: 13, marginBottom: 6 }}>Plan ({d.plan.size})</div>
          <ol style={{ margin: 0, paddingLeft: 20 }}>{d.plan.subtasks.map((s) => <li key={s.id}>[{s.owner}] {s.title} <span className="faint mono">{s.files.join(", ")}</span></li>)}</ol>
        </div>
      )}
      {d.artifacts.length > 0 && (
        <>
          <div className="tabs" role="tablist">
            {d.artifacts.map((a) => <button key={a} role="tab" aria-selected={a === path} onClick={() => setPath(a)}>{a}</button>)}
          </div>
          {text === null ? <p className="muted">Loading…</p> : <pre className="block" tabIndex={0}>{text}</pre>}
        </>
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
              <td>{label(s.scorer.replace(/_/g, "-"))}</td>
              <td className="num">{s.score.toFixed(2)} <span className="faint">/ {s.threshold.toFixed(2)}</span></td>
              <td>{s.passed ? <span className="chip pass">✓ pass</span> : <span className="chip fail">✕ fail</span>}</td>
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
          <thead><tr><th>#</th><th>Question</th><th>Predicted</th><th>Creator said</th><th>Match</th></tr></thead>
          <tbody>
            {d.predictions.map((p) => (
              <tr key={`${p.round}.${p.qno}`}>
                <td className="mono faint">{p.round}.{p.qno}</td>
                <td>{p.question}{p.leading && <div><span className="chip fail">✕ leading wording</span></div>}</td>
                <td className="muted">{p.predicted ?? <span className="faint">sealed ({p.sealed_hash}…)</span>}</td>
                <td>{p.actual ?? <span className="faint">no reply yet</span>}</td>
                <td>{p.matched === null ? "–" : p.matched ? <span className="chip pass">✓ match</span> : <span className="chip quiet">miss</span>}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </>
  );
}
