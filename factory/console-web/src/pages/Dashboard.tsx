import { useState, type ReactNode } from "react";
import { label, useLive, usd } from "../api";
import { AreaChart, Bars, Figure, Icon, MiniLine, Plate, Skeleton, type LineShape } from "../ui";

type Metrics = {
  tickets: number; merged: number; cost_per_merged_pr_usd: number | null; revert_rate: number | null;
  human_touches_per_pr: number | null; cycle_time_h: Record<string, number | null>;
  clarification_rounds_per_ticket: number | null; rework_loops_per_ticket: number | null;
  questions_per_ticket: number | null; time_to_spec_h: number | null; assumption_correction_rate: number | null;
  scorers: Record<string, { runs: number; pass_rate: number; mean_score: number; cost_usd: number }>;
  scorer_cost_usd: number; lessons: Record<string, number>;
  by_agent: { agent: string; model: string; calls: number; tokens_in: number; tokens_out: number; tokens_cached: number; cost_usd: number }[];
  by_day: { day: string; cost_usd: number; calls: number }[];
  by_ticket: { key: string; cost: number; state: string; questions: number; rework: number; merged: boolean }[];
  budget: { soft: number; hard: number; daily?: number };
  outcomes?: Outcome;
};

const TABS = ["Productivity", "Spending", "Scorers", "Outcomes", "Charters"] as const;
type Tab = (typeof TABS)[number];
const n = (x: number | null | undefined, d = 2) => (x === null || x === undefined ? "–" : Number(x).toFixed(d).replace(/\.?0+$/, "") || "0");
const pct = (x: number | null | undefined) => (x === null || x === undefined ? "–" : `${Math.round(x * 100)}%`);
const hours = (x: number | null | undefined) =>
  x === null || x === undefined ? "–" : x < 1 ? `${Math.round(x * 60)} min` : `${x.toFixed(1)} h`;
const day = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString([], { month: "short", day: "numeric" });

function useTab(): [Tab, (t: Tab) => void] {
  const [tab, set] = useState<Tab>(() => {
    try { return (sessionStorage.getItem("dash-tab") as Tab) || "Productivity"; } catch { return "Productivity"; }
  });
  return [tab, (t) => { set(t); try { sessionStorage.setItem("dash-tab", t); } catch { /* private mode */ } }];
}

