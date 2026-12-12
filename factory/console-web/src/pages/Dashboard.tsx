import { useState } from "react";
import { useLive, usd } from "../api";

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
  budget: { soft: number; hard: number };
};

const TABS = ["Productivity", "Spending", "Scorers", "Outcomes", "Charters"] as const;
const n = (x: number | null | undefined, d = 2) => (x === null || x === undefined ? "–" : Number(x).toFixed(d).replace(/\.?0+$/, "") || "0");
const pct = (x: number | null | undefined) => (x === null || x === undefined ? "–" : `${Math.round(x * 100)}%`);
const hours = (x: number | null | undefined) =>
  x === null || x === undefined ? "–" : x < 1 ? `${Math.round(x * 60)} min` : `${x.toFixed(1)} h`;

export function Dashboard({ version }: { version?: string }) {
  const { data: m, error } = useLive<Metrics>("/api/metrics", version);
  const [tab, setTab] = useState<(typeof TABS)[number]>("Productivity");
  return (
    <>
      <section className="head">
        <div>
          <h1>Dashboard</h1>
          <p>Computed from the run store; nothing here is entered by hand.</p>
        </div>
      </section>
      <div className="tabs" role="tablist">
        {TABS.map((t) => <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}>{t}</button>)}
      </div>
      {error && <p className="error">{error}</p>}
      {!m ? <div className="empty">Loading metrics…</div> : tab === "Productivity" ? <Productivity m={m} /> : tab === "Spending" ? <Spending m={m} /> : tab === "Charters" ? <Charters version={version} /> : tab === "Outcomes" ? <Outcomes m={m} /> : <ScorerRates m={m} />}
    </>
  );
}

function Stat({ v, k, s }: { v: string; k: string; s?: string }) {
  return (
    <div className="card lit stat span-3">
      <div className="v">{v}</div>
      <div className="k">{k}</div>
      {s && <div className="s">{s}</div>}
    </div>
  );
}

export function Bars({ rows, max, fmt, tone }: { rows: { name: string; value: number; tone?: "person" | "fail" }[]; max?: number; fmt: (v: number) => string; tone?: "person" | "fail" }) {
  const top = max ?? Math.max(1e-9, ...rows.map((r) => r.value));
  if (!rows.length) return <p className="muted">No data yet.</p>;
  return (
    <div className="bars" role="list">
      {rows.map((r) => (
        <div className="bar" role="listitem" key={r.name} aria-label={`${r.name}: ${fmt(r.value)}`}>
          <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={r.name}>{r.name}</span>
          <span className="track"><span className={`fill ${r.tone ?? tone ?? ""}`} style={{ display: "block", width: `${Math.max(1.5, (r.value / top) * 100)}%` }} /></span>
          <span className="v">{fmt(r.value)}</span>
        </div>
      ))}
    </div>
  );
}

