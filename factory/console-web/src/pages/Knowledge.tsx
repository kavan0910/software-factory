import { useRef, useState } from "react";
import { ago, del, patch, post, put, say, useLive } from "../api";
import type { Toast } from "../App";
import { ConfirmDialog, type Ask } from "../confirm";
import { Empty, Failed, Icon, More, PageHead, Skeleton, TabPanel, Tabs } from "../ui";

type Doc = { id: number; name: string; project: string | null; shared: boolean; source: string; url: string; note: string; chars: number; chunks: number; embedder: string; masked: Record<string, number>; created_at: number; uploaded_by: string };
type Space = { connected: boolean; every_h: number; space: string | null; status?: "never" | "running" | "ok" | "partial" | "error"; detail?: string; synced_at?: number | null; counts?: Record<string, number> };
type Data = {
  enabled: boolean; embedder: string; stale: boolean; chunks: number; supported: string[]; max_mb: number; docs: Doc[];
  projects: { id: string; name: string }[]; project: string | null; unassigned: Doc[]; can: { manage: boolean; admin: boolean }; confluence: Space | null;
};
type Hit = { source: string; section: string; text: string; score: number; url?: string };

const maskedText = (m: Record<string, number>) => Object.entries(m).map(([k, n]) => `${n} ${k.replace("_", " ")}`).join(", ");

/** base64 of a file's bytes, in slices so a few MB never overflows the argument limit of String.fromCharCode. */
async function b64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

