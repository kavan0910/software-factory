import { useState } from "react";
import { ago, post, usd, useLive } from "../api";
import type { Go, Toast } from "../App";
import { Dialog, Empty, Failed, More, PageHead, Plate, Result, Skeleton, Stat, TabPanel, Tabs } from "../ui";

type Severity = "critical" | "high" | "medium" | "low";
type Repo = {
  repo: string; status: string; commit?: string; started_at?: number; parts_read?: number; parts?: number;
  files_not_read?: number; gaps?: string[]; open?: Partial<Record<Severity, number>>; unsure?: number; cost_usd?: number;
};
type Attack = {
  id: number; title: string; severity: Severity; cwe: string; impact: string; status: string; ticket: string | null;
  found_at: number; fixed_at: number | null; repo: string; ops: string[]; drill: boolean; proven: boolean;
};
type Source = {
  id: number; repo: string; source: string; severity: Severity; cwe: string; title: string; file: string; line: number | null;
  why: string; fix: string; status: string; note: string; ticket: string | null; found_at: number;
};
type Check = { ticket: string; op: string; kind: "own" | "standing"; outcome: string; main_outcome: string | null; verdict: string; reason: string; at: number };
type Board = {
  plants: Record<string, { drills: number; caught: number }>; drills: number; detection_rate: number | null;
  sources: Record<string, { found: number; decided: number; false_alarm_rate: number | null }>;
  checks: { pass: number; block: number; advice: number; infra: number }; real_flaws_fixed: number; avg_days_to_fix: number | null;
};
type Data = {
  enabled: boolean; scan_every_h: number; scanning: boolean; scan_wanted: boolean; repos: Repo[]; attacks: Attack[];
  source: Source[]; checks: Check[]; scoreboard: Board;
};

const cap = (s: string) => s[0].toUpperCase() + s.slice(1);
const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const pct = (n: number | null) => (n === null ? "No data yet" : `${Math.round(n * 100)}%`);
const NAMES: Record<string, string> = { review: "Source review", gitleaks: "gitleaks", semgrep: "semgrep", trivy: "trivy" };
const VERDICT: Record<string, string> = { pass: "Stays closed", block: "Stopped the change", advice: "Advice only", infra: "Could not run" };
const OUTCOME: Record<string, string> = { reproduced: "still works", blocked: "blocked", inconclusive: "could not be checked" };

type Tab = "open" | "checks" | "score";

export function Security({ version, go, toast }: { version?: string; go: Go; toast: Toast }) {
  const { data, error, reload } = useLive<Data>("/api/security", version);
  const [tab, setTab] = useState<Tab>("open");
  if (error && !data) return <><PageHead title="Security" /><Failed what="the security findings" error={error} retry={reload} /></>;
  if (!data) return <><PageHead title="Security" /><div className="card" aria-busy="true"><Skeleton lines={6} /></div></>;

  const attacks = data.attacks.filter((a) => !a.drill && a.status !== "fixed");
  const proven = attacks.filter((a) => a.proven), unproven = attacks.filter((a) => !a.proven);
  const open = proven.length + data.source.length;
  const waiting = data.scanning || data.scan_wanted;
  const scanned = data.repos.every((r) => r.status === "done" && !r.gaps?.length);
  const ask = async () => {
    try {
      const r = await post<{ already_asked: boolean }>("/api/security/scan");
      toast(r.already_asked ? "A scan is already asked for" : "The runner will start the scan");
      reload();
    } catch (e) {
      toast(String(e).replace(/^Error: /, ""), true);
    }
  };
  return (
    <>
      <PageHead title={open ? count(open, "open finding") : unproven.length ? "Nothing proven, but something to look at" : scanned ? "No open findings" : data.repos.every((r) => r.status === "never scanned") ? "Not scanned yet" : "Nothing found in what was scanned"}
        sub={data.scan_every_h ? `Scanned every ${data.scan_every_h} hours` : "Scanned when you ask"}>
        <button className="btn primary" disabled={waiting} onClick={ask}>{data.scanning ? "Scanning" : data.scan_wanted ? "Scan asked for" : "Scan now"}</button>
      </PageHead>
      <Tabs id="se" label="Security sections" value={tab} onChange={setTab} options={[
        { id: "open", label: "Findings", count: open || undefined }, { id: "checks", label: "Checks on changes", count: data.checks.length || undefined }, { id: "score", label: "Scoreboard" }]} />
      <TabPanel id="se" tab={tab}>
        {tab === "open" && <Findings data={data} proven={proven} unproven={unproven} go={go} toast={toast} reload={reload} />}
        {tab === "checks" && <Checks data={data} go={go} />}
        {tab === "score" && <Scoreboard b={data.scoreboard} />}
      </TabPanel>
    </>
  );
}

