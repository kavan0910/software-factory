import { useEffect, useMemo, useState } from "react";
import { motion } from "motion/react";
import { ago, clock, get, label, post, tidy, useLive, usd, type LineState, type TicketRow } from "../api";
import type { Go, Toast } from "../App";
import { useAuth } from "../auth";
import { Auto, Decide, Problem, Steer, acts, moveTitle, say, waitsOn } from "../decide";
import { isOver, station } from "../stations";
import { stepError, type Detail, type Mission } from "../ticket";
import { EASE, Empty, Failed, Icon, Markdown, MiniLine, More, PageHead, Plate, Result, Seg, Skeleton, StateChip, TabPanel, Tabs, type LineShape } from "../ui";
import { Halt, since, type Table } from "./Blueprint";
import { Changes } from "./Changes";

type Filter = "all" | "waiting" | "moving" | "finished";
type HookBlock = { from: string; to: string; hooks: string[]; reason: string; at: number };
const cap = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const PAGE = 40;

const source = (s: string) => (s.startsWith("charter:") ? `Charter ${s.slice(8)}` : s.startsWith("recipe:") ? `Recipe ${s.slice(7)}` : cap(s));

type Props = { version?: string; go: Go; selected?: string; table: Table; state: LineState | null; toast: Toast; now?: number; start?: () => void };

export function Runs(p: Props) {
  // kept here, not in the list, so coming back from a ticket finds the list as it was
  const [filter, setFilter] = useState<Filter>("all");
  const [q, setQ] = useState("");
  const { data: shape } = useLive<LineShape>(p.state ? "/api/blueprint" : null, "static");
  const list = useMemo(() => ordered(p.table.rows ?? [], filter, q), [p.table.rows, filter, q]);
  if (p.selected) return <Ticket key={p.selected} {...p} ticketKey={p.selected} list={list} shape={shape} />;
  return <List {...p} shape={shape} filter={filter} setFilter={setFilter} q={q} setQ={setQ} list={list} />;
}

const waits = (r: TicketRow) => r.human && !r.terminal;
const kind = (r: TicketRow): Exclude<Filter, "all"> => (r.terminal ? "finished" : waits(r) ? "waiting" : "moving");
const GROUPS: [Exclude<Filter, "all">, string][] = [["waiting", "Needs a person"], ["moving", "With the factory"], ["finished", "Finished"]];

/** The list as it is read: what waits first, then what moves, then what is over. */
function ordered(rows: TicketRow[], filter: Filter, q: string) {
  const words = q.trim().toLowerCase().split(/\s+/).filter(Boolean);
  const rank = { waiting: 0, moving: 1, finished: 2 };
  return rows
    .filter((r) => (filter === "all" || kind(r) === filter) && words.every((w) => `${r.key} ${r.title} ${r.project_name ?? ""} ${station(r.state)}`.toLowerCase().includes(w)))
    .sort((a, b) => rank[kind(a)] - rank[kind(b)] || b.updated_at - a.updated_at);
}