export function Knowledge({ version, toast }: { version?: string; toast: Toast }) {
  const [chosen, setChosen] = useState("");
  const { data, error, reload } = useLive<Data>(`/api/knowledge${chosen ? `?project=${encodeURIComponent(chosen)}` : ""}`, version);
  const [ask, setAsk] = useState<Ask | null>(null);
  const pick = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [over, setOver] = useState(false);
  const [problems, setProblems] = useState<string[]>([]);
  const [query, setQuery] = useState("");
  const [hits, setHits] = useState<Hit[] | null>(null);
  const [sample, setSample] = useState("");
  const [preview, setPreview] = useState<{ masked: string; counts: Record<string, number> } | null>(null);

  const [tab, setTab] = useState<"docs" | "try">("docs");

  if (error && !data) return <><PageHead title="Knowledge" /><Failed what="the knowledge base" error={error} retry={reload} /></>;
  if (!data) return <><PageHead title="Knowledge" /><div className="card" aria-busy="true"><Skeleton lines={6} /></div></>;

  const { can, project } = data; // the project on screen, which is what every action is about
  const projectName = data.projects.find((p) => p.id === project)?.name ?? "";
  if (!project) return <><PageHead title="Knowledge" /><Empty page title="You are not in a project yet"><p>Documents belong to projects. An admin adds you to one, and its documents then show up here.</p></Empty></>;

  async function upload(files: FileList | File[]) {
    setBusy(true);
    const bad: string[] = [];
    let added = 0;
    for (const f of Array.from(files)) {
      try {
        const r = await post<{ duplicate: boolean }>("/api/knowledge", { name: f.name, content_b64: await b64(f), project });
        if (!r.duplicate) added++;
        else bad.push(`${f.name}: already in ${projectName}`);
      } catch (e) {
        bad.push(`${f.name}: ${say(e)}`);
      }
    }
    setProblems(bad);
    setBusy(false);
    if (added) toast(`Added ${added} ${added === 1 ? "document" : "documents"} to ${projectName}`);
    reload();
  }

  async function run<T>(fn: () => Promise<T>, then: (r: T) => void) {
    try {
      then(await fn());
    } catch (e) {
      toast(say(e), true);
    }
  }

  const drop = (
    <div className={`dropzone${over ? " over" : ""}${data.docs.length ? "" : " big"}`}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }}
      onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); if (e.dataTransfer.files.length) upload(e.dataTransfer.files); }}>
      <p><b>{busy ? "Reading your files" : "Drop files here"}</b><span className="faint" title={data.supported.join(" ")}>PDF, Word, Markdown, CSV and more, up to {data.max_mb} MB each</span></p>
      <button className="btn primary" disabled={busy} onClick={() => pick.current?.click()}>Choose files</button>
      <input ref={pick} type="file" multiple hidden accept={data.supported.join(",")}
        onChange={(e) => { if (e.target.files?.length) upload(e.target.files); e.target.value = ""; }} />
    </div>
  );
  return (
    <>
      <PageHead title="Knowledge" sub={`Documents the agents read as background to ${data.projects.length > 1 ? "this project's tickets" : "a ticket"}`}>
        {data.projects.length > 1 && (
          <select aria-label="Project" value={project} onChange={(e) => { setChosen(e.target.value); setHits(null); setProblems([]); }}>
            {data.projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        )}
      </PageHead>
      {can.admin && data.unassigned.length > 0 && <Unassigned docs={data.unassigned} projects={data.projects} run={run} done={(m) => { toast(m); reload(); }} />}
      {data.stale && (
        <div className="notice" role="alert">
          <Icon name="hold" size={17} />
          <p>Some passages were read with another embedder than <code>{data.embedder}</code>, so search skips them.</p>
          {can.manage && <button className="btn small" onClick={() => run(() => post("/api/knowledge/reindex", { project }), () => { toast("Re-embedded every passage"); reload(); })}>Re-embed all</button>}
        </div>
      )}
      <Tabs id="kn" label="Knowledge sections" value={tab} onChange={setTab} options={[{ id: "docs", label: "Documents", count: data.docs.length || undefined }, { id: "try", label: "Try it" }]} />
      <TabPanel id="kn" tab={tab}>
        {tab === "docs" ? (
          <div className="stack">
            {can.manage && drop}
            {problems.length > 0 && <ul className="problems" role="alert">{problems.map((p) => <li key={p} className="error">{p}</li>)}</ul>}
            {data.docs.length > 0 ? (
              <section className="card" aria-label="Documents">
                <ul className="rows">
                  {data.docs.map((d) => (
                    <li key={d.id} className="rowline">
                      <span className="main">
                        <b>{d.url ? <a href={d.url} target="_blank" rel="noreferrer">{d.name}</a> : d.name}{d.shared && <> <span className="tag" title="Every project's agents and people get this document">Shared</span></>}</b>
                        <span title={`${d.chars.toLocaleString()} characters${d.uploaded_by ? `, added by ${d.uploaded_by}` : ""}`}>
                          {d.note ? `Nothing to search: ${d.note}` : `${d.chunks} ${d.chunks === 1 ? "passage" : "passages"}`}, {d.source === "confluence" ? "from Confluence, read" : "added"} {ago(d.created_at)}{Object.keys(d.masked).length ? `. Masked ${maskedText(d.masked)}` : ""}
                        </span>
                      </span>
                      {can.admin && data.projects.length > 1 && <button className="btn small ghost" aria-label={d.shared ? `Stop sharing ${d.name}` : `Share ${d.name} with every project`} onClick={() => setAsk({
                        title: d.shared ? "Stop sharing this document?" : "Share with every project?",
                        body: d.shared ? <><b>{d.name}</b> goes back to its own project only.</> : <>The agents and the people of all {data.projects.length} projects will see <b>{d.name}</b>.</>,
                        confirm: d.shared ? "Stop sharing" : "Share",
                        run: () => run(() => patch(`/api/knowledge/${d.id}`, { shared: !d.shared }), () => { toast(d.shared ? `${d.name} is no longer shared` : `Every project gets ${d.name}`); reload(); }),
                      })}>{d.shared ? "Stop sharing" : "Share"}</button>}
                      {can.manage && d.source === "upload" && (can.admin || !d.shared) && <button className="btn small quiet-danger" aria-label={`Remove ${d.name}`}
                        onClick={() => run(() => del(`/api/knowledge/${d.id}`), () => { toast(`Removed ${d.name}`); reload(); })}>Remove</button>}
                    </li>
                  ))}
                </ul>
              </section>
            ) : !can.manage && <Empty title="No documents yet"><p>Without documents, agents get only the ticket.</p></Empty>}
            {data.confluence && (data.confluence.space || can.admin) && <Confluence key={project} space={data.confluence} project={project} name={projectName} can={can} run={run} setAsk={setAsk} done={(m) => { toast(m); reload(); }} />}
            <More label="What happens to a file"><p className="muted intro">Names, emails, phone and card numbers are replaced with placeholders before anything is stored. The text is cut into passages, and the PM, TPM and Lead get the ones closest to a ticket of this project. Other projects never see them, unless an admin shares the document.</p></More>
          </div>
        ) : (
          <div className="stack">
            <section className="card">
              <h2>What would the agents find?</h2>
              <form className="inline" onSubmit={(e) => { e.preventDefault(); run(() => post<{ hits: Hit[] }>("/api/knowledge/search", { query, project }), (r) => setHits(r.hits)); }}>
                <input type="text" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="How long do customers have to ask for a refund?" aria-label="Search query" />
                <button className="btn primary" disabled={!query.trim()}>Search</button>
              </form>
              {hits && (hits.length === 0 ? <p className="muted">Nothing close enough. The agents would get no background for this.</p> : (
                <ul className="rows">
                  {hits.map((h, i) => (
                    <li key={i} className="rowline"><span className="main"><b>{h.url ? <a href={h.url} target="_blank" rel="noreferrer">{h.source}</a> : h.source}{h.section ? `, ${h.section}` : ""}</b><span>{h.text.length > 280 ? `${h.text.slice(0, 280)}…` : h.text}</span></span><span className="faint" title="How close, from 0 to 1">{h.score.toFixed(2)}</span></li>
                  ))}
                </ul>
              ))}
            </section>
            <section className="card">
              <h2>What does the model see?</h2>
              <form className="inline" onSubmit={(e) => { e.preventDefault(); run(() => post<{ masked: string; counts: Record<string, number> }>("/api/guardrails/preview", { text: sample }), setPreview); }}>
                <textarea value={sample} onChange={(e) => setSample(e.target.value)} rows={2} aria-label="Sample text" placeholder="Paste a ticket description with an email or a phone number" />
                <button className="btn" disabled={!sample.trim()}>Mask</button>
              </form>
              {preview && (
                <>
                  <pre className="block" tabIndex={0} aria-label="Masked text">{preview.masked}</pre>
                  <p className="faint">{Object.keys(preview.counts).length ? `Masked ${maskedText(preview.counts)}.` : "Nothing to mask."} Nothing typed here is stored.</p>
                </>
              )}
            </section>
          </div>
        )}
      </TabPanel>
      <ConfirmDialog ask={ask} onClose={() => setAsk(null)} />
    </>
  );
}