function Productivity({ m }: { m: Metrics }) {
  const cyc = m.cycle_time_h;
  return (
    <div className="grid">
      <Stat v={`${m.merged}/${m.tickets}`} k="Merged by people" s="tickets merged / taken" />
      <Stat v={usd(m.cost_per_merged_pr_usd, 3)} k="Cost per merged PR" s="every ticket's spend over merged PRs" />
      <Stat v={pct(m.revert_rate)} k="Revert rate" s="reverted within 14 days of merge" />
      <Stat v={n(m.human_touches_per_pr, 1)} k="Human touches per PR" s="replies and review rounds" />
      <div className="card span-6">
        <h2>Cycle time per stage<small>median</small></h2>
        <Bars fmt={hours} rows={[
          { name: "Ticket → approved spec", value: cyc.ticket_to_approved_h ?? 0 },
          { name: "Approved → PR", value: cyc.approved_to_pr_h ?? 0 },
          { name: "PR → first review", value: cyc.pr_to_first_review_h ?? 0, tone: "person" },
          { name: "First review → merge", value: cyc.first_review_to_merge_h ?? 0, tone: "person" },
        ]} />
        <p className="faint" style={{ margin: "12px 0 0", fontSize: 12.5 }}>Amber bars are time waiting on people.</p>
      </div>
      <div className="card span-6">
        <h2>Clarification<small>learned per creator, repo and work type</small></h2>
        <dl className="kv">
          <dt>Questions per ticket</dt><dd className="mono">{n(m.questions_per_ticket)}</dd>
          <dt>Question rounds per ticket</dt><dd className="mono">{n(m.clarification_rounds_per_ticket)}</dd>
          <dt>Time to spec</dt><dd className="mono">{hours(m.time_to_spec_h)}</dd>
          <dt>Assumptions corrected</dt><dd className="mono">{pct(m.assumption_correction_rate)}</dd>
          <dt>Rework loops per ticket</dt><dd className="mono">{n(m.rework_loops_per_ticket)}</dd>
          <dt>Lessons</dt><dd className="mono">{Object.entries(m.lessons).map(([k, v]) => `${v} ${k}`).join(", ") || "none yet"}</dd>
        </dl>
      </div>
      <div className="card span-12">
        <h2>Every ticket<small>where the numbers above come from</small></h2>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Ticket</th><th>Station</th><th className="num">Questions</th><th className="num">Rework loops</th><th className="num">Cost</th><th>Merged</th></tr></thead>
            <tbody>{m.by_ticket.map((t) => (
              <tr key={t.key}><td className="mono">{t.key}</td><td>{t.state.replace(/-/g, " ")}</td><td className="num">{t.questions}</td><td className="num">{t.rework}</td><td className="num">{usd(t.cost, 3)}</td><td>{t.merged ? <span className="chip pass">✓ merged</span> : <span className="faint" aria-label="not merged">–</span>}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function Spending({ m }: { m: Metrics }) {
  const total = m.by_agent.reduce((a, r) => a + r.cost_usd, 0);
  const byTicket = [...m.by_ticket].sort((a, b) => b.cost - a.cost);
  return (
    <div className="grid">
      <Stat v={usd(total, 3)} k="All agent spend" s="tickets, scorers and improver" />
      <Stat v={usd(m.scorer_cost_usd, 3)} k="Scorer spend" s="never counted against a ticket" />
      <Stat v={usd(m.budget.soft, 0)} k="Soft budget per ticket" s="the Lead checks in" />
      <Stat v={usd(m.budget.hard, 0)} k="Hard budget per ticket" s="the ticket stops: over budget" />
      <div className="card span-6">
        <h2>Spend by agent<small>model in brackets</small></h2>
        <Bars fmt={(v) => usd(v, 3)} rows={m.by_agent.map((r) => ({ name: `${r.agent} (${r.model.replace("claude-", "").replace(/-5-5$/, "")})`, value: r.cost_usd }))} />
      </div>
      <div className="card span-6">
        <h2>Spend by ticket<small>against the ${m.budget.hard} hard budget</small></h2>
        <Bars fmt={(v) => usd(v, 3)} max={Math.max(...byTicket.map((t) => t.cost), 0.0001)} rows={byTicket.map((t) => ({ name: t.key, value: t.cost }))} />
      </div>
      <div className="card span-12">
        <h2>Tokens by agent</h2>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Agent</th><th>Model</th><th className="num">Calls</th><th className="num">Tokens in</th><th className="num">Cached</th><th className="num">Out</th><th className="num">Cost</th></tr></thead>
            <tbody>{m.by_agent.map((r) => (
              <tr key={`${r.agent}${r.model}`}><td>{r.agent}</td><td className="mono faint">{r.model}</td><td className="num">{r.calls}</td><td className="num">{r.tokens_in.toLocaleString()}</td><td className="num">{r.tokens_cached.toLocaleString()}</td><td className="num">{r.tokens_out.toLocaleString()}</td><td className="num">{usd(r.cost_usd)}</td></tr>
            ))}</tbody>
          </table>
        </div>
      </div>
    </div>
  );
}

function ScorerRates({ m }: { m: Metrics }) {
  const rows = Object.entries(m.scorers);
  return (
    <div className="grid">
      <div className="card span-7">
        <h2>Pass rate per scorer<small>latest score per run</small></h2>
        <Bars fmt={pct} max={1} rows={rows.map(([k, s]) => ({ name: k.replace(/_/g, " "), value: s.pass_rate, tone: s.pass_rate < 0.8 ? "fail" as const : undefined }))} />
        <p className="faint" style={{ margin: "12px 0 0", fontSize: 12.5 }}>Red bars pass less than 80% of runs; the improver turns their failures into pull requests.</p>
      </div>
      <div className="card span-5">
        <h2>Mean score and cost</h2>
        <div className="table-wrap"><table>
          <thead><tr><th>Scorer</th><th className="num">Runs</th><th className="num">Mean</th><th className="num">Cost</th></tr></thead>
          <tbody>{rows.map(([k, s]) => <tr key={k}><td>{k.replace(/_/g, " ")}</td><td className="num">{s.runs}</td><td className="num">{s.mean_score.toFixed(2)}</td><td className="num">{usd(s.cost_usd)}</td></tr>)}</tbody>
        </table></div>
      </div>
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
  if (!data) return <div className="empty">Loading charters…</div>;
  if (!data.length) return <div className="empty">No charters in charters/.</div>;
  return (
    <div className="grid">
      {data.map((c) => (
        <div className="card span-6" key={c.name} aria-label={`Charter ${c.name}`}>
          <div className="mono faint" style={{ fontSize: 12.5 }}>{c.name} · every {c.heartbeat_min} min · owner {c.owner} · {c.status}</div>
          <h2 style={{ margin: "4px 0 10px" }}>{c.title}</h2>
          {c.paused_reason && <p className="error" style={{ margin: "0 0 8px" }}>Paused: {c.paused_reason}</p>}
          <Bars
            rows={c.objectives.map((o) => ({ name: `${o.met ? "met" : o.met === false ? "not met" : "not measured"} · ${o.desc}`, value: o.met ? 1 : 0.02, tone: o.met === false ? "fail" : undefined }))}
            max={1}
            fmt={(v) => (v >= 1 ? "met" : "open")}
          />
          <p className="muted" style={{ fontSize: 13 }}>
            {c.beats} heartbeats{c.history.length ? ` · progress ${c.history.map((h) => `${h.met}/${h.total}`).join(" → ")}` : ""}
          </p>
          {c.tickets.length > 0 && (
            <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
              {c.tickets.map((t) => <li key={t.ticket}><a href={`#/runs/${t.ticket}`}>{t.ticket}</a> · {t.outcome} · {t.state ?? "not picked up yet"} · {t.signal || t.objective}</li>)}
            </ul>
          )}
        </div>
      ))}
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
  const o = (m as unknown as { outcomes?: Outcome }).outcomes;
  if (!o) return <div className="empty">No outcome data yet.</div>;
  const rows = (b: Breakdown) => Object.entries(b).map(([name, v]) => ({ name: `${name} · ${v.calls} calls`, value: v.cost_usd }));
  return (
    <div className="grid">
      <Stat v={o.autonomy_ratio === null ? "–" : `${Math.round(o.autonomy_ratio * 100)}%`} k="Autonomy ratio" s="merged with no human edits beyond the gates" />
      <Stat v={hours(o.incidents.mttr_h)} k="Incident MTTR" s={`${o.incidents.resolved}/${o.incidents.opened} incidents resolved · mitigate ${hours(o.incidents.time_to_mitigate_h)}`} />
      <Stat v={hours(o.signal_to_release_h)} k="Signal to release" s="ticket opened → released on staging (median)" />
      <Stat v={`${o.shelf_life.still_unchanged}/${o.shelf_life.merged}`} k="Code shelf life" s={o.shelf_life.median_days_until_changed === null ? "merged changes still unchanged" : `changed after ${o.shelf_life.median_days_until_changed} days (median)`} />
      <div className="card span-4"><h2>Spend by stage</h2><Bars rows={rows(o.by_stage)} fmt={(v) => usd(v, 3)} /></div>
      <div className="card span-4"><h2>Spend by model</h2><Bars rows={rows(o.by_model)} fmt={(v) => usd(v, 3)} /></div>
      <div className="card span-4"><h2>Spend by agent</h2><Bars rows={rows(o.by_agent)} fmt={(v) => usd(v, 3)} /></div>
      <div className="card span-12 muted" style={{ fontSize: 13 }}>Releases: {Object.entries(o.releases).map(([k, v]) => `${v} ${k.replace("_", " ")}`).join(" · ") || "none yet"}</div>
    </div>
  );
}
