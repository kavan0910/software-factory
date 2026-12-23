import { useState } from "react";
import { useLive, usd } from "../api";
import { nameOf, station } from "../stations";
import { AreaChart, Bars, Empty, Failed, Figure, Icon, More, PageHead, Plate, Result, Skeleton, Stat, TabPanel, Tabs } from "../ui";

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

/** One question per tab. Each leads with its figures and one chart; the tables behind them are a click away. */
export function Dashboard({ version }: { version?: string }) {
  const { data: m, error, reload } = useLive<Metrics>("/api/metrics", version);
  const [tab, setTab] = useTab();
  if (error && !m) return <><PageHead title="Dashboard" /><Failed what="the metrics" error={error} retry={reload} /></>;
  if (m && m.tickets === 0) return <><PageHead title="Dashboard" /><Empty title="Nothing to measure yet"><p>Cycle time, spend and scores appear here once the first ticket has moved through the line.</p></Empty></>;
  return (
    <>
      <PageHead title="Dashboard" />
      <Tabs id="dash" label="Dashboard sections" value={tab} onChange={setTab} options={TABS.map((t) => ({ id: t, label: t }))} />
      <TabPanel id="dash" tab={tab}>
        {!m ? <div className="card"><Skeleton lines={6} /></div>
          : tab === "Productivity" ? <Productivity m={m} />
          : tab === "Spending" ? <Spending m={m} />
          : tab === "Charters" ? <Charters version={version} />
          : tab === "Outcomes" ? <Outcomes m={m} />
          : <ScorerRates m={m} />}
      </TabPanel>
    </>
  );
}

const int = (x: number) => String(Math.round(x));
const money = (x: number) => usd(x, x < 1 ? 3 : 2);
const Money = ({ v }: { v: number }) => <Figure value={v} format={money} />;