function List({ table, now, start, shape, filter, setFilter, q, setQ, list }: Props & { shape: LineShape | null; filter: Filter; setFilter: (f: Filter) => void; q: string; setQ: (q: string) => void; list: TicketRow[] }) {
  const { rows, error, retry } = table;
  const several = useAuth().projects.length > 1;
  const [limit, setLimit] = useState(PAGE);
  const n = (k: Filter) => rows?.filter((r) => k === "all" || kind(r) === k).length ?? 0;
  if (error && !rows) return <><PageHead title="Runs" /><Failed what="the tickets" error={error} retry={retry} /></>;
  if (!rows) return <div aria-busy="true"><PageHead title="Runs" /><div className="card"><Skeleton lines={6} /></div></div>;
  if (!rows.length) return (
    <><PageHead title="Runs" />
      <Empty title="No ticket has reached the factory yet" action={start && <button className="btn primary lead" onClick={start}><Icon name="plus" size={17} />Start a ticket</button>}>
        <p>Start one here, or assign a ticket to the Factory Bot in the tracker. It shows up at Intake within seconds.</p>
      </Empty></>
  );
  const shown = list.slice(0, limit);
  return (
    <>
      <PageHead title="Runs" />
      <div className="runs-tools">
        <Seg label="Show" value={filter} onChange={(f) => { setFilter(f); setLimit(PAGE); }} options={[
          { id: "all", label: "All", count: n("all") }, { id: "waiting", label: "Needs a person", count: n("waiting") },
          { id: "moving", label: "Moving", count: n("moving") }, { id: "finished", label: "Finished", count: n("finished") }]} />
        <label className="find"><Icon name="search" size={17} /><input type="search" aria-label="Find a ticket" placeholder="Find a ticket" value={q} onChange={(e) => setQ(e.target.value)} /></label>
      </div>
      <div className="card runs">
        {shown.length === 0 && (
          <Empty title={q ? `No ticket matches “${q}”` : "No ticket here right now"} action={<button className="btn small" onClick={() => { setQ(""); setFilter("all"); }}>Show every ticket</button>} />
        )}
        {GROUPS.map(([k, name]) => {
          const group = shown.filter((r) => kind(r) === k);
          return group.length > 0 && (
            <section key={k} aria-label={name}>
              {filter === "all" && <h2>{name}</h2>}
              <ul className="rows">
                {group.map((r) => (
                  <motion.li key={r.key} layout="position" transition={{ duration: 0.24, ease: EASE }}>
                    <a className="rowline" href={`#/runs/${encodeURIComponent(r.key)}`}>
                      <Plate k={r.key} />
                      <span className="tt"><span title={r.title}>{r.title}</span>{(several && r.project_name) || r.pr ? <small>{[several && r.project_name, r.pr && `${r.draft ? "draft PR" : "PR"} #${r.pr.number}`].filter(Boolean).join(", ")}</small> : null}</span>
                      <span className="st"><StateChip state={r.state} human={r.human} terminal={r.terminal} paused={r.paused} held={r.held} />{!r.terminal && <MiniLine bp={shape} state={r.state} />}</span>
                      <span className="cost" title="Spent so far">{usd(r.cost_usd, 2)}</span>
                      <time className="faint" title={new Date(r.updated_at * 1000).toLocaleString()}>{since(r.updated_at, now)}</time>
                    </a>
                  </motion.li>
                ))}
              </ul>
            </section>
          );
        })}
        {list.length > limit && <button type="button" className="btn ghost" onClick={() => setLimit(limit + PAGE)}>Show {Math.min(PAGE, list.length - limit)} more of {list.length}</button>}
      </div>
    </>
  );
}

// ---------------------------------------------------------------------------------------------------- one ticket

const TABS = ["Timeline", "Changes", "Thread", "Artifacts", "Agents", "Checks"] as const;
type Tab = (typeof TABS)[number];

