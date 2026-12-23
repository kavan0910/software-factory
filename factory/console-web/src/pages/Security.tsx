import { useEffect, useRef, useState } from "react";
import { ago, post, usd, useLive } from "../api";
import type { Go, Toast } from "../App";
import { Dialog, Empty, Failed, Icon, More, PageHead, Plate, Result, Skeleton, Stat, TabPanel, Tabs } from "../ui";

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
  why: string; fix: string; status: string; note: string; ticket: string | null; found_at: number; also: string[];
};
type Check = { ticket: string; op: string; kind: "own" | "standing" | "sibling" | "changed"; outcome: string; main_outcome: string | null; verdict: string; reason: string; at: number };
type Board = {
  plants: Record<string, { drills: number; caught: number }>; drills: number; detection_rate: number | null;
  sources: Record<string, { found: number; decided: number; false_alarm_rate: number | null }>;
  checks: { pass: number; block: number; advice: number; infra: number }; real_flaws_fixed: number; avg_days_to_fix: number | null;
  types: Record<string, { name: string; drills: number; caught: number; proven: number; fixed: number; avg_days_to_fix: number | null }>;
  cost: { spent_usd: number; flaws: number; per_flaw_usd: number | null };
};
type Data = {
  enabled: boolean; scan_every_h: number; scanning: boolean; scan_wanted: boolean; repos: Repo[]; attacks: Attack[];
  source: Source[]; checks: Check[]; scoreboard: Board; coverage: Coverage | null; can_act: string[];
};
type Op = { op: string; status: string; why: string; because: string; at: number };
type Coverage = { campaign: string; repo: string; status: string; started_at: number; ended_at: number | null; gaps: string[]; answered: number; ops: Op[] };
type Sent = { as: string; method: string; path: string; body: unknown; status: number; answer: string };
type Proof = { id: number; title: string; missing: string[]; runs: { op: string; outcome: string; reason: string; attack: Sent[]; control: Sent[] }[] };

const cap = (s: string) => s[0].toUpperCase() + s.slice(1);
const count = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;
const pct = (n: number | null) => (n === null ? "No data yet" : `${Math.round(n * 100)}%`);
const NAMES: Record<string, string> = { review: "Source review", gitleaks: "gitleaks", semgrep: "semgrep", trivy: "trivy", nuclei: "nuclei", zap: "ZAP" };
const RANK: Record<Severity, number> = { low: 0, medium: 1, high: 2, critical: 3 };
const VERDICT: Record<string, string> = { pass: "Attack refused", block: "Stopped the change", advice: "Advice only", infra: "Could not run" };
const OUTCOME: Record<string, string> = { reproduced: "still works", blocked: "blocked", inconclusive: "could not be checked" };

type Tab = "open" | "map" | "checks" | "score" | "ask";

export function Security({ version, go, toast }: { version?: string; go: Go; toast: Toast }) {
  const { data, error, reload } = useLive<Data>("/api/security", version);
  const [tab, setTab] = useState<Tab>("open");
  const live = data?.coverage?.status === "running";
  useEffect(() => {
    if (!live) return;
    const t = setInterval(reload, 2000);
    return () => clearInterval(t);
  }, [live, reload]);
  if (error && !data) return <><PageHead title="Security" /><Failed what="the security findings" error={error} retry={reload} /></>;
  if (data && !data.repos.length) return <><PageHead title="Security" /><Empty title="No repos to show"><p>This page lists open flaws in the repos of your projects. An admin can add you to a project.</p></Empty></>;
  if (!data) return <><PageHead title="Security" /><div className="card" aria-busy="true"><Skeleton lines={6} /></div></>;

  const attacks = data.attacks.filter((a) => !a.drill && a.status !== "fixed");
  const proven = attacks.filter((a) => a.proven), unproven = attacks.filter((a) => !a.proven);
  const open = proven.length + data.source.length;
  const acts = data.can_act.length > 0;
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
        {acts && <button className="btn primary" disabled={waiting} onClick={ask}>{data.scanning ? "Scanning" : data.scan_wanted ? "Scan asked for" : "Scan now"}</button>}
      </PageHead>
      <Tabs id="se" label="Security sections" value={tab} onChange={setTab} options={[
        { id: "open", label: "Findings", count: open || undefined }, { id: "map", label: "Attack map" },
        { id: "checks", label: "Checks on changes", count: data.checks.length || undefined }, { id: "score", label: "Scoreboard" }, ...(acts ? [{ id: "ask" as const, label: "Ask" }] : [])]} />
      <TabPanel id="se" tab={tab}>
        {tab === "open" && <Findings data={data} proven={proven} unproven={unproven} go={go} toast={toast} reload={reload} />}
        {tab === "map" && <AttackMap c={data.coverage} />}
        {tab === "ask" && <Ask onScan={ask} waiting={waiting} />}
        {tab === "checks" && <Checks data={data} go={go} />}
        {tab === "score" && <Scoreboard b={data.scoreboard} />}
      </TabPanel>
    </>
  );
}