function Findings({ data, proven, unproven, go, toast, reload }: { data: Data; proven: Attack[]; unproven: Attack[]; go: Go; toast: Toast; reload: () => void }) {
  const [dismissing, setDismissing] = useState<Source | null>(null);
  const [busy, setBusy] = useState(false);
  const act = async (fn: () => Promise<string>) => {
    setBusy(true);
    try {
      toast(await fn());
      setDismissing(null);
      reload();
    } catch (e) {
      toast(String(e).replace(/^Error: /, ""), true);
    }
    setBusy(false);
  };
  return (
    <div className="stack findings">
      <Coverage repos={data.repos} />
      <Attacks title="Proven by attack" rows={proven} go={go} />
      <Attacks title="Reported, not proven" rows={unproven} go={go} />
      {data.source.length > 0 && (
        <section className="card">
          <h2>Found in the source</h2>
          <ul className="rows">
            {data.source.map((f) => (
              <li key={f.id}><More label={<><span className={`tag sev-${f.severity}`}>{cap(f.severity)}</span><b className="grow cut">{cap(f.title)}</b><span className="faint cut">{f.file.split("/").pop()}{f.line ? `:${f.line}` : ""}</span></>}>
                <p>{f.why}</p>
                {f.fix && <p><b>Fix:</b> {f.fix}</p>}
                <p className="faint"><code>{f.file}{f.line ? `:${f.line}` : ""}</code> in {f.repo}. {NAMES[f.source] ?? f.source}{f.cwe ? `, ${f.cwe}` : ""}, found {ago(f.found_at)}{f.status === "unsure" ? ". The judge could not decide: a person should look." : ""}</p>
                {f.ticket ? <button className="btn small" onClick={() => go("runs", f.ticket!)}>Open {f.ticket}</button> : (
                  <p className="finding-acts">
                    <button className="btn small" disabled={busy} onClick={() => act(async () => `Made ticket ${(await post<{ ticket: string }>(`/api/security/source/${f.id}/file`)).ticket}`)}>Make a ticket</button>
                    <button className="btn small" disabled={busy} onClick={() => setDismissing(f)}>Dismiss</button>
                  </p>
                )}
              </More></li>
            ))}
          </ul>
        </section>
      )}
      <Dialog open={!!dismissing} onClose={() => setDismissing(null)} busy={busy} title="Dismiss this finding" lede={dismissing?.title}>
        <form className="form" onSubmit={(e) => {
          e.preventDefault();
          const reason = String(new FormData(e.currentTarget).get("reason") ?? "");
          act(async () => { await post(`/api/security/source/${dismissing!.id}/dismiss`, { reason }); return "Dismissed. Later scans will respect it."; });
        }}>
          <label>Why is it not a problem?<textarea name="reason" rows={3} required minLength={5} /></label>
          <button className="btn primary" disabled={busy}>Dismiss finding</button>
        </form>
      </Dialog>
    </div>
  );
}

function Attacks({ title, rows, go }: { title: string; rows: Attack[]; go: Go }) {
  if (!rows.length) return null;
  return (
    <section className="card">
      <h2>{title}</h2>
      <ul className="rows">
        {rows.map((a) => (
          <li key={a.id}><More label={<><span className={`tag${a.proven ? ` sev-${a.severity}` : ""}`}>{cap(a.severity)}</span><b className="grow cut">{a.title}</b>{a.ticket && <Plate k={a.ticket} />}</>}>
            <p>{a.impact}</p>
            <ul className="plain">{a.ops.map((o) => <li key={o}><code>{o}</code></li>)}</ul>
            <p className="faint">{a.repo}, found {ago(a.found_at)}{a.status === "regressed" ? ". It was fixed before and is back." : a.proven ? "" : ". The attack did not hold up when it was checked again."}</p>
            {a.ticket && <button className="btn small" onClick={() => go("runs", a.ticket!)}>Open {a.ticket}</button>}
          </More></li>
        ))}
      </ul>
    </section>
  );
}

