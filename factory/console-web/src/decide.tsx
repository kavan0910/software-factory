import { useEffect, useRef, useState, type ReactNode } from "react";
import { AnimatePresence, motion } from "motion/react";
import { post, tidy, type LineState } from "./api";
import type { Go, Toast } from "./App";
import { markSent, useSent } from "./sent";
import { REPLY_MOVES, isOver, station } from "./stations";
import { stepError, type Detail, type StepError } from "./ticket";
import { EASE, Icon } from "./ui";

/** What the person does at each gate, in one plain sentence. */
export const MOVE: Record<string, { title: string; how: string; command?: string; done?: string }> = {
  "awaiting-creator": { title: "Answer the questions", how: "The factory writes the spec from your answers." },
  "awaiting-approval": { title: "Approve the spec", how: "Approve it, or say what to change and it revises.", command: "/approve", done: "Spec approved" },
  "awaiting-plan-approval": { title: "Approve the plan", how: "Approve it, or say what to change and the Lead revises it.", command: "/approve-plan", done: "Plan approved" },
  "awaiting-mission-approval": { title: "Approve the mission", how: "Too big for one pull request, so it was split. Approve the split, or say what to change.", command: "/approve-mission", done: "Mission approved" },
  "awaiting-review": { title: "Review the pull request", how: "Review it where it lives. Requested changes come back to the Dev; merging is yours alone." },
  blocked: { title: "Unblock it", how: "Nobody replied in time, so the ticket stopped. Reply and it picks up where it left off." },
  escalated: { title: "Decide what happens next", how: "The factory stopped here, and a reply does not restart it. Read the thread, then run one of these." },
  "over-budget": { title: "Raise the budget or stop", how: "The ticket reached its hard budget. Steer it with a narrower plan, or leave it stopped." },
  "handed-off": { title: "It is in your session", how: "The ticket was handed to a person's own Claude Code session. Hand it back when you're done." },
};
/** What a role in the ticket's project lets a person do. */
export const acts = (d: { your_role: string | null }) => d.your_role === "manager" || d.your_role === "operator";
export const waitsOn = (d: Detail) => (d.human || !!stepError(d)?.held) && !isOver(d.state);
export const moveTitle = (d: Detail) => stepError(d)?.held ? "See what stopped it" : MOVE[d.state]?.title ?? "A person acts here";
export const say = (e: unknown) => String(e).replace(/^Error: /, "");

type Props = { d: Detail; state: LineState | null; toast: Toast; reload: () => void; go: Go; onSent?: () => void; onSteer?: () => void; children?: ReactNode };

/** The person's move at a gate: what is being decided, the one button that decides it, and a way to say no.
 *  The same part leads The line and the ticket's own page. */
