import { useState } from "react";
import { ago, post, say, useLive } from "../api";
import type { Toast } from "../App";
import { useAuth } from "../auth";
import { Dialog, Empty, Failed, More, PageHead, Skeleton, TabPanel, Tabs } from "../ui";

type Source = "detected" | "declared";
type Component = {
  repo: string; sha: string | null; scanned_at: number | null; error: string; purpose: string; owner: string; kind: string;
  sources: Record<string, Source>; depends_on: { name: string; source: Source }[];
  routes: { op: string; file: string; line: number; exact: boolean; source: Source }[];
};
type Use = { caller: string; file: string; line: number; provider: string; op: string; source: Source; sha: string | null };
type Unmatched = { caller: string; op: string; host: string; file: string; line: number };
type Map = { enabled: boolean; components: Component[]; uses: Use[]; unmatched: Unmatched[]; not_known: string[] };
type Decision = {
  id: number; repo: string | null; title: string; context: string; status: "proposed" | "active" | "superseded" | "retired";
  temporary: boolean; target: string; review_by: string | null; review_when: string; paths: string[]; supersedes: number | null;
  proposed_by: string; decided_by: string | null; decided_at: number | null; proposed_at: number; closed_why: string; overdue: boolean;
};

const at = (file: string, line: number) => (line ? `${file}:${line}` : file);