function Ticket({ ticketKey, version, toast, now, go, state, list, shape }: Props & { ticketKey: string; list: TicketRow[]; shape: LineShape | null }) {
  const { data: d, error, reload } = useLive<Detail>(`/api/tickets/${encodeURIComponent(ticketKey)}`, version);
  const [picked, setTab] = useState<Tab | null>(() => {
    const t = sessionStorage.getItem("ticket-tab") as Tab | null;
    return t && TABS.includes(t) ? t : null;
  });
  const [steering, setSteering] = useState(() => !!sessionStorage.getItem("ticket-steer"));
  useEffect(() => { sessionStorage.removeItem("ticket-tab"); sessionStorage.removeItem("ticket-steer"); }, []); // asked for once, by the link that led here
  const { busy, act } = useAct(toast, reload);
  const i = list.findIndex((r) => r.key === ticketKey);
  const beside = (n: number) => list[i + n];
  const nav = (
    <nav className="crumb" aria-label="Runs">
      <a href="#/runs"><Icon name="back" size={17} />Runs</a>
      {i >= 0 && list.length > 1 && (
        <span className="row">
          {([[-1, "Previous ticket", "back"], [1, "Next ticket", "next"]] as const).map(([n, name, icon]) => {
            const to = beside(n);
            return <button key={n} type="button" className="iconbtn" aria-label={name} title={to ? `${name}: ${to.key}` : name} disabled={!to} onClick={() => to && go("runs", to.key)}><Icon name={icon} size={18} /></button>;
          })}
        </span>
      )}
    </nav>
  );
  if (error && !d) return <>{nav}<Empty alert page title={`No ticket called ${ticketKey}`} action={<a className="btn" href="#/runs">Back to all runs</a>}><p>It may have been typed wrong, or it hasn't reached the factory yet. Ticket ids look like FACT-7.</p><p className="faint">{error}</p></Empty></>;
  if (!d) return <div aria-busy="true">{nav}<Skeleton lines={2} /><div className="card" style={{ marginTop: 24 }}><Skeleton lines={6} /></div></div>;

  const over = isOver(d.state);
  const tab = picked ?? (d.state === "awaiting-review" ? "Changes" : "Timeline"); // a reviewer came to read the code
  const files: number = d.flags.changed?.length ? d.flags.verify?.changed_files?.length || d.flags.changed.length : 0;
  const failed = stepError(d);
  const waiting = waitsOn(d);
  const mission = d.mission ?? (d.flags.mission_plan?.milestones ? planned(d.flags.mission_plan) : null);
  const checks = d.scores.length + d.predictions.length + d.hook_runs.length;
  const passed = d.scores.filter((s) => s.passed).length;
  return (
    <>
      {nav}
      <header className="thead">
        <div className="desk-meta"><Plate k={d.key} /><StateChip state={d.state} human={d.human} terminal={over} paused={d.paused} held={failed?.held} /></div>
        <h1>{d.title}</h1>
        {acts(d) && !over && (
          <div className="phead-acts">
            <button type="button" className="btn small" aria-expanded={steering} onClick={() => setSteering(!steering)}><Icon name="steer" size={15} />Steer</button>
            <button type="button" className={`btn small${d.paused ? " primary" : ""}`} disabled={busy}
              onClick={() => act(() => post(`/api/tickets/${encodeURIComponent(d.key)}/${d.paused ? "resume" : "pause"}`), d.paused ? `${d.key} resumed` : `${d.key} paused`)}>
              <Icon name={d.paused ? "play" : "pause"} size={15} />{d.paused ? "Resume" : "Pause"}
            </button>
          </div>
        )}
      </header>
      {!over && shape && <MiniLine bp={shape} state={d.state} />}
      <Halt state={state} toast={toast} />
      <Steer d={d} open={steering} onClose={() => setSteering(false)} toast={toast} reload={reload} />
      {acts(d) && d.flags.hook_block && d.flags.hook_block.from === d.state && <HookHold d={d} block={d.flags.hook_block} toast={toast} reload={reload} />}

      <div className="tgrid">
        <div className="stack">
          {failed && !failed.held && (
            <section className="card quiet" aria-label="Having trouble">
              <h2>Having trouble at {station(failed.state)}</h2>
              <Problem d={d} error={failed} toast={toast} reload={reload} now={now} />
            </section>
          )}
          {waiting && (
            <section className="card desk-card" aria-label="Your move">
              <h2>{moveTitle(d)}</h2>
              <Decide d={d} state={state} toast={toast} reload={reload} go={go} onSteer={() => { setSteering(true); window.scrollTo({ top: 0, behavior: "smooth" }); }} />
            </section>
          )}
          {mission && <MissionPanel m={mission} />}
          <section className="card" aria-labelledby="rec-h">
            <h2 className="sr" id="rec-h">Records</h2>
            <Tabs id="tk" label={`${d.key} records`} value={tab} onChange={setTab} options={TABS.map((t) => ({ id: t, label: t,
              count: t === "Changes" ? files || undefined : t === "Thread" ? d.comments.length || undefined : t === "Agents" ? d.runs.length || undefined
                : t === "Checks" && checks ? (d.scores.length ? `${passed}/${d.scores.length}` : checks) : undefined }))} />
            <TabPanel id="tk" tab={tab}>
              {tab === "Timeline" && <Timeline d={d} now={now} />}
              {tab === "Changes" && <Changes ticketKey={d.key} version={version} prUrl={/^https?:/.test(d.flags.pr?.url ?? "") ? d.flags.pr.url : undefined} checked={{ spec: d.spec, verify: d.flags.verify }} />}
              {tab === "Thread" && <Thread d={d} toast={toast} reload={reload} />}
              {tab === "Agents" && <Agents d={d} />}
              {tab === "Artifacts" && <Artifacts d={d} />}
              {tab === "Checks" && <Checks d={d} />}
            </TabPanel>
          </section>
        </div>
        <Facts d={d} />
      </div>
    </>
  );
}

