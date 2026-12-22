import { useRef, useState } from "react";
import { ago, del, post, useLive } from "../api";
import type { Toast } from "../App";
import { useAuth } from "../auth";
import { Empty, Failed, Icon, More, PageHead, Skeleton, TabPanel, Tabs } from "../ui";

type Doc = { id: number; name: string; chars: number; chunks: number; embedder: string; masked: Record<string, number>; created_at: number; uploaded_by: string };
type Data = { enabled: boolean; embedder: string; stale: boolean; chunks: number; supported: string[]; max_mb: number; docs: Doc[] };
type Hit = { source: string; section: string; text: string; score: number };

const maskedText = (m: Record<string, number>) => Object.entries(m).map(([k, n]) => `${n} ${k.replace("_", " ")}`).join(", ");

/** base64 of a file's bytes, in slices so a few MB never overflows the argument limit of String.fromCharCode. */
async function b64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let s = "";
  for (let i = 0; i < bytes.length; i += 0x8000) s += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(s);
}

export function Knowledge({ version, toast }: { version?: string; toast: Toast }) {
  const { data, error, reload } = useLive<Data>("/api/knowledge", version);
  const { can } = useAuth();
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

  async function upload(files: FileList | File[]) {
    setBusy(true);
    const bad: string[] = [];
    let added = 0;
    for (const f of Array.from(files)) {
      try {
        const r = await post<{ duplicate: boolean }>("/api/knowledge", { name: f.name, content_b64: await b64(f) });
        if (!r.duplicate) added++;
        else bad.push(`${f.name}: already in the knowledge base`);
      } catch (e) {
        bad.push(`${f.name}: ${String(e).replace(/^Error: /, "")}`);
      }
    }
    setProblems(bad);
    setBusy(false);
    if (added) toast(`Added ${added} ${added === 1 ? "document" : "documents"} to the knowledge base`);
    reload();
  }

  async function run<T>(fn: () => Promise<T>, then: (r: T) => void) {
    try {
      then(await fn());
    } catch (e) {
      toast(String(e).replace(/^Error: /, ""), true);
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
      <PageHead title="Knowledge" sub="Documents the agents read as background to a ticket" />
      {data.stale && (
        <div className="notice" role="alert">
          <Icon name="hold" size={17} />
          <p>Some passages were read with another embedder than <code>{data.embedder}</code>, so search skips them.</p>
          {can.settings && <button className="btn small" onClick={() => run(() => post("/api/knowledge/reindex"), () => { toast("Re-embedded every passage"); reload(); })}>Re-embed all</button>}
        </div>
      )}
      <Tabs id="kn" label="Knowledge sections" value={tab} onChange={setTab} options={[{ id: "docs", label: "Documents", count: data.docs.length || undefined }, { id: "try", label: "Try it" }]} />
      <TabPanel id="kn" tab={tab}>
        {tab === "docs" ? (
          <div className="stack">
            {can.settings && drop}
            {problems.length > 0 && <ul className="problems" role="alert">{problems.map((p) => <li key={p} className="error">{p}</li>)}</ul>}
            {data.docs.length > 0 ? (
              <section className="card" aria-label="Documents">
                <ul className="rows">
                  {data.docs.map((d) => (
                    <li key={d.id} className="rowline">
                      <span className="main"><b>{d.name}</b><span title={`${d.chars.toLocaleString()} characters, added by ${d.uploaded_by}`}>{d.chunks} {d.chunks === 1 ? "passage" : "passages"}, added {ago(d.created_at)}{Object.keys(d.masked).length ? `. Masked ${maskedText(d.masked)}` : ""}</span></span>
                      {can.settings && <button className="btn small quiet-danger" aria-label={`Remove ${d.name}`}
                        onClick={() => run(() => del(`/api/knowledge/${d.id}`), () => { toast(`Removed ${d.name}`); reload(); })}>Remove</button>}
                    </li>
                  ))}
                </ul>
              </section>
            ) : !can.settings && <Empty title="No documents yet"><p>Without documents, agents get only the ticket.</p></Empty>}
            <More label="What happens to a file"><p className="muted intro">Names, emails, phone and card numbers are replaced with placeholders before anything is stored. The text is cut into passages, and the PM, TPM and Lead get the ones closest to a ticket.</p></More>
          </div>
        ) : (
          <div className="stack">
            <section className="card">
              <h2>What would the agents find?</h2>
              <form className="inline" onSubmit={(e) => { e.preventDefault(); run(() => post<{ hits: Hit[] }>("/api/knowledge/search", { query }), (r) => setHits(r.hits)); }}>
                <input type="text" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="How long do customers have to ask for a refund?" aria-label="Search query" />
                <button className="btn primary" disabled={!query.trim()}>Search</button>
              </form>
              {hits && (hits.length === 0 ? <p className="muted">Nothing close enough. The agents would get no background for this.</p> : (
                <ul className="rows">
                  {hits.map((h, i) => (
                    <li key={i} className="rowline"><span className="main"><b>{h.source}{h.section ? `, ${h.section}` : ""}</b><span>{h.text.length > 280 ? `${h.text.slice(0, 280)}…` : h.text}</span></span><span className="faint" title="How close, from 0 to 1">{h.score.toFixed(2)}</span></li>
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
    </>
  );
}