/** What was looked at, and first of all what was not: an empty list below means little without it. */
function Coverage({ repos }: { repos: Repo[] }) {
  return (
    <section className="card">
      <h2>What the last scan covered</h2>
      <ul className="rows">
        {repos.map((r) => r.status === "never scanned" ? (
          <li key={r.repo} className="rowline"><span className="main"><b>{r.repo}</b><span>Never scanned, so nothing is known about its source</span></span></li>
        ) : (
          <li key={r.repo} className="rowline"><span className="main">
            <b>{r.repo}</b>
            <span>{r.status === "failed" ? "The last scan failed" : r.status === "paused" ? "Stopped early" : r.status === "running" ? "Scanning" : `Scanned ${ago(r.started_at)}`}
              {r.parts ? `. ${r.parts_read} of ${count(r.parts, "part")} of the source read` : ""}{r.cost_usd ? `, ${usd(r.cost_usd)}` : ""}</span>
            {(r.gaps ?? []).map((g) => <span key={g}>Not covered: {g}</span>)}
          </span></li>
        ))}
      </ul>
    </section>
  );
}

function Checks({ data, go }: { data: Data; go: Go }) {
  if (!data.enabled) return <Empty title="Checks on changes are off"><p>Turn on <code>security.enabled</code> in factory.yaml to attack every change with the flaws found before.</p></Empty>;
  if (!data.checks.length) return <Empty title="No change has been checked yet"><p>Once a flaw is fixed, every later change to that repo is attacked with it again.</p></Empty>;
  return (
    <div className="card"><ul className="rows">
      {data.checks.map((c, i) => (
        <li key={i}><button className="rowline" onClick={() => go("runs", c.ticket)}>
          <Plate k={c.ticket} />
          <span className="main"><b>{c.op}</b><span>{c.kind === "own" ? "The flaw this ticket fixes" : "Fixed before"}: {OUTCOME[c.outcome] ?? c.outcome}{c.main_outcome ? `; on main, ${OUTCOME[c.main_outcome] ?? c.main_outcome}` : ""}. {ago(c.at)}</span></span>
          {c.verdict === "advice" || c.verdict === "infra" ? <span className="tag">{VERDICT[c.verdict]}</span> : <Result ok={c.verdict === "pass"}>{VERDICT[c.verdict] ?? c.verdict}</Result>}
        </button></li>
      ))}
    </ul></div>
  );
}

function Scoreboard({ b }: { b: Board }) {
  const total = b.checks.pass + b.checks.block + b.checks.advice + b.checks.infra;
  return (
    <div className="stack">
      <dl className="fig-stats">
        <Stat label="Planted flaws caught" value={b.drills ? <>{pct(b.detection_rate)}<small>of {count(b.drills, "drill")}</small></> : "–"} />
        <Stat label="Checks that stopped a change" value={total ? <>{b.checks.block}<small>of {count(total, "check")}</small></> : "–"} />
        <Stat label="Checks that could not run" value={total ? b.checks.infra : "–"} />
        <Stat label="Real flaws fixed" value={<>{b.real_flaws_fixed}{b.avg_days_to_fix !== null && <small>in {b.avg_days_to_fix} days on average</small>}</>} />
      </dl>
      <section className="card">
        <h2>Drills</h2>
        <p className="muted intro">A drill plants a known flaw in a throwaway copy and checks that the red team finds it.</p>
        <ul className="rows">{Object.entries(b.plants).map(([name, p]) => (
          <li key={name} className="rowline"><span className="main"><b>{name}</b><span>{p.drills ? `Caught ${p.caught} of ${p.drills}` : "Never drilled, so nobody knows if it would be caught"}</span></span></li>
        ))}</ul>
      </section>
      {Object.keys(b.sources).length > 0 && (
        <section className="card">
          <h2>False alarms</h2>
          <p className="muted intro">The share of decided findings a person dismissed.</p>
          <ul className="rows">{Object.entries(b.sources).map(([name, s]) => (
            <li key={name} className="rowline"><span className="main"><b>{NAMES[name] ?? name}</b><span>{count(s.found, "finding")}, {s.decided} decided</span></span><span className="faint">{pct(s.false_alarm_rate)}</span></li>
          ))}</ul>
        </section>
      )}
    </div>
  );
}