/** Four facts people look up; the rest is one click away. */
function Facts({ d }: { d: Detail }) {
  const pr = d.flags.pr as { number: number; url: string } | undefined;
  const ok = d.hook_runs.filter((r) => r.ok).length;
  return (
    <aside className="facts" aria-label="Facts">
      <dl>
        {pr && <div><dt>Pull request</dt><dd><a href={pr.url} target="_blank" rel="noreferrer">#{pr.number}{d.flags.draft ? ", draft" : ""}</a></dd></div>}
        <div><dt>Spent</dt><dd>{usd(d.cost_usd, 3)}</dd></div>
        <div><dt>Creator</dt><dd>{d.creator}</dd></div>
        {d.repos.length > 0 && <div><dt>{d.repos.length > 1 ? "Repos" : "Repo"}</dt><dd>{d.repos.join(", ")}</dd></div>}
      </dl>
      <More label="More about it">
        <dl>
          {d.project_name && <div><dt>Project</dt><dd>{d.project_name}</dd></div>}
          <div><dt>Type</dt><dd>{[d.type, d.work_type].filter(Boolean).join(", ")}</dd></div>
          {d.size && <div><dt>Size</dt><dd>{d.size}</dd></div>}
          {d.flags.source && <div><dt>Filed by</dt><dd>{source(d.flags.source)}</dd></div>}
          {d.flags.clarify_level && <div><dt>Clarification, level {d.flags.clarify_level}</dt><dd>{cap(tidy(d.flags.clarify_reason ?? ""))}</dd></div>}
          {d.flags.sealed && <div><dt>Sealed scenarios</dt><dd>{sealedLine(d.flags.sealed, d.flags.verify?.sealed)}</dd></div>}
          {d.hook_runs.length > 0 && <div><dt>Hooks</dt><dd>{ok} passed, {d.hook_runs.length - ok} failed</dd></div>}
        </dl>
      </More>
    </aside>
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
    <section className="card mission" aria-label="Mission">
      <h2>Mission</h2>
      <p className="faint">
        {m.milestones.some((x) => x.sealed.status === "sealed")
          ? "Milestones close in order, each only when its sealed checks pass on main."
          : "Milestones close in order, each once its tickets have landed."}
      </p>
      <ol>
        {m.milestones.map((ms) => (
          <li key={ms.id} className="ms">
            <div className="row spread"><h3 title={ms.id}>{cap(ms.title)}</h3><span className="faint">{cap(ms.status)}{ms.sealed.status === "sealed" ? `, ${ms.sealed.count} sealed` : ""}</span></div>
            <p className="muted">{cap(ms.goal)}</p>
            <ul>
              {m.children.filter((c) => c.milestone === ms.id).map((c) => (
                <li key={c.id}>
                  <span title={c.id}>{c.ticket ? <a href={`#/runs/${c.ticket}`}><Plate k={c.ticket} /></a> : null} {cap(c.title)}</span>
                  <span className="faint">
                    {c.state ? station(c.state) : cap(c.status)}{c.ticket ? "" : ", not filed yet"}
                    {c.depends_on.length ? `, after ${c.depends_on.map((id) => m.children.find((x) => x.id === id)?.title ?? id).join(", ")}` : ""}
                    {c.repo ? `, in ${c.repo}` : ""}
                  </span>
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

function useAct(toast: Toast, reload: () => void) {
  const [busy, setBusy] = useState(false);
  const act = async (fn: () => Promise<unknown>, msg: string) => {
    setBusy(true);
    try {
      await fn();
      toast(msg);
      reload();
      return true;
    } catch (e) {
      toast(say(e), true);
      return false;
    } finally {
      setBusy(false);
    }
  };
  return { busy, act };
}

function HookHold({ d, block, toast, reload }: { d: Detail; block: HookBlock; toast: Toast; reload: () => void }) {
  const [note, setNote] = useState("");
  const { busy, act } = useAct(toast, reload);
  const tpm = block.hooks.some((h) => h.includes("tpm-note"));
  return (
    <div className="notice hold" role="status">
      <Icon name="hold" size={17} />
      <p><b>Held at {station(block.from)} by {block.hooks.join(", ")}.</b> The move to {station(block.to)} waits for a person. {block.reason}</p>
      <div className="row">
        {tpm && (
          <input type="text" aria-label="TPM note" value={note} onChange={(e) => setNote(e.target.value)} style={{ flex: "1 1 320px" }}
            placeholder="Rollout order, backfill, and how to roll the migration back" />
        )}
        {tpm && (
          <button className="btn small go" disabled={busy || note.trim().length < 20}
            title={note.trim().length < 20 ? "At least 20 characters" : undefined}
            onClick={() => act(() => post(`/api/tickets/${d.key}/tpm-note`, { note }), `TPM note added; ${d.key} retries the move`)}>Add TPM note and retry</button>
        )}
        <button className="btn small" disabled={busy}
          onClick={() => act(() => post(`/api/tickets/${d.key}/hooks/retry`, {}), `${d.key} retries the move on the next tick`)}>Retry the move</button>
      </div>
    </div>
  );
}

function Timeline({ d, now }: { d: Detail; now?: number }) {
  // Moves and steering notes in one stream, newest first, so the order always matches the clock.
  const items = [
    ...d.transitions.map((t, i) => ({ at: t.at, i, k: `t${i}`, body: (
      <span>
        <b className={i === d.transitions.length - 1 && waitsOn(d) ? "person-word" : undefined}>{t.from_state ? station(t.to_state) : `Entered at ${station(t.to_state)}`}</b>
        <small>{cap(tidy(t.why))}</small>
      </span>) })),
    ...d.notes.map((n) => ({ at: n.at, i: n.id, k: `n${n.id}`, body: (
      <span><b>Note from {n.by}</b><small>{n.note}</small><small>{n.read_at ? `Read by ${n.read_by}` : "Waiting for the next agent turn"}</small></span>) })),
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
    <ol className="feed moves">
      {shown.map((x, j) => {
        const dayOf = (t: number) => new Date(t * 1000).toLocaleDateString([], { month: "short", day: "numeric" });
        const newDay = j === 0 || dayOf(shown[j - 1].at) !== dayOf(x.at);
        return (
          <li key={x.k}>
            <time title={`${new Date(x.at * 1000).toLocaleString()}, ${ago(x.at, now)}`}>{newDay && <b>{dayOf(x.at)}</b>}{clock(x.at).slice(0, 5)}</time>
            <span>{x.body}{x.times > 1 && <span className="tag">Sent {x.times} times</span>}</span>
          </li>
        );
      })}
    </ol>
  );
}

/** The ticket's conversation, with the reply where people look for it: under the last message. */
function Thread({ d, toast, reload }: { d: Detail; toast: Toast; reload: () => void }) {
  const [text, setText] = useState("");
  const { busy, act } = useAct(toast, reload);
  return (
    <div className="thread">
      {!d.comments.length && <p className="muted">No comments in the tracker yet. The factory's questions and summaries appear here.</p>}
      {d.comments.map((c) => (
        <article key={c.id} className={c.bot ? "bot" : undefined}>
          <h3>{c.bot ? "Factory Bot" : c.author}<time className="faint" title={new Date(c.at * 1000).toLocaleString()}>{clock(c.at).slice(0, 5)}</time></h3>
          <p>{c.body}</p>
        </article>
      ))}
      {acts(d) && (
        <form onSubmit={(e) => {
          e.preventDefault();
          if (text.trim()) act(() => post(`/api/tickets/${encodeURIComponent(d.key)}/answer`, { text }), `Replied on ${d.key} as ${d.creator}`).then((ok) => ok && setText(""));
        }}>
          <label className="field"><span className="sr">Reply as {d.creator}</span><Auto value={text} onChange={setText} rows={1} placeholder={`Reply as ${d.creator}`} /></label>
          <button className="btn" disabled={busy || !text.trim()}><Icon name="send" size={15} />Post</button>
        </form>
      )}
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
    <ul className="rows agents">
      {d.runs.map((r) => {
        const on = open?.agent === r.agent && open.attempt === r.attempt;
        return (
          <li key={r.id}>
            <button type="button" className="rowline" aria-expanded={on} onClick={() => setOpen(on ? null : { agent: r.agent, attempt: r.attempt })}>
              <span className="main"><b>{TITLES[r.agent] ?? cap(r.agent)}{r.attempt > 1 ? `, attempt ${r.attempt}` : ""}</b><span>{cap(r.stage)} on {r.model.replace("claude-", "")}</span></span>
              <Result ok={r.status === "ok"}>{r.status === "ok" ? "OK" : r.status}</Result>
              <span className="cost" title={`${r.tokens_in.toLocaleString()} tokens in, ${r.tokens_out.toLocaleString()} out`}>{usd(r.cost_usd)}</span>
              <Icon name="chevron" size={16} />
            </button>
            {on && (
              <div className="record">
                <p className="faint">{r.tokens_in.toLocaleString()} tokens in, {r.tokens_out.toLocaleString()} out, {r.seconds.toFixed(1)} s</p>
                {!rec ? <Skeleton lines={4} /> : rec.error ? <p className="error">{rec.error}</p> : (
                  <>
                    {rec["error.txt"] && <Block title="Schema error" text={rec["error.txt"]} />}
                    <Block title="Output" text={rec["output.json"] ?? rec["output.invalid.json"]} />
                    <More label="Input, the typed handoff"><Block text={rec["input.json"]} /></More>
                    {typeof rec.system_prompt === "string" && <More label={`System prompt, ${rec.system_prompt.length.toLocaleString()} characters`}><Block text={rec.system_prompt} /></More>}
                    {Array.isArray(rec.transcript) && <More label={`Transcript, ${rec.transcript.length} messages`}><Block text={JSON.stringify(rec.transcript, null, 2)} /></More>}
                  </>
                )}
              </div>
            )}
          </li>
        );
      })}
    </ul>
  );
}
const TITLES: Record<string, string> = { pm: "PM", tpm: "TPM", qa: "QA", e2e: "E2E" };

function Block({ title, text }: { title?: string; text?: string }) {
  if (!text) return null;
  let shown = text;
  try { shown = JSON.stringify(JSON.parse(text), null, 2); } catch { /* not JSON */ }
  return (
    <div>
      {title && <h3>{title}</h3>}
      <pre className="block" tabIndex={0} aria-label={title ?? "Record"}>{shown}</pre>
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
    <section aria-label="Versions" className="versions">
      <div className="row spread">
        <Seg label="Version" value={`${cur.kind} v${cur.version}`} onChange={(id) => { setSel(id); setLine(null); }}
          options={vs.map((v) => ({ id: `${v.kind} v${v.version}`, label: cap(`${v.kind} v${v.version}`), count: v.comments.length || undefined }))} />
        {acts(d) && <span className="faint">Pick a line to comment on it</span>}
      </div>
      <ol className="lines">
        {cur.body.replace(/\n+$/, "").split("\n").map((ln, i) => (
          <li key={i} className={line === i + 1 ? "sel" : undefined}>
            <button type="button" onClick={() => setLine(line === i + 1 ? null : i + 1)} aria-pressed={line === i + 1}><span className="sr">Line {i + 1}: </span>{ln || " "}</button>
            {dedupe(cur.comments.filter((c) => c.line === i + 1)).map(([c, n]) => <Note key={c.id} c={c} n={n} />)}
          </li>
        ))}
      </ol>
      {dedupe(cur.comments.filter((c) => c.line === null)).map(([c, n]) => <Note key={c.id} c={c} n={n} />)}
      {acts(d) && (
        <form className="comment" onSubmit={async (e) => {
          e.preventDefault();
          try {
            await post(`/api/tickets/${encodeURIComponent(d.key)}/artifacts/${cur.kind}/${cur.version}/comments`, { line, type, body: text });
            setText(""); setLine(null); setMsg(`Sent. The ${cur.owner} reads it at its next turn.`); load();
          } catch (err) { setMsg(say(err)); }
        }}>
          <select aria-label="Comment type" value={type} onChange={(e) => setType(e.target.value)} title="A change or a blocker on a waiting spec or plan revises it">
            <option value="change">Change</option><option value="question">Question</option><option value="blocker">Blocker</option>
          </select>
          <input type="text" aria-label="Comment" value={text} onChange={(e) => setText(e.target.value)} placeholder={line ? `On line ${line}` : `On the whole ${cur.kind}`} />
          <button className="btn" disabled={!text.trim()}>Comment</button>
          {msg && <span className="muted" role="status">{msg}</span>}
        </form>
      )}
    </section>
  );
}

function Note({ c, n }: { c: Version["comments"][number]; n: number }) {
  return <div className="cm"><b>{cap(c.type)}</b> {c.by}: {c.body}{c.read_by ? ` (read by ${c.read_by})` : ""}{n > 1 ? `, ${n} times` : ""}</div>;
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
    <div className="arts">
      <Versioned d={d} />
      {d.spec && (
        <More label={`Spec, ${d.spec.criteria.length} ${d.spec.criteria.length === 1 ? "criterion" : "criteria"}`}>
          <div className="md">
            <p>{d.spec.summary}</p>
            <ol>{d.spec.criteria.map((c, i) => <li key={i}>Given {c.given}, when {c.when}, then {c.then}.</li>)}</ol>
            {d.spec.assumptions.length > 0 && <p className="muted">Assumptions: {d.spec.assumptions.join("; ")}</p>}
          </div>
        </More>
      )}
      {d.plan && (
        <More label={`Plan, size ${d.plan.size}, ${d.plan.subtasks.length} ${d.plan.subtasks.length === 1 ? "step" : "steps"}`}>
          <div className="md"><ol>{d.plan.subtasks.map((s) => <li key={s.id}>{s.title} <span className="faint">({s.owner})</span> {s.files.map((f) => <code key={f}>{f}</code>)}</li>)}</ol></div>
        </More>
      )}
      {d.artifacts.length > 0 && (
        <section>
          {d.artifacts.length === 1 ? <h3><code>{path}</code></h3> : <label className="row pickfile"><span>File</span>
            <select value={path ?? ""} onChange={(e) => setPath(e.target.value)}>{d.artifacts.map((a) => <option key={a} value={a}>{a}</option>)}</select>
          </label>}
          {text === null ? <Skeleton lines={6} /> : path?.endsWith(".md") ? <Markdown text={text} /> : <Block text={text} />}
        </section>
      )}
    </div>
  );
}

/** Everything that judged the work: the scorers, the hooks, and the predictions sealed before the questions went out. */
function Checks({ d }: { d: Detail }) {
  if (!d.scores.length && !d.predictions.length && !d.hook_runs.length) return <p className="muted">Nothing checked yet: the scorers run when the pull request opens and again at merge.</p>;
  return (
    <div className="arts">
      {d.scores.length > 0 && (
        <section>
          <h3>Scores</h3>
          <ul className="rows">
            {[...d.scores].sort((a, b) => a.passed - b.passed).map((s) => (
              <li key={s.scorer} className="rowline">
                <Result ok={!!s.passed}>{s.passed ? "Pass" : "Fail"}</Result>
                <span className="main"><b>{cap(label(s.scorer.replace(/_/g, "-")))}</b><span>{s.reason}</span></span>
                <span title={`Passes at ${s.threshold.toFixed(2)}`}>{s.score.toFixed(2)}</span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {d.predictions.length > 0 && (
        <section>
          <h3 title="Each question was sealed with the PM's predicted answer before it was posted. The prediction shows only after the creator replied, so it can't sway the answer.">Predicted answers</h3>
          <ul className="rows">
            {d.predictions.map((p) => (
              <li key={`${p.round}.${p.qno}`} className="rowline">
                <span className="main">
                  <b>{p.question}</b>
                  <span>{p.actual === null ? <>No reply yet. The prediction is sealed <span title={p.sealed_hash}>until then</span>.</> : <>Predicted “{p.predicted}”. {cap(d.creator)} said “{p.actual}”.</>}</span>
                  {p.leading && <Result ok={false}>Leading wording</Result>}
                </span>
                {p.matched !== null && (p.matched ? <Result ok>Match</Result> : <span className="faint">Miss</span>)}
              </li>
            ))}
          </ul>
        </section>
      )}
      {d.hook_runs.length > 0 && (
        <More label={`Hooks, ${d.hook_runs.filter((h) => h.ok).length} of ${d.hook_runs.length} passed`}>
          <ul className="rows">
            {d.hook_runs.map((h) => <li key={h.id} className="rowline"><Result ok={h.ok}>{h.ok ? "Pass" : "Fail"}</Result><span className="main"><b>{h.hook}</b><span>{h.output || h.event}</span></span></li>)}
          </ul>
        </More>
      )}
    </div>
  );
}