function Findings({ data, proven, unproven, go, toast, reload }: { data: Data; proven: Attack[]; unproven: Attack[]; go: Go; toast: Toast; reload: () => void }) {
  const [dismissing, setDismissing] = useState<Source | null>(null);
  const [busy, setBusy] = useState(false);
  const [proof, setProof] = useState<number | null>(null);
  const [q, setQ] = useState(""), [level, setLevel] = useState("all"), [from, setFrom] = useState("all");
  const words = q.trim().toLowerCase();
  const fits = (severity: Severity, source: string, text: string) =>
    (level === "all" || RANK[severity] >= RANK[level as Severity]) && (from === "all" || source.split(" ").includes(from)) && text.toLowerCase().includes(words);
  const sources = [...new Set(data.source.flatMap((f) => [f.source, ...f.also]))].sort();
  const shown = data.source.filter((f) => fits(f.severity, [f.source, ...f.also].join(" "), `${f.title} ${f.file} ${f.cwe} ${f.repo}`));
  const pick = (rows: Attack[]) => rows.filter((a) => fits(a.severity, "attack", `${a.title} ${a.ops.join(" ")} ${a.cwe} ${a.repo}`));
  const provenShown = pick(proven), unprovenShown = pick(unproven);
  const total = proven.length + unproven.length + data.source.length, left = provenShown.length + unprovenShown.length + shown.length;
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
      <LastScan repos={data.repos} />
      {total > 3 && (
        <div className="finding-filters">
          <label className="find"><Icon name="search" size={17} /><input type="search" aria-label="Find a finding" placeholder="Find by title, file or CWE" value={q} onChange={(e) => setQ(e.target.value)} /></label>
          <select aria-label="Severity" value={level} onChange={(e) => setLevel(e.target.value)}>
            <option value="all">Every severity</option><option value="critical">Critical</option><option value="high">High and up</option><option value="medium">Medium and up</option>
          </select>
          <select aria-label="Found by" value={from} onChange={(e) => setFrom(e.target.value)}>
            <option value="all">Found by anything</option><option value="attack">Attack</option>{sources.map((s) => <option key={s} value={s}>{NAMES[s] ?? s}</option>)}
          </select>
          {left < total && <span className="faint" role="status">{left} of {total} shown</span>}
        </div>
      )}
      <Attacks title="Proven by attack" rows={provenShown} go={go} onProof={setProof} acts={data.can_act} />
      <Attacks title="Reported, not proven" rows={unprovenShown} go={go} onProof={setProof} acts={data.can_act} />
      {shown.length > 0 && (
        <section className="card">
          <h2>Found by scans and review</h2>
          <ul className="rows">
            {shown.map((f) => (
              <li key={f.id}><More label={<><span className={`tag sev-${f.severity}`}>{cap(f.severity)}</span><b className="grow cut">{cap(f.title)}</b><span className="faint cut">{f.source === "zap" || f.source === "nuclei" ? f.file : f.file.split("/").pop()}{f.line ? `:${f.line}` : ""}</span></>}>
                <p>{f.why}</p>
                {f.fix && <p><b>Fix:</b> {f.fix}</p>}
                <p className="faint"><code>{f.file}{f.line ? `:${f.line}` : ""}</code> in {f.repo}. {[f.source, ...f.also].map((x) => NAMES[x] ?? x).join(" and ")}{f.cwe ? `, ${f.cwe}` : ""}, found {ago(f.found_at)}{f.status === "unsure" ? ". The judge could not decide: a person should look." : ""}</p>
                {f.ticket ? <button className="btn small" onClick={() => go("runs", f.ticket!)}>Open {f.ticket}</button> : f.status !== "filed" && data.can_act.includes(f.repo) && (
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
      <ProofDialog id={proof} onClose={() => setProof(null)} />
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

function Attacks({ title, rows, go, onProof, acts }: { title: string; rows: Attack[]; go: Go; onProof: (id: number) => void; acts: string[] }) {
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
            <p className="finding-acts">
              {acts.includes(a.repo) && <button className="btn small" onClick={() => onProof(a.id)}>See the proof</button>}
              {a.ticket && <button className="btn small" onClick={() => go("runs", a.ticket!)}>Open {a.ticket}</button>}
            </p>
          </More></li>
        ))}
      </ul>
    </section>
  );
}

/** What was sent and what came back, the attack beside the same request made by someone who may. */
function ProofDialog({ id, onClose }: { id: number | null; onClose: () => void }) {
  const { data, error, reload } = useLive<Proof>(id === null ? null : `/api/security/proof/${id}`, undefined);
  const ready = data && data.id === id ? data : null;
  return (
    <Dialog open={id !== null} onClose={onClose} title="Proof" lede={ready?.title} kind="drawer">
      {error && !ready ? <Failed what="the proof" error={error} retry={reload} /> : !ready ? <Skeleton lines={6} /> : (
        <div className="stack proof">
          <p className="notice">This is a working attack. Keep it out of tickets, pull requests and chats.</p>
          {ready.runs.map((r) => (
            <section key={r.op}>
              <h3><code>{r.op}</code></h3>
              <p className="muted">{cap(OUTCOME[r.outcome] ?? r.outcome)}: {r.reason}</p>
              <Requests title="The attack" rows={r.attack} />
              <Requests title="The same, by someone who may" rows={r.control} />
            </section>
          ))}
          {ready.missing.length > 0 && <p className="muted">The requests for {ready.missing.join(", ")} are not in this finding's run folder. Runs are cleared after 90 days, and an operation found later is kept with its own campaign.</p>}
        </div>
      )}
    </Dialog>
  );
}

function Requests({ title, rows }: { title: string; rows: Sent[] }) {
  if (!rows.length) return null;
  return (
    <More label={<b>{title}, {count(rows.length, "request")}</b>} open={title === "The attack"}>
      <ol className="requests">
        {rows.map((s, i) => (
          <li key={i}>
            <p><span className="tag">{s.as}</span> <code>{s.method} {s.path}</code> <b className={s.status < 300 ? "went" : "refused"}>{s.status}</b></p>
            {s.body != null && <pre>{JSON.stringify(s.body, null, 2)}</pre>}
            {s.answer && <pre>{s.answer}</pre>}
          </li>
        ))}
      </ol>
    </More>
  );
}

const MAP: Record<string, { label: string; tone: string }> = {
  reproduced: { label: "Attack worked", tone: "bad" }, blocked: { label: "Attack refused", tone: "ok" },
  testing: { label: "Being attacked", tone: "now" }, queued: { label: "Waiting", tone: "none" },
  inconclusive: { label: "Could not tell", tone: "gap" }, skipped: { label: "No attack for it", tone: "gap" },
  "not-chosen": { label: "Not tried", tone: "gap" }, "out-of-scope": { label: "Not allowed by the rules", tone: "none" },
  undocumented: { label: "Not in the API description", tone: "gap" },
};
const MARK: Record<string, string> = { bad: "✕", ok: "✓", now: "●", gap: "?", none: "–" };

/** Every operation of the last campaign, by path. While one runs, the page asks again every two seconds. */
function AttackMap({ c }: { c: Coverage | null }) {
  const [at, setAt] = useState<string | null>(null);
  if (!c) return <Empty title="Nothing has been attacked yet"><p>Run <code>factory redteam run</code> to attack a throwaway copy. Every operation shows up here as it is tried.</p></Empty>;
  const paths = new Map<string, Op[]>();
  for (const o of c.ops) {
    const [, path] = o.op.split(" ", 2);
    paths.set(path, [...(paths.get(path) ?? []), o]);
  }
  const used = Object.keys(MAP).filter((s) => c.ops.some((o) => o.status === s));
  const sel = c.ops.find((o) => o.op === at);
  return (
    <div className="stack">
      <section className="card">
        <h2>{c.answered} of {count(c.ops.length, "operation")} answered</h2>
        <p className="muted intro">{c.status === "running" ? "Running now" : c.status === "failed" ? "The campaign failed" : `Attacked ${ago(c.started_at)}`}, on a throwaway copy of {c.repo}. Only a worked or refused attack is an answer.</p>
        <ul className="map-key">{used.map((s) => <li key={s}><Mark s={s} />{MAP[s].label} ({c.ops.filter((o) => o.status === s).length})</li>)}</ul>
        <ul className="map">
          {[...paths].map(([path, ops]) => (
            <li key={path}><code>{path}</code>
              <span>{ops.map((o) => (
                <button key={o.op} aria-pressed={at === o.op} aria-label={`${o.op}: ${MAP[o.status]?.label ?? o.status}`} onClick={() => setAt(at === o.op ? null : o.op)}>
                  <Mark s={o.status} />{o.op.split(" ")[0]}
                </button>
              ))}</span>
              {sel && ops.includes(sel) && <p>{MAP[sel.status]?.label ?? sel.status}{sel.why ? `: ${sel.why}` : ""}.{sel.because ? ` Tried first because its file has an open finding: ${sel.because}.` : ""}</p>}
            </li>
          ))}
        </ul>
        {c.gaps.map((g) => <p key={g} className="muted">Not covered: {g}</p>)}
      </section>
    </div>
  );
}

const Mark = ({ s }: { s: string }) => <i className={`mark ${MAP[s]?.tone ?? "none"}`} aria-hidden="true">{MARK[MAP[s]?.tone ?? "none"]}</i>;

type Turn = { who: "you" | "assistant"; text: string; scan?: boolean; scripted?: boolean };

function Ask({ onScan, waiting }: { onScan: () => void; waiting: boolean }) {
  const [turns, setTurns] = useState<Turn[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [q, setQ] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const send = async (question: string) => {
    if (question.trim().length < 3 || busy) return;
    const history = turns.slice(-6).map(({ who, text }) => ({ who, text }));
    setTurns((t) => [...t, { who: "you", text: question }]);
    setQ("");
    setError("");
    setBusy(true);
    try {
      const r = await post<{ answer: string; suggest_scan: boolean; scripted: boolean }>("/api/security/ask", { question, history });
      setTurns((t) => [...t, { who: "assistant", text: r.answer, scan: r.suggest_scan, scripted: r.scripted }]);
    } catch (e) {
      setError(String(e).replace(/^Error: /, ""));
      setTurns((t) => t.slice(0, -1));
      setQ(question);
    }
    setBusy(false);
    requestAnimationFrame(() => end.current?.scrollIntoView({ block: "nearest" }));
  };
  return (
    <section className="card ask">
      <h2>Ask about your repos' security</h2>
      <p className="muted intro">Answers come from the findings, scans and checks on this page. It can suggest a scan; you start it.</p>
      {!turns.length && <p className="finding-acts">{["What should I fix first?", "What has not been tested?", "Did any change bring a flaw back?"].map((s) => <button key={s} className="btn small" onClick={() => send(s)}>{s}</button>)}</p>}
      <div className="turns" role="log" aria-live="polite">
        {turns.map((t, i) => (
          <div key={i} className={t.who}><b className="sr">{t.who === "you" ? "You" : "Assistant"}</b><p>{t.text}</p>
            {t.scripted && <p className="faint">Written by the scripted model. Add your own API key in Settings for real answers.</p>}
            {t.scan && <button className="btn small" disabled={waiting} onClick={onScan}>{waiting ? "Scan asked for" : "Scan now"}</button>}
          </div>
        ))}
        {busy && <p className="faint">Reading the findings…</p>}
        <div ref={end} />
      </div>
      {error && <p className="error" role="alert">{error}</p>}
      <form onSubmit={(e) => { e.preventDefault(); send(q); }}>
        <input aria-label="Your question" placeholder="Ask a question" value={q} maxLength={1000} onChange={(e) => setQ(e.target.value)} />
        <button className="btn primary" disabled={busy || q.trim().length < 3}>Ask</button>
      </form>
    </section>
  );
}

/** What was looked at, and first of all what was not: an empty list below means little without it. */
function LastScan({ repos }: { repos: Repo[] }) {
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
  if (!data.checks.length) return <Empty title="No change has been checked yet"><p>A change that can reach a route is attacked before anyone reviews it, and so is every later change once a flaw is fixed.</p></Empty>;
  return (
    <div className="card"><ul className="rows">
      {data.checks.map((c, i) => (
        <li key={i}><button className="rowline" onClick={() => go("runs", c.ticket)}>
          <Plate k={c.ticket} />
          <span className="main"><b>{c.op}</b><span>{c.kind === "own" ? "The flaw this ticket fixes" : c.kind === "sibling" ? "A route like the one it fixes" : c.kind === "changed" ? "A route this change can reach" : "Fixed before"}: {OUTCOME[c.outcome] ?? c.outcome}{c.main_outcome ? `; on main, ${OUTCOME[c.main_outcome] ?? c.main_outcome}` : ""}. {ago(c.at)}</span></span>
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
        <Stat label="Cost per confirmed flaw" value={b.cost.per_flaw_usd !== null ? <>{usd(b.cost.per_flaw_usd)}<small>{usd(b.cost.spent_usd)} on models</small></> : "–"} />
      </dl>
      {Object.keys(b.types).length > 0 && (
        <section className="card">
          <h2>By kind of flaw</h2>
          <ul className="rows">{Object.entries(b.types).map(([cwe, t]) => (
            <li key={cwe} className="rowline"><span className="main"><b>{t.name}</b><span>{t.drills ? `Caught in ${t.caught} of ${count(t.drills, "drill")}` : "Never drilled"}. {t.proven ? `${count(t.proven, "real flaw")} proven, ${t.fixed} fixed${t.avg_days_to_fix !== null ? ` in ${t.avg_days_to_fix} days on average` : ""}` : "No real flaw proven"}.</span></span>{t.name !== cwe && <span className="faint">{cwe}</span>}</li>
          ))}</ul>
        </section>
      )}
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