type Run = <T>(fn: () => Promise<T>, then: (r: T) => void) => Promise<void>;

/** Documents from before projects, or from a deleted one: nobody is served them until an admin says whose they are. */
function Unassigned({ docs, projects, run, done }: { docs: Doc[]; projects: Data["projects"]; run: Run; done: (m: string) => void }) {
  const [to, setTo] = useState<Record<number, string>>({});
  return (
    <section className="card" aria-labelledby="unassigned-h" style={{ marginBottom: 16 }}>
      <h2 id="unassigned-h">Which project are these for?<small>{docs.length}</small></h2>
      <p className="muted">No agent and no project member sees these documents until you choose.</p>
      <ul className="rows">
        {docs.map((d) => (
          <li key={d.id} className="rowline">
            <span className="main"><b>{d.name}</b><span>{d.chunks} {d.chunks === 1 ? "passage" : "passages"}, added {ago(d.created_at)}</span></span>
            <select aria-label={`Project for ${d.name}`} value={to[d.id] ?? ""} onChange={(e) => setTo({ ...to, [d.id]: e.target.value })}>
              <option value="">Choose a project</option>
              {projects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
            <button className="btn small" disabled={!to[d.id]} aria-label={`Assign ${d.name}`}
              onClick={() => run(() => patch(`/api/knowledge/${d.id}`, { project: to[d.id] }), () => done(`${d.name} belongs to ${projects.find((p) => p.id === to[d.id])?.name}`))}>Assign</button>
            <button className="btn small quiet-danger" aria-label={`Remove ${d.name}`} onClick={() => run(() => del(`/api/knowledge/${d.id}`), () => done(`Removed ${d.name}`))}>Remove</button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function Confluence({ space, project, name, can, run, setAsk, done }: { space: Space; project: string; name: string; can: Data["can"]; run: Run; setAsk: (a: Ask) => void; done: (m: string) => void }) {
  const [key, setKey] = useState("");
  const where = `/api/projects/${encodeURIComponent(project)}/confluence`;
  const link = (to: string, said: string) => run(() => put(where, { space: to }), () => { setKey(""); done(said); });
  const n = space.counts?.pages ?? 0;
  const now = !space.connected ? "Confluence is not connected, so these pages are not kept up to date"
    : space.status === "running" ? "Reading the pages now"
    : space.status === "never" ? "Not read yet"
    : space.status === "ok" ? `${n} ${n === 1 ? "page" : "pages"}, read ${ago(space.synced_at)}`
    : `The last sync did not finish: ${space.detail}${space.synced_at ? `. Last complete ${ago(space.synced_at)}` : ""}`;
  return (
    <section className="card" aria-labelledby="confluence-h">
      <h2 id="confluence-h">Confluence</h2>
      {space.space ? (
        <div className="rowline">
          <span className="main"><b>Space {space.space}</b><span role="status">{now}{space.connected && space.every_h ? `. Checked every ${space.every_h} h` : ""}</span></span>
          {can.manage && <button className="btn small" disabled={!space.connected || space.status === "running"} onClick={() => run(() => post(`${where}/sync`), () => done("Reading the space. New pages show up here when it is done"))}>Sync now</button>}
          {can.admin && <button className="btn small quiet-danger" onClick={() => setAsk({
            title: "Unlink this space?", body: <>Its pages leave <b>{name}</b> at once. Nothing changes in Confluence.</>, confirm: "Unlink", danger: true,
            run: () => link("", `Space ${space.space} is unlinked`),
          })}>Unlink</button>}
        </div>
      ) : !space.connected ? <p className="muted">Connect Confluence in <a href="#/settings">Settings</a>, then give this project a space.</p> : (
        <form className="inline" onSubmit={(e) => { e.preventDefault(); const k = key.trim(); setAsk({
          title: "Read this space?",
          body: <>Everyone in <b>{name}</b> will be able to see every page of <b>{k}</b> that the factory's Confluence account can read, even pages they can't open in Confluence.</>,
          confirm: "Link the space", run: () => link(k, `Space ${k} is linked`),
        }); }}>
          <input type="text" value={key} onChange={(e) => setKey(e.target.value)} placeholder="Space key, such as ENG" aria-label="Confluence space key" autoComplete="off" spellCheck={false} />
          <button className="btn" disabled={!key.trim()}>Link a space</button>
        </form>
      )}
    </section>
  );
}