export function Decide({ d, state, toast, reload, go, onSent, onSteer, children }: Props) {
  const sent = useSent()[d.key];
  const last = d.transitions[d.transitions.length - 1]?.at ?? 0;
  // the reply may have been written in the tracker, or before this page was opened
  const replied = REPLY_MOVES.includes(d.state) && d.comments.some((c) => !c.bot && c.at > last);
  const known = !!sent;
  useEffect(() => { if (replied && !known) markSent(d.key, last, "Reply sent"); }, [replied, known, d.key, last]); // so the count and the queue agree
  const move = MOVE[d.state];
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [writing, setWriting] = useState(false);
  const [text, setText] = useState("");
  const [answers, setAnswers] = useState<Record<number, string>>({});
  const round = Math.max(0, ...d.predictions.map((p) => p.round));
  const asked = d.state === "awaiting-creator" || d.state === "blocked" ? d.predictions.filter((p) => p.round === round && p.actual === null) : [];
  const box = useRef<HTMLDivElement>(null);

  const send = async (body: string, what: string) => {
    setBusy(true);
    setError(null);
    try {
      await post(`/api/tickets/${encodeURIComponent(d.key)}/answer`, { text: body });
      setText(""); setAnswers({}); setWriting(false);
      if (REPLY_MOVES.includes(d.state)) { markSent(d.key, last, what); onSent?.(); } else toast(`${what} on ${d.key}`);
      reload();
    } catch (e) {
      setError(say(e)); // what was typed stays where it is
    } finally {
      setBusy(false);
    }
  };

  const failed = stepError(d);
  if (failed?.held) return <div className="decide"><Problem d={d} error={failed} toast={toast} reload={reload} /></div>;
  if (!acts(d)) return (
    <div className="decide">
      <p className="muted">{move ? `${move.title}: this waits on ${d.creator} or someone who runs the project. You can look, not decide.` : "This waits on a person. You can look, not decide."}</p>
      {children}
    </div>
  );

  if (sent || replied) return <Sent what={sent?.what ?? "Reply sent"} live={!!state?.runner.alive && state.line === "running"} paused={state?.line === "paused"} />;

  const filled = asked.filter((q) => answers[q.qno]?.trim());
  const pr = d.flags.pr as { number: number; url: string } | undefined;
  const free = writing || (!asked.length && !move?.command && !pr && !["escalated", "over-budget", "handed-off"].includes(d.state));
  const as = <span className="as">Posts as {d.creator}</span>;

  return (
    <div className="decide" ref={box}>
      <p className="how">{move?.how ?? "This station waits for a person before the ticket can move on."}</p>
      {children}
      {d.state === "escalated" && (
        <dl className="cmds">
          <div><dt>Carry on where it stopped</dt><dd><code>factory resume {d.key} --here</code></dd></div>
          <div><dt>Start again from Clarify</dt><dd><code>factory resume {d.key}</code></dd></div>
        </dl>
      )}
      {asked.length > 0 && !writing && (
        <form className="asks" onSubmit={(e) => { e.preventDefault(); if (filled.length) send(filled.map((q) => `${q.qno}. ${answers[q.qno].trim()}`).join("\n"), filled.length === 1 ? "Answer sent" : "Answers sent"); }}>
          {asked.map((q) => (
            <label key={q.qno} className="field">
              <span>{q.question}</span>
              <textarea rows={1} value={answers[q.qno] ?? ""} onChange={(e) => setAnswers({ ...answers, [q.qno]: e.target.value })} />
            </label>
          ))}
          <div className="row acts">
            <button className="btn go" disabled={busy || !filled.length}>{busy ? "Sending…" : asked.length === 1 ? "Send answer" : "Send answers"}</button>
            <button type="button" className="btn ghost" onClick={() => setWriting(true)}>Write a reply instead</button>
            {as}
          </div>
        </form>
      )}
      {free && (
        <form className="asks" onSubmit={(e) => { e.preventDefault(); if (text.trim()) send(text.trim(), "Reply sent"); }}>
          <label className="field">
            <span>{move?.command ? "What should change?" : "Your reply"}</span>
            <Auto focus={writing} rows={2} value={text} onChange={setText} placeholder={d.state === "awaiting-creator" ? "Numbered answers, for example: 1. Members of the project" : ""} />
          </label>
          <div className="row acts">
            <button className="btn go" disabled={busy || !text.trim()}>{busy ? "Sending…" : "Send reply"}</button>
            {writing && <button type="button" className="btn ghost" onClick={() => setWriting(false)}>Back</button>}
            {as}
          </div>
        </form>
      )}
      {!free && !asked.length && (
        <div className="row acts">
          {move?.command && (
            <button type="button" className="btn go" disabled={busy} onClick={() => send(move.command!, move.done!)}>
              <Icon name="check" size={17} />{busy ? "Approving…" : move.title}
            </button>
          )}
          {!move?.command && pr && <a className="btn go" href={pr.url} target="_blank" rel="noreferrer">Open pull request #{pr.number}<Icon name="external" size={15} /></a>}
          {["escalated", "over-budget"].includes(d.state) && <button type="button" className="btn go" onClick={onSteer ?? (() => { sessionStorage.setItem("ticket-steer", "1"); go("runs", d.key); })}>Steer it</button>}
          <button type="button" className={`btn${d.state === "handed-off" ? "" : " ghost"}`} onClick={() => setWriting(true)}>{move?.command ? "Ask for changes" : "Reply in the tracker"}</button>
          {move?.command && as}
        </div>
      )}
      {error && <p className="error" role="alert">{error}</p>}
    </div>
  );
}

/** The last step failed: what went wrong, and whether the factory is still trying or waits for a person. */
export function Problem({ d, error, toast, reload, now }: { d: Detail; error: StepError; toast: Toast; reload: () => void; now?: number }) {
  const [busy, setBusy] = useState(false);
  const mins = error.retry_at ? Math.ceil((error.retry_at - (now ?? Date.now() / 1000)) / 60) : 0;
  const next = error.held
    ? `It failed ${error.count} times in a row, so the factory stopped trying. Fix the cause, then retry.`
    : `Tried ${error.count === 1 ? "once" : `${error.count} times`}. The factory tries again ${mins > 1 ? `in ${mins} minutes` : "in under a minute"}.`;
  const retry = async () => {
    setBusy(true);
    try { await post(`/api/tickets/${encodeURIComponent(d.key)}/resume`, {}); toast(`${d.key} tries again now`); reload(); } catch (e) { toast(say(e), true); } finally { setBusy(false); }
  };
  return (
    <div className="problem-step">
      <p className="how">{next}</p>
      <pre className="block" tabIndex={0} aria-label="What went wrong">{error.message}</pre>
      {acts(d) && <div className="row acts"><button type="button" className={`btn ${error.held ? "go" : "small"}`} disabled={busy} onClick={retry}>{busy ? "Retrying…" : "Retry now"}</button></div>}
    </div>
  );
}

/** The moment after: the check draws, then what happens next in one line. */
function Sent({ what, live, paused }: { what: string; live: boolean; paused: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => { if (document.activeElement === document.body) ref.current?.focus({ preventScroll: true }); }, []); // the button that had focus is gone
  return (
    <motion.div ref={ref} tabIndex={-1} className="sent" role="status" initial={{ opacity: 0, y: 8 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.22, ease: EASE }}>
      <svg width="40" height="40" viewBox="0 0 40 40" aria-hidden="true">
        <motion.circle cx="20" cy="20" r="20" fill="var(--ink)" initial={{ scale: 0.4 }} animate={{ scale: 1 }} transition={{ type: "spring", stiffness: 420, damping: 22 }} />
        <motion.path d="M12.5 20.5l5 5L28 15" fill="none" stroke="var(--on-ink)" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" initial={{ pathLength: 0 }} animate={{ pathLength: 1 }} transition={{ duration: 0.26, delay: 0.12, ease: EASE }} />
      </svg>
      <div>
        <h3>{what}</h3>
        <p className="muted">{live ? "The factory picks it up within seconds." : paused ? "It moves on when the line resumes." : "It moves on when the runner starts."}</p>
      </div>
    </motion.div>
  );
}

export function Auto({ focus, value, onChange, ...rest }: { focus?: boolean; value: string; onChange: (v: string) => void; rows?: number; placeholder?: string; id?: string }) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { if (focus) ref.current?.focus({ preventScroll: true }); }, [focus]);
  return <textarea ref={ref} value={value} onChange={(e) => onChange(e.target.value)} {...rest} />;
}