/** What a project's repos serve and who calls whom, and what the team decided about the code. */
export function System({ version, toast }: { version?: string; toast: Toast }) {
  const { projects } = useAuth();
  const [picked, setPicked] = useState<string | null>(null);
  const [tab, setTab] = useState<"map" | "decisions">("map");
  const project = projects.find((p) => p.id === picked) ?? projects[0];
  if (!project) return <><PageHead title="System" /><Empty title="No projects to show"><p>This page shows how the repos of your projects fit together. An admin can add you to a project.</p></Empty></>;
  return (
    <>
      <PageHead title="System" sub="How the repos fit together, and what the team decided about them">
        {projects.length > 1 && (
          <select aria-label="Project" value={project.id} onChange={(e) => setPicked(e.target.value)}>
            {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        )}
      </PageHead>
      <Tabs id="sy" label="System sections" value={tab} onChange={setTab} options={[{ id: "map", label: "Map" }, { id: "decisions", label: "Decisions" }]} />
      <TabPanel id="sy" tab={tab}>
        {tab === "map"
          ? <MapView key={project.id} project={project.id} mayAsk={project.role === "manager" || project.role === "operator"} version={version} toast={toast} />
          : <Decisions key={project.id} project={project.id} role={project.role ?? "viewer"} version={version} toast={toast} />}
      </TabPanel>
    </>
  );
}

function MapView({ project, mayAsk, version, toast }: { project: string; mayAsk: boolean; version?: string; toast: Toast }) {
  const url = `/api/projects/${encodeURIComponent(project)}/system`;
  const { data, error, reload } = useLive<Map>(url, version);
  if (error && !data) return <Failed what="the system map" error={error} retry={reload} />;
  if (!data) return <div className="card" aria-busy="true"><Skeleton lines={6} /></div>;
  const between = data.uses.filter((u) => u.caller !== u.provider), inside = data.uses.length - between.length;
  const refresh = () => post(`${url}/refresh`, {}).then(() => toast("The runner reads the default branches on its next turn"), (e) => toast(say(e), true));
  return (
    <div className="stack">
      <section className="card" aria-labelledby="sy-parts">
        <div className="row spread">
          <h2 id="sy-parts">Components</h2>
          {mayAsk && data.enabled && <button className="btn small" onClick={refresh}>Read again</button>}
        </div>
        {!data.enabled && <p className="muted">The system map is switched off in factory.yaml.</p>}
        {data.enabled && !data.components.length && <p className="muted">No repo has been read yet. The runner reads each default branch by itself; it runs nothing in a repo.</p>}
        <ul className="rows">
          {data.components.map((c) => (
            <li key={c.repo}>
              <More label={<><b>{c.repo}</b><span className="grow faint">{[c.kind, `${c.routes.length} ${c.routes.length === 1 ? "route" : "routes"}`].filter(Boolean).join(", ")}</span><span className="faint">{c.error ? "Can't read it now" : c.scanned_at ? `read ${ago(c.scanned_at)}` : ""}</span></>}>
                {c.error && <p className="error">{c.error}</p>}
                <p>{c.purpose || "Nobody wrote down what it is for."} {c.purpose && <span className="faint">({c.sources.purpose})</span>}</p>
                <p className="muted">
                  Owner: {c.owner ? <>{c.owner} ({c.sources.owner})</> : "not known"}. Commit <code>{c.sha?.slice(0, 12) ?? "none"}</code>.
                  {c.depends_on.length > 0 && <> Depends on {c.depends_on.map((d) => `${d.name} (${d.source})`).join(", ")}.</>}
                </p>
                {c.routes.length > 0 && (
                  <div className="table-wrap" tabIndex={0} role="region" aria-label={`Routes of ${c.repo}`}>
                    <table className="stacked">
                      <thead><tr><th scope="col">Route</th><th scope="col">Where</th><th scope="col">How it is known</th></tr></thead>
                      <tbody>{c.routes.map((r) => (
                        <tr key={r.op}>
                          <td data-label="Route"><code>{r.op}</code></td><td data-label="Where">{at(r.file, r.line)}</td>
                          <td data-label="Known">{r.source}{r.exact ? "" : ", the address is a guess"}</td>
                        </tr>
                      ))}</tbody>
                    </table>
                  </div>
                )}
              </More>
            </li>
          ))}
        </ul>
      </section>
      {data.components.length > 0 && (
        <section className="card" aria-labelledby="sy-uses">
          <h2 id="sy-uses">Who calls whom</h2>
          {between.length === 0 ? <p className="muted">No call from one repo to another was found.</p> : (
            <div className="table-wrap" tabIndex={0} role="region" aria-labelledby="sy-uses">
              <table className="stacked">
                <thead><tr><th scope="col">Caller</th><th scope="col">Calls</th><th scope="col">Route</th><th scope="col">Where</th><th scope="col">How it is known</th></tr></thead>
                <tbody>{between.map((u, i) => (
                  <tr key={i}>
                    <td data-label="Caller">{u.caller}</td><td data-label="Calls">{u.provider}</td><td data-label="Route"><code>{u.op}</code></td>
                    <td data-label="Where">{u.file ? at(u.file, u.line) : <span className="faint">not shown</span>}</td><td data-label="Known">{u.source}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
          )}
          {inside > 0 && <p className="muted">{inside} more {inside === 1 ? "call stays" : "calls stay"} inside one repo.</p>}
          {data.unmatched.length > 0 && (
            <More label={`${data.unmatched.length} ${data.unmatched.length === 1 ? "call reaches" : "calls reach"} no route the factory knows`}>
              <ul className="rows">{data.unmatched.map((u, i) => <li key={i} className="rowline"><span className="main"><b><code>{u.op}</code>{u.host && ` on ${u.host}`}</b><span>{u.caller}, {at(u.file, u.line)}</span></span></li>)}</ul>
            </More>
          )}
          {data.not_known.length > 0 && (
            <More label="What this map leaves out">
              <ul>{data.not_known.map((x) => <li key={x} className="muted">{x}</li>)}</ul>
            </More>
          )}
        </section>
      )}
    </div>
  );
}

const WORD: Record<Decision["status"], string> = { proposed: "Waiting for a person", active: "Active", superseded: "Superseded", retired: "Retired" };

function Decisions({ project, role, version, toast }: { project: string; role: string; version?: string; toast: Toast }) {
  const url = `/api/projects/${encodeURIComponent(project)}/decisions`;
  const { data, error, reload } = useLive<Decision[]>(url, version);
  const [adding, setAdding] = useState(false);
  const [ending, setEnding] = useState<Decision | null>(null);
  if (error && !data) return <Failed what="the decisions" error={error} retry={reload} />;
  if (!data) return <div className="card" aria-busy="true"><Skeleton lines={5} /></div>;
  const manager = role === "manager", mayAdd = role !== "viewer";
  const act = (path: string, body: object, done: string) => post(`${url}/${path}`, body).then(() => { toast(done); reload(); });
  const open = data.filter((d) => d.status === "active" || d.status === "proposed"), closed = data.filter((d) => !open.includes(d));
  const row = (d: Decision) => (
    <li key={d.id} className="rowline">
      <span className="main">
        <b>{d.id}. {d.title}</b>
        <span>{WORD[d.status]}{d.temporary ? ", temporary" : ""}{d.overdue ? `, review overdue since ${d.review_by}` : d.review_by ? `, review on ${d.review_by}` : ""}{d.review_when ? `, until ${d.review_when}` : ""}. {d.repo ?? "Every repo"}{d.paths.length ? `: ${d.paths.join(", ")}` : ""}.</span>
        <span>Today: {d.context}</span>
        {d.target && <span>Goal: {d.target}</span>}
        {d.supersedes && <span>Replaces decision {d.supersedes}.</span>}
        <span>Proposed by {d.proposed_by}{d.decided_by ? `, made active by ${d.decided_by} ${ago(d.decided_at)}` : ` ${ago(d.proposed_at)}`}.{d.closed_why ? ` Ended: ${d.closed_why}.` : ""}</span>
      </span>
      {manager && d.status === "proposed" && <button className="btn small" aria-label={`Make decision ${d.id} active`} onClick={() => act(`${d.id}/activate`, {}, `Decision ${d.id} is active`).catch((e) => toast(say(e), true))}>Make active</button>}
      {manager && (d.status === "proposed" || d.status === "active") && <button className="btn small quiet-danger" aria-label={d.status === "active" ? `Retire decision ${d.id}` : `Turn down decision ${d.id}`} onClick={() => setEnding(d)}>{d.status === "active" ? "Retire" : "Turn down"}</button>}
    </li>
  );
  return (
    <div className="stack">
      <section className="card" aria-labelledby="sy-dec">
        <div className="row spread">
          <h2 id="sy-dec">Decisions</h2>
          {mayAdd && <button className="btn small" onClick={() => setAdding(true)}>Add a decision</button>}
        </div>
        {open.length ? <ul className="rows">{open.map(row)}</ul> : <p className="muted">None yet. Write down a design that is only temporary, and the factory asks a person before it builds on it.</p>}
        {closed.length > 0 && <More label={`${closed.length} that no longer ${closed.length === 1 ? "holds" : "hold"}`}><ul className="rows">{closed.map(row)}</ul></More>}
      </section>
      <AddDecision open={adding} active={data.filter((d) => d.status === "active")} onClose={() => setAdding(false)}
        save={(body) => post(url, body).then(() => { toast(manager ? "Added. Make it active when it should hold" : "Added. A project manager can make it active"); reload(); })} />
      <EndDecision d={ending} onClose={() => setEnding(null)} save={(d, why) => act(`${d.id}/retire`, { why }, `Decision ${d.id} is retired`)} />
    </div>
  );
}

function useSave(onClose: () => void) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const close = () => { setError(null); onClose(); };
  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try { await work(); close(); } catch (e) { setError(say(e)); } finally { setBusy(false); }
  };
  return { busy, error, close, run };
}

function AddDecision({ open, active, onClose, save }: { open: boolean; active: Decision[]; onClose: () => void; save: (body: object) => Promise<unknown> }) {
  const { busy, error, close, run } = useSave(onClose);
  const [temporary, setTemporary] = useState(true);
  return (
    <Dialog open={open} onClose={close} busy={busy} title="Add a decision" lede="It changes nothing until a project manager makes it active.">
      <form className="form" onSubmit={(e) => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget), text = (k: string) => String(fd.get(k) ?? "").trim();
        run(() => save({
          title: text("title"), context: text("context"), repo: text("repo"), temporary, paths: text("paths").split("\n").map((p) => p.trim()).filter(Boolean),
          supersedes: Number(text("supersedes")) || null,
          ...(temporary ? { target: text("target"), review_by: text("review_by"), review_when: text("review_when") } : {}),
        }));
      }}>
        <label className="field"><span>Title</span><input type="text" name="title" required maxLength={160} data-autofocus /></label>
        <label className="field"><span>What the code does today, and why</span><textarea name="context" rows={3} required maxLength={1500} /></label>
        <label className="row"><input type="checkbox" checked={temporary} onChange={(e) => setTemporary(e.target.checked)} /><span>This is temporary</span></label>
        {temporary && (
          <>
            <label className="field"><span>The goal: what should replace it</span><textarea name="target" rows={2} required maxLength={1000} /></label>
            <label className="field"><span>Look at it again on <small>(a date, a condition or both)</small></span><input type="date" name="review_by" /></label>
            <label className="field"><span>Or when</span><input type="text" name="review_when" maxLength={300} placeholder="the new store is live" /></label>
          </>
        )}
        <label className="field"><span>Repo <small>(empty: every repo of the project)</small></span><input type="text" name="repo" autoComplete="off" spellCheck={false} /></label>
        <label className="field"><span>Paths it covers <small>(one per line; empty: the whole repo)</small></span><textarea name="paths" rows={2} className="mono" placeholder="src/auth/**" spellCheck={false} /></label>
        {active.length > 0 && (
          <label className="field"><span>Replaces <small>(optional)</small></span>
            <select name="supersedes" defaultValue=""><option value="">Nothing</option>{active.map((d) => <option key={d.id} value={d.id}>{d.id}. {d.title}</option>)}</select>
          </label>
        )}
        {error && <p className="error" role="alert">{error}</p>}
        <div className="row end"><button type="submit" className="btn primary" disabled={busy}>{busy ? "Saving…" : "Add decision"}</button></div>
      </form>
    </Dialog>
  );
}

function EndDecision({ d, onClose, save }: { d: Decision | null; onClose: () => void; save: (d: Decision, why: string) => Promise<unknown> }) {
  const { busy, error, close, run } = useSave(onClose);
  return (
    <Dialog open={!!d} onClose={close} busy={busy} title={d?.status === "active" ? "Retire this decision?" : "Turn down this proposal?"} lede={d ? `${d.id}. ${d.title}` : ""}>
      <form className="form" onSubmit={(e) => { e.preventDefault(); const why = String(new FormData(e.currentTarget).get("why") ?? ""); if (d) run(() => save(d, why)); }}>
        <label className="field"><span>Why <small>(optional)</small></span><input type="text" name="why" maxLength={300} data-autofocus /></label>
        {error && <p className="error" role="alert">{error}</p>}
        <div className="row end"><button type="submit" className="btn primary" disabled={busy}>{busy ? "Saving…" : d?.status === "active" ? "Retire" : "Turn down"}</button></div>
      </form>
    </Dialog>
  );
}