export function Dashboard({ version }: { version?: string }) {
  const { data: m, error } = useLive<Metrics>("/api/metrics", version);
  const [tab, setTab] = useTab();
  return (
    <>
      <section className="head">
        <div>
          <p className="page">Dashboard</p>
          <h1>{m ? `${m.merged} of ${m.tickets} tickets merged${m.cost_per_merged_pr_usd !== null ? `, at ${usd(m.cost_per_merged_pr_usd, 3)} each` : ""}` : "Reading the run store…"}</h1>
          <p className="lede">Computed from the run store; nothing here is entered by hand.</p>
        </div>
      </section>
      <div className="tabs" role="tablist" aria-label="Dashboard sections">
        {TABS.map((t) => <button key={t} role="tab" id={`dtab-${t}`} aria-selected={tab === t} aria-controls="dpanel" onClick={() => setTab(t)}>{t}</button>)}
      </div>
      {error && <div className="empty" role="alert"><h2>The console can't read the metrics</h2><p>{error}</p></div>}
      <div role="tabpanel" id="dpanel" aria-labelledby={`dtab-${tab}`}>
        {!m ? <div className="grid"><div className="card span-12"><Skeleton lines={3} /></div><div className="card span-8"><Skeleton lines={6} /></div><div className="card span-4"><Skeleton lines={6} /></div></div>
          : tab === "Productivity" ? <Productivity m={m} />
          : tab === "Spending" ? <Spending m={m} />
          : tab === "Charters" ? <Charters version={version} />
          : tab === "Outcomes" ? <Outcomes m={m} />
          : <ScorerRates m={m} />}
      </div>
    </>
  );
}

function Ledger({ items }: { items: { v: ReactNode; k: string; s?: string }[] }) {
  return (
    <div className="ledger paper span-12">
      {items.map((it) => (
        <div className="stat lit" key={it.k}>
          <div className="v">{it.v}</div>
          <div className="k">{it.k}</div>
          {it.s && <div className="s">{it.s}</div>}
        </div>
      ))}
    </div>
  );
}

const PERSON = ["blocked", "escalated", "over-budget", "handed-off"];
const tone = (state: string) => (["done", "rejected"].includes(state) ? "done" : state.startsWith("awaiting") || PERSON.includes(state) ? "person" : "line");

function Productivity({ m }: { m: Metrics }) {
  const cyc = m.cycle_time_h;
  const { data: shape } = useLive<LineShape>("/api/blueprint", "static");
  return (
    <div className="grid">
      <Ledger items={[
        { v: <><Figure value={m.merged} format={(x) => String(Math.round(x))} /><small>of {m.tickets}</small></>, k: "Merged by people", s: "tickets merged, out of those taken" },
        { v: m.cost_per_merged_pr_usd === null ? "–" : <Figure value={m.cost_per_merged_pr_usd} format={(x) => usd(x, 3)} />, k: "Cost per merged PR", s: "every ticket's spend over merged PRs" },
        { v: pct(m.revert_rate), k: "Revert rate", s: "reverted within 14 days of merge" },
        { v: n(m.human_touches_per_pr, 1), k: "Human touches per PR", s: "replies and review rounds" },
      ]} />
      <section className="card span-7 lit">
        <h2>Cycle time per stage<small>median, hours on the line</small></h2>
        <Bars fmt={hours} rows={[
          { name: "Ticket to approved spec", value: cyc.ticket_to_approved_h ?? 0 },
          { name: "Approved to PR", value: cyc.approved_to_pr_h ?? 0 },
          { name: "PR to first review", value: cyc.pr_to_first_review_h ?? 0, tone: "person" },
          { name: "First review to merge", value: cyc.first_review_to_merge_h ?? 0, tone: "person" },
        ]} />
        <p className="note">Orange bars are time waiting on people; ink is the factory's own time. A bar with no length took under a minute.</p>
      </section>
      <section className="card span-5 lit">
        <h2>Clarification<small>learned per creator, repo and work type</small></h2>
        <dl className="kv">
          <dt>Questions per ticket</dt><dd className="mono">{n(m.questions_per_ticket)}</dd>
          <dt>Question rounds per ticket</dt><dd className="mono">{n(m.clarification_rounds_per_ticket)}</dd>
          <dt>Time to spec</dt><dd className="mono">{hours(m.time_to_spec_h)}</dd>
          <dt>Assumptions corrected</dt><dd className="mono">{m.assumption_correction_rate === null ? <span className="faint">none checked yet</span> : pct(m.assumption_correction_rate)}</dd>
          <dt>Rework loops per ticket</dt><dd className="mono">{n(m.rework_loops_per_ticket)}</dd>
          <dt>Lessons</dt><dd>{Object.entries(m.lessons).map(([k, v]) => `${v} ${k}`).join(", ") || "none yet"}</dd>
        </dl>
      </section>
      <section className="card span-12">
        <h2>Every ticket<small>where the numbers above come from</small></h2>
        <div className="table-wrap">
          <table className="stacked">
            <thead><tr><th>Ticket</th><th>Station</th><th className="num">Questions</th><th className="num">Rework loops</th><th className="num">Cost</th><th className="end">Merged</th></tr></thead>
            <tbody>{m.by_ticket.map((t) => (
              <tr key={t.key}>
                <td data-label="Ticket"><a href={`#/runs/${t.key}`} style={{ textDecoration: "none" }} aria-label={`Open ${t.key}`}><Plate k={t.key} tone={tone(t.state)} /></a></td>
                <td data-label="Station"><div>{label(t.state)}<MiniLine bp={shape} state={t.state} /></div></td><td className="num" data-label="Questions">{t.questions}</td><td className="num" data-label="Rework loops">{t.rework}</td><td className="num" data-label="Cost">{usd(t.cost, 3)}</td>
                <td data-label="Merged" className="end">{t.merged ? <span className="chip pass"><Icon name="check" size={13} />merged</span> : <span className="faint" aria-label="not merged">–</span>}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function Spending({ m }: { m: Metrics }) {
  const total = m.by_agent.reduce((a, r) => a + r.cost_usd, 0);
  const byTicket = [...m.by_ticket].sort((a, b) => b.cost - a.cost);
  const top = byTicket[0];
  return (
    <div className="grid">
      <Ledger items={[
        { v: <Figure value={total} format={(x) => usd(x, 3)} />, k: "All agent spend", s: "tickets, scorers and improver" },
        { v: <Figure value={m.scorer_cost_usd} format={(x) => usd(x, 3)} />, k: "Scorer spend", s: "never counted against a ticket" },
        { v: usd(m.budget.soft, 3), k: "Soft budget per ticket", s: "the Lead checks in" },
        { v: usd(m.budget.hard, 3), k: "Hard budget per ticket", s: "the ticket stops: over budget" },
      ]} />
      <section className="card span-8 lit">
        <h2>Spend per day<small>every agent call, priced at real rates</small></h2>
        <AreaChart data={m.by_day.map((d) => ({ label: day(d.day), value: d.cost_usd, t: Date.parse(`${d.day}T12:00:00`), note: `${d.calls} ${d.calls === 1 ? "call" : "calls"}` }))}
          format={(v) => usd(v, 3)} caption={`Days with at least one call, spaced by date; the ring is the last day, still open. Hover or focus a day for its spend.`} />
      </section>
      <section className="card span-4 lit">
        <h2>Spend by agent<small>model beside it</small></h2>
        <Bars fmt={(v) => usd(v, 3)} rows={m.by_agent.map((r) => ({ key: `${r.agent}${r.model}`, name: `${r.agent}, ${r.model.replace("claude-", "").replace(/-\d+-\d+$/, "")}`, value: r.cost_usd }))} />
      </section>
      <section className="card span-12 lit">
        <h2>Spend by ticket
          <small>{top ? `the costliest, ${top.key}, used ${((top.cost / m.budget.hard) * 100).toFixed(1)}% of the ${usd(m.budget.hard, 3)} hard budget` : "no ticket has spent anything yet"}</small></h2>
        <Bars fmt={(v) => usd(v, 3)} rows={byTicket.map((t) => ({ name: t.key, value: t.cost }))} />
      </section>
      <section className="card span-12">
        <h2>Tokens by agent</h2>
        <div className="table-wrap">
          <table className="stacked">
            <thead><tr><th>Agent</th><th>Model</th><th className="num">Calls</th><th className="num">Tokens in</th><th className="num">Cached</th><th className="num">Out</th><th className="num">Cost</th></tr></thead>
            <tbody>{m.by_agent.map((r) => (
              <tr key={`${r.agent}${r.model}`}><td data-label="Agent">{r.agent}</td><td className="mono faint" data-label="Model">{r.model}</td><td className="num" data-label="Calls">{r.calls}</td><td className="num" data-label="Tokens in">{r.tokens_in.toLocaleString()}</td><td className="num" data-label="Cached">{r.tokens_cached.toLocaleString()}</td><td className="num" data-label="Out">{r.tokens_out.toLocaleString()}</td><td className="num" data-label="Cost">{usd(r.cost_usd)}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </section>
    </div>
  );
}

function ScorerRates({ m }: { m: Metrics }) {
  const rows = Object.entries(m.scorers).sort((a, b) => a[1].pass_rate - b[1].pass_rate);
  const failing = rows.filter(([, s]) => s.pass_rate < 0.8).length;
  return (
    <div className="grid">
      <section className="card span-7 lit">
        <h2>Pass rate per scorer<small>latest score per run, lowest first</small></h2>
        <Bars fmt={pct} max={1} marks={[{ at: 0.8, label: "80%" }]}
          rows={rows.map(([k, s]) => ({ name: label(k.replace(/_/g, "-")), value: s.pass_rate, tone: s.pass_rate < 0.8 ? "fail" as const : undefined, hint: s.pass_rate < 0.8 ? "under 80%" : undefined }))} />
        <p className="note">{failing ? `${failing} ${failing === 1 ? "scorer passes" : "scorers pass"} less than 80% of runs (red, left of the mark).` : "Every scorer passes at least 80% of runs."} The improver turns failures into pull requests.</p>
      </section>
      <section className="card span-5">
        <h2>Mean score and cost</h2>
        <div className="table-wrap"><table>
          <thead><tr><th>Scorer</th><th className="num">Runs</th><th className="num">Mean</th><th className="num">Cost</th></tr></thead>
          <tbody>{rows.map(([k, s]) => <tr key={k}><td>{label(k.replace(/_/g, "-"))}</td><td className="num">{s.runs}</td><td className="num" style={s.pass_rate < 0.8 ? { color: "var(--fail)" } : undefined}>{s.mean_score.toFixed(2)}</td><td className="num">{usd(s.cost_usd)}</td></tr>)}</tbody>
        </table></div>
      </section>
    </div>
  );
}

type Charter = {
  name: string; title: string; owner: string; status: string; paused_reason: string | null; heartbeat_min: number;
  beats: number; last_beat_at: number | null;
  objectives: { id: string; desc: string; value?: number | null; target?: number; op?: string; met: boolean | null }[];
  history: { at: number; met: number; total: number }[];
  tickets: { ticket: string; objective: string; signal: string; outcome: string; state: string | null }[];
};

function Charters({ version }: { version?: string }) {
  const { data } = useLive<Charter[]>("/api/charters", version);
  if (!data) return <div className="card"><Skeleton lines={5} /></div>;
  if (!data.length) return (
    <div className="empty">
      <h2>No charters yet</h2>
      <p>A charter is a standing objective, such as "no unresolved Sentry issues", that files its own tickets when it slips. Add one in <code>charters/</code>.</p>
    </div>
  );
  return (
    <div className="grid">
      {data.map((c) => {
        const missed = c.history.filter((h) => h.met < h.total).length;
        return (
          <section className={`card lit ${data.length === 1 ? "span-12 charter-wide" : "span-6"}`} key={c.name} aria-label={`Charter ${c.name}`}>
            <div className="row" style={{ justifyContent: "space-between", alignItems: "flex-start" }}>
              <div>
                <h2 style={{ margin: 0 }}>{c.title}</h2>
                <p className="faint" style={{ margin: "4px 0 0", fontSize: 12.5 }}>
                  <span className="mono">{c.name}</span>, checked every {c.heartbeat_min} min, owned by {c.owner}
                </p>
              </div>
              <span className={`chip ${c.status === "active" ? "line" : "person"}`}>{c.status}</span>
            </div>
            {c.paused_reason && <p className="error" style={{ margin: "10px 0 0" }}>Paused: {c.paused_reason}</p>}
            <div style={{ marginTop: 14 }}>
              {c.objectives.map((o) => (
                <div className="objective" key={o.id}>
                  {o.met ? <span className="chip pass"><Icon name="check" size={13} />met</span>
                    : o.met === false ? <span className="chip fail"><Icon name="x" size={13} />not met</span>
                    : <span className="chip quiet">not measured</span>}
                  <span>{o.desc}</span>
                  {o.value !== undefined && o.value !== null && <span className="mono faint">now {o.value}, target {o.op === "<=" ? "at most" : o.op === ">=" ? "at least" : ""} {o.target}</span>}
                </div>
              ))}
            </div>
            <div style={{ marginTop: 12 }}>
              <div className="row" style={{ justifyContent: "space-between" }}>
                <span className="muted" style={{ fontSize: 13 }}>{c.beats} heartbeats{missed ? `, ${missed} with an objective missed` : ", every objective met"}</span>
                <span className="legend keys"><span><i className="beat-key" />met</span><span><i className="beat-key miss" />missed</span></span>
              </div>
              <div className="beats" role="img" aria-label={`Heartbeat history: ${c.history.length - missed} met, ${missed} missed, oldest first`}>
                {c.history.map((h) => <i key={h.at} className={h.met < h.total ? "miss" : undefined} title={`${new Date(h.at * 1000).toLocaleString()}: ${h.met} of ${h.total} met`} />)}
              </div>
            </div>
            {c.tickets.length > 0 && (
              <ul className="feed" style={{ marginTop: 8 }}>
                {c.tickets.map((t) => (
                  <li key={t.ticket} style={{ gridTemplateColumns: "auto minmax(0, 1fr)" }}>
                    <a href={`#/runs/${t.ticket}`} style={{ textDecoration: "none" }} aria-label={`Open ${t.ticket}`}><Plate k={t.ticket} tone={t.state ? tone(t.state) : "line"} /></a>
                    <span>{t.signal || t.objective}<span className="why">{t.outcome}, {t.state ? label(t.state) : "not picked up yet"}</span></span>
                  </li>
                ))}
              </ul>
            )}
          </section>
        );
      })}
    </div>
  );
}

type Breakdown = Record<string, { calls: number; cost_usd: number; seconds: number; ok_rate: number }>;
type Outcome = {
  autonomy_ratio: number | null; shelf_life: { merged: number; still_unchanged: number; median_days_until_changed: number | null };
  incidents: { opened: number; resolved: number; open: number; mttr_h: number | null; time_to_mitigate_h: number | null };
  releases: Record<string, number>; signal_to_release_h: number | null;
  by_stage: Breakdown; by_model: Breakdown; by_agent: Breakdown;
};

function Outcomes({ m }: { m: Metrics }) {
  const o = m.outcomes;
  if (!o) return <div className="empty"><h2>No outcome data yet</h2><p>Outcomes appear once a merged change has been released and watched.</p></div>;
  const rows = (b: Breakdown) => Object.entries(b).sort((a, b2) => b2[1].cost_usd - a[1].cost_usd)
    .map(([name, v]) => ({ key: name, name: <>{name} <span className="faint">{v.calls} calls</span></>, value: v.cost_usd }));
  return (
    <div className="grid">
      <Ledger items={[
        { v: o.autonomy_ratio === null ? "–" : `${Math.round(o.autonomy_ratio * 100)}%`, k: "Autonomy ratio", s: "merged with no human edits beyond the gates" },
        { v: hours(o.incidents.mttr_h), k: "Incident MTTR", s: o.incidents.opened ? `${o.incidents.resolved} of ${o.incidents.opened} incidents resolved; mitigated in ${hours(o.incidents.time_to_mitigate_h)}` : "no incident opened" },
        { v: hours(o.signal_to_release_h), k: "Signal to release", s: "ticket opened to released on staging, median" },
        { v: <>{o.shelf_life.still_unchanged}<small>of {o.shelf_life.merged}</small></>, k: "Code shelf life", s: o.shelf_life.median_days_until_changed === null ? "merged changes still unchanged" : `changed after ${o.shelf_life.median_days_until_changed} days, median` },
      ]} />
      <section className="card span-7 lit"><h2>Spend by stage</h2><Bars rows={rows(o.by_stage)} fmt={(v) => usd(v, 3)} /></section>
      <div className="span-5 stack" style={{ alignContent: "start" }}>
        <section className="card lit"><h2>Spend by model</h2><Bars rows={rows(o.by_model)} fmt={(v) => usd(v, 3)} /></section>
        <section className="card">
          <h2>Releases<small>through the canary on staging</small></h2>
          <div className="row">
            {Object.entries(o.releases).length ? Object.entries(o.releases).map(([k, v]) => (
              <span key={k} className={`chip ${k === "released" ? "pass" : k.includes("roll") ? "fail" : "quiet"}`}>
                {k === "released" && <Icon name="check" size={13} />}{v} {k.replace(/_/g, " ")}
              </span>
            )) : <span className="muted">None yet.</span>}
          </div>
        </section>
      </div>
      <section className="card span-12 lit"><h2>Spend by agent</h2><Bars rows={rows(o.by_agent)} fmt={(v) => usd(v, 3)} /></section>
    </div>
  );
}