function Productivity({ m }: { m: Metrics }) {
  const cyc = m.cycle_time_h;
  return (
    <div className="stack">
      <dl className="fig-stats lead">
        <Stat label="Merged" note="Tickets merged by people, out of those taken" value={<><Figure value={m.merged} format={int} /><small>of {m.tickets}</small></>} />
        {m.merged > 0 && <><Stat label="Cost per merged PR" note="Every ticket's spend over merged PRs" value={m.cost_per_merged_pr_usd === null ? "–" : <Money v={m.cost_per_merged_pr_usd} />} />
        <Stat label="Reverted" note="Within 14 days of merge" value={pct(m.revert_rate)} />
        <Stat label="Human touches per PR" note="Replies and review rounds" value={n(m.human_touches_per_pr, 1)} /></>}
      </dl>

      {Object.values(cyc).every((x) => !x) ? (
        <Empty title="No ticket has gone all the way yet"><p>Once one reaches a pull request, this shows where its time went: the factory's own, and the time it waited on people.</p></Empty>
      ) : (
      <section className="card">
        <h2>Where the time goes</h2>
        <Bars fmt={hours} rows={[
          { name: "Ticket to approved spec", value: cyc.ticket_to_approved_h ?? 0 },
          { name: "Approved to PR", value: cyc.approved_to_pr_h ?? 0 },
          { name: "PR to first review", value: cyc.pr_to_first_review_h ?? 0, tone: "person" },
          { name: "First review to merge", value: cyc.first_review_to_merge_h ?? 0, tone: "person" },
        ]} />
        <p className="legend"><span><i />Factory time</span><span><i className="person" />Waiting on people</span></p>
      </section>
      )}
      <section className="card">
        <More label="Questions, rework and lessons">
          <dl className="kv">
            <dt>Questions per ticket</dt><dd>{n(m.questions_per_ticket)}</dd>
            <dt>Question rounds per ticket</dt><dd>{n(m.clarification_rounds_per_ticket)}</dd>
            <dt>Time to spec</dt><dd>{hours(m.time_to_spec_h)}</dd>
            <dt>Assumptions corrected</dt><dd>{m.assumption_correction_rate === null ? "None checked yet" : pct(m.assumption_correction_rate)}</dd>
            <dt>Rework loops per ticket</dt><dd>{n(m.rework_loops_per_ticket)}</dd>
            <dt>Lessons</dt><dd>{Object.entries(m.lessons).map(([k, v]) => `${v} ${k}`).join(", ") || "None yet"}</dd>
          </dl>
        </More>
        <More label={`Every ticket, ${m.by_ticket.length}`}>
          <div className="table-wrap">
            <table className="stacked">
              <thead><tr><th>Ticket</th><th>Station</th><th className="num">Questions</th><th className="num">Rework loops</th><th className="num">Cost</th><th className="num">Merged</th></tr></thead>
              <tbody>{m.by_ticket.map((t) => (
                <tr key={t.key}>
                  <td data-label="Ticket"><a href={`#/runs/${t.key}`} aria-label={`Open ${t.key}`}><Plate k={t.key} /></a></td>
                  <td data-label="Station">{station(t.state)}</td><td className="num" data-label="Questions">{t.questions}</td><td className="num" data-label="Rework loops">{t.rework}</td><td className="num" data-label="Cost">{usd(t.cost, 3)}</td>
                  <td data-label="Merged" className="num">{t.merged ? <Result ok>Merged</Result> : <span className="faint">No</span>}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        </More>
      </section>
    </div>
  );
}

const TOP = 12;
function Spending({ m }: { m: Metrics }) {
  const total = m.by_agent.reduce((a, r) => a + r.cost_usd, 0);
  const byTicket = [...m.by_ticket].sort((a, b) => b.cost - a.cost);
  return (
    <div className="stack">
      <dl className="fig-stats lead">
        <Stat label="Spent in all" note="Tickets, scorers and improver" value={<Money v={total} />} />
        <Stat label="On scorers" note="Never counted against a ticket" value={<Money v={m.scorer_cost_usd} />} />
        <Stat label="Lead checks in at" note="Soft budget per ticket" value={money(m.budget.soft)} />
        <Stat label="Ticket stops at" note="Hard budget per ticket" value={money(m.budget.hard)} />
      </dl>
      <section className="card">
        <h2 className="chart-h">Spend per day</h2>
        <AreaChart height={220} data={m.by_day.map((d) => ({ label: day(d.day), value: d.cost_usd, t: Date.parse(`${d.day}T12:00:00`), note: `${d.calls} ${d.calls === 1 ? "call" : "calls"}` }))}
          format={(v) => usd(v, 3)} caption="Spend per day, for days with at least one call. The ring is the last day, still open." />
      </section>
      <section className="card">
        <h2>By agent</h2>
        <Bars fmt={(v) => usd(v, 3)} rows={m.by_agent.map((r) => ({ key: `${r.agent}${r.model}`, name: <>{r.agent} <small>{r.model.replace("claude-", "").replace(/-\d+-\d+$/, "")}</small></>, value: r.cost_usd }))} />
      </section>
      <section className="card">
        <More label={`By ticket, ${byTicket.length > TOP ? `top ${TOP} of ` : ""}${byTicket.length}`}><Bars fmt={(v) => usd(v, 3)} rows={byTicket.slice(0, TOP).map((t) => ({ name: t.key, value: t.cost }))} /></More>
        <More label="Tokens by agent">
          <div className="table-wrap">
            <table className="stacked">
              <thead><tr><th>Agent</th><th>Model</th><th className="num">Calls</th><th className="num">Tokens in</th><th className="num">Cached</th><th className="num">Out</th><th className="num">Cost</th></tr></thead>
              <tbody>{m.by_agent.map((r) => (
                <tr key={`${r.agent}${r.model}`}><td data-label="Agent">{r.agent}</td><td className="faint" data-label="Model">{r.model}</td><td className="num" data-label="Calls">{r.calls}</td><td className="num" data-label="Tokens in">{r.tokens_in.toLocaleString()}</td><td className="num" data-label="Cached">{r.tokens_cached.toLocaleString()}</td><td className="num" data-label="Out">{r.tokens_out.toLocaleString()}</td><td className="num" data-label="Cost">{usd(r.cost_usd)}</td></tr>
              ))}</tbody>
            </table>
          </div>
        </More>
      </section>
    </div>
  );
}

function ScorerRates({ m }: { m: Metrics }) {
  const rows = Object.entries(m.scorers).sort((a, b) => a[1].pass_rate - b[1].pass_rate);
  const failing = rows.filter(([, s]) => s.pass_rate < 0.8).length;
  if (!rows.length) return <Empty title="No run is scored yet"><p>The scorers run when a ticket's pull request opens, and again at merge.</p></Empty>;
  return (
    <div className="stack">
      <section className="card">
        <h2>{failing ? `${failing} ${failing === 1 ? "scorer passes" : "scorers pass"} less than 80% of runs` : "Every scorer passes at least 80% of runs"}</h2>
        <Bars fmt={pct} max={1} marks={[{ at: 0.8, label: "80%" }]}
          rows={rows.map(([k, s]) => ({ key: k, name: nameOf(k), value: s.pass_rate, tone: s.pass_rate < 0.8 ? "fail" as const : undefined, hint: s.pass_rate < 0.8 ? "under 80%" : undefined }))} />
      </section>
      <section className="card">
        <More label="Mean score and cost">
          <div className="table-wrap"><table>
            <thead><tr><th>Scorer</th><th className="num">Runs</th><th className="num">Mean</th><th className="num">Cost</th></tr></thead>
            <tbody>{rows.map(([k, s]) => <tr key={k}><td>{nameOf(k)}</td><td className="num">{s.runs}</td><td className="num">{s.mean_score.toFixed(2)}</td><td className="num">{usd(s.cost_usd)}</td></tr>)}</tbody>
          </table></div>
        </More>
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
  const { data, error, reload } = useLive<Charter[]>("/api/charters", version);
  if (error && !data) return <Failed what="the charters" error={error} retry={reload} />;
  if (!data) return <div className="card"><Skeleton lines={5} /></div>;
  if (!data.length) return <Empty title="No charters yet"><p>A charter is a standing objective, such as “no unresolved Sentry issues”, that files its own tickets when it slips. Add one in <code>charters/</code>.</p></Empty>;
  return (
    <div className="stack">
      {data.map((c) => {
        const missed = c.history.filter((h) => h.met < h.total).length;
        return (
          <section className="card charter" key={c.name} aria-label={`Charter ${c.name}`}>
            <div className="row spread">
              <h2>{c.title}</h2>
              {c.status !== "active" && <span className="status person"><Icon name="pause" size={14} />{c.status}</span>}
            </div>
            {c.paused_reason && <p className="error">Paused: {c.paused_reason}</p>}
            <ul className="rows">
              {c.objectives.map((o) => (
                <li className="rowline" key={o.id}>
                  <span className="main"><b>{o.desc}</b>{o.value !== undefined && o.value !== null && <span>Now {o.value}, target {o.op === "<=" ? "at most" : o.op === ">=" ? "at least" : ""} {o.target}</span>}</span>
                  {o.met === null ? <span className="faint">Not measured</span> : <Result ok={o.met}>{o.met ? "Met" : "Not met"}</Result>}
                </li>
              ))}
            </ul>
            <div className="beats" role="img" aria-label={`Check history: ${c.history.length - missed} met, ${missed} missed, oldest first`}>
              {c.history.map((h) => <i key={h.at} className={h.met < h.total ? "miss" : undefined} title={`${new Date(h.at * 1000).toLocaleString()}: ${h.met} of ${h.total} met`} />)}
              <span className="faint">{c.beats} checks, {missed ? `${missed} missed` : "all met"}</span>
            </div>
            <More label={c.tickets.length ? `Details and ${c.tickets.length} filed ${c.tickets.length === 1 ? "ticket" : "tickets"}` : "Details"}>
              <p className="faint"><code>{c.name}</code>, checked every {c.heartbeat_min} min, owned by {c.owner}</p>
              {c.tickets.length > 0 && (
                <ul className="feed">
                  {c.tickets.map((t) => (
                    <li key={t.ticket}><a href={`#/runs/${t.ticket}`} aria-label={`Open ${t.ticket}`}><Plate k={t.ticket} /></a><span>{t.signal || t.objective}<small>{t.outcome}</small></span><span className="faint">{t.state ? station(t.state) : "Not picked up yet"}</span></li>
                  ))}
                </ul>
              )}
            </More>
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
  flags?: { name: string; status: string; percent: number }[];
  by_stage: Breakdown; by_model: Breakdown; by_agent: Breakdown;
};

function Outcomes({ m }: { m: Metrics }) {
  const o = m.outcomes;
  if (!o) return <Empty title="No outcome data yet"><p>Outcomes appear once a merged change has been released and watched.</p></Empty>;
  const rows = (b: Breakdown) => Object.entries(b).sort((a, b2) => b2[1].cost_usd - a[1].cost_usd)
    .map(([name, v]) => ({ key: name, name: <>{name} <small>{v.calls} calls</small></>, value: v.cost_usd }));
  const releases = Object.entries(o.releases);
  const nothing = o.autonomy_ratio === null && !o.incidents.opened && o.signal_to_release_h === null && !o.shelf_life.merged;
  return (
    <div className="stack">
      {nothing ? <p className="faint after">Autonomy, incidents, signal to release and shelf life appear once a merged change has been released and watched.</p> : <dl className="fig-stats lead">
        <Stat label="Autonomy" note="Merged with no human edits beyond the gates" value={pct(o.autonomy_ratio)} />
        <Stat label="Incident resolved in" note={o.incidents.opened ? `${o.incidents.resolved} of ${o.incidents.opened} incidents resolved; mitigated in ${hours(o.incidents.time_to_mitigate_h)}` : "No incident opened"} value={hours(o.incidents.mttr_h)} />
        <Stat label="Signal to release" note="Ticket opened to released on staging, median" value={hours(o.signal_to_release_h)} />
        <Stat label="Still unchanged" note={o.shelf_life.median_days_until_changed === null ? "Merged changes nobody has had to touch" : `Changed after ${o.shelf_life.median_days_until_changed} days, median`} value={<>{o.shelf_life.still_unchanged}<small>of {o.shelf_life.merged}</small></>} />
      </dl>}
      <section className="card">
        <h2>Spend by stage</h2>
        <Bars rows={rows(o.by_stage)} fmt={(v) => usd(v, 3)} />
      </section>
      <section className="card">
        <More label="Spend by model"><Bars rows={rows(o.by_model)} fmt={(v) => usd(v, 3)} /></More>
        <More label="Spend by agent"><Bars rows={rows(o.by_agent)} fmt={(v) => usd(v, 3)} /></More>
        {!!o.flags?.length && <More label={`Feature flags, ${o.flags.length}`}>
          <div className="row">{o.flags.map((f) => <span key={f.name} className="tag">{f.name}: {f.status === "off" ? "switched off" : f.status === "held" ? "stopped" : `on for ${f.percent}%`}</span>)}</div>
        </More>}
        <More label={releases.length ? `Releases, ${releases.reduce((a, [, v]) => a + v, 0)}` : "Releases"}>
          {releases.length ? <div className="row">{releases.map(([k, v]) => <span key={k} className="tag">{v} {k.replace(/_/g, " ")}</span>)}</div> : <p className="muted">None yet.</p>}
          {o.incidents.opened > 0 && <p className="muted">{o.incidents.open} of {o.incidents.opened} incidents still open.</p>}
        </More>
      </section>
    </div>
  );
}