/** What is being decided, small enough to decide from: the spec's summary, the plan's steps, the mission's tickets. */
export function Matter({ d, go }: { d: Detail; go: Go }) {
  const mission = d.flags.mission_plan as { children: { id: string; title: string }[] } | undefined;
  const open = (what: string) => <button type="button" className="link" onClick={() => { sessionStorage.setItem("ticket-tab", "Artifacts"); go("runs", d.key); }}>{what}</button>;
  if (d.state === "awaiting-approval" && d.spec) return (
    <div className="matter"><p>{d.spec.summary}</p><p>{open(`Read the spec, ${d.spec.criteria.length} ${d.spec.criteria.length === 1 ? "criterion" : "criteria"}`)}</p></div>
  );
  if (d.state === "awaiting-plan-approval" && d.plan) return <Steps items={d.plan.subtasks.map((s) => s.title)} more={open(`Read the plan, size ${d.plan.size}`)} />;
  if (d.state === "awaiting-mission-approval" && mission) return <Steps items={mission.children.map((c) => c.title)} more={open("Read the mission")} />;
  if (["escalated", "over-budget", "handed-off"].includes(d.state)) {
    const why = d.transitions[d.transitions.length - 1];
    return why?.why ? <div className="matter"><p>Stopped at {station(why.from_state ?? d.state)}: {tidy(why.why)}</p></div> : null;
  }
  return null;
}
function Steps({ items, more }: { items: string[]; more: ReactNode }) {
  return (
    <div className="matter">
      <ol>{items.slice(0, 3).map((t, i) => <li key={i}>{t}</li>)}</ol>
      <p>{items.length > 3 && `And ${items.length - 3} more. `}{more}</p>
    </div>
  );
}

/** A note the next agent reads. It never reaches the ticket thread. */
export function Steer({ d, open, onClose, toast, reload }: { d: Detail; open: boolean; onClose: () => void; toast: Toast; reload: () => void }) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const unread = d.notes.filter((n) => !n.read_at).length;
  return (
    <AnimatePresence initial={false}>
      {open && (
        <motion.div initial={{ height: 0, opacity: 0 }} animate={{ height: "auto", opacity: 1 }} exit={{ height: 0, opacity: 0 }} transition={{ duration: 0.22, ease: EASE }} style={{ overflow: "clip", overflowClipMargin: 24 }}>
          <form className="card steer" onSubmit={async (e) => {
            e.preventDefault();
            if (!note.trim()) return;
            setBusy(true); setError(null);
            try { await post(`/api/tickets/${encodeURIComponent(d.key)}/steer`, { note }); setNote(""); onClose(); toast(`Note queued for ${d.key}'s next agent turn`); reload(); }
            catch (err) { setError(say(err)); } finally { setBusy(false); }
          }}>
            <label className="field"><span>Note for the next agent</span>
              <Auto focus value={note} onChange={setNote} rows={2} placeholder="Reuse the existing CSV helper in app/utils." />
              <small>It never reaches the ticket thread.{unread ? ` ${unread} ${unread === 1 ? "note is" : "notes are"} still waiting to be read.` : ""}</small>
            </label>
            {error && <p className="error" role="alert">{error}</p>}
            <div className="row"><button className="btn primary" disabled={busy || !note.trim()}>{busy ? "Sending…" : "Send note"}</button><button type="button" className="btn ghost" onClick={onClose}>Cancel</button></div>
          </form>
        </motion.div>
      )}
    </AnimatePresence>
  );
}
