import { useRef, useState } from "react";
import { ago, del, post, useLive } from "../api";
import { useAuth } from "../auth";
import { Icon, Skeleton } from "../ui";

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

export function Knowledge({ version, toast }: { version?: string; toast: (m: string) => void }) {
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

  if (error) return <div className="empty" role="alert"><h2>The console can't read the knowledge base</h2><p>{error}</p></div>;
  if (!data) return <div className="card"><Skeleton lines={6} /></div>;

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
      toast(String(e).replace(/^Error: /, ""));
    }
  }

  return (
    <>
      <section className="head">
        <div>
          <p className="page">Knowledge</p>
          <h1>{data.docs.length === 0 ? "No documents yet" : `${data.docs.length} ${data.docs.length === 1 ? "document" : "documents"}, ${data.chunks} passages`}</h1>
          <p className="lede">
            Upload product docs, glossaries and past decisions. Each is stripped of personal data, cut into passages, embedded and stored,
            and the PM, TPM and Lead are given the passages closest to a ticket as background.
          </p>
        </div>
      </section>
      {data.stale && (
        <p className="note" role="alert">
          Some passages were embedded with another embedder than <code>{data.embedder}</code>, so search skips them.{" "}
          {can.settings && <button className="btn small" onClick={() => run(() => post("/api/knowledge/reindex"), () => { toast("Re-embedded every passage"); reload(); })}>Re-embed all</button>}
        </p>
      )}
      <div className="grid">
        {can.settings && <section className="card span-12">
          <h2>Upload<small>{data.supported.join(" ")}; up to {data.max_mb} MB each</small></h2>
          <div
            className={`dropzone${over ? " over" : ""}`}
            onDragOver={(e) => { e.preventDefault(); setOver(true); }}
            onDragLeave={() => setOver(false)}
            onDrop={(e) => { e.preventDefault(); setOver(false); if (e.dataTransfer.files.length) upload(e.dataTransfer.files); }}
          >
            <Icon name="doc" size={20} />
            <span>{busy ? "Reading and embedding…" : "Drop files here, or"}</span>
            <button className="btn small" disabled={busy} onClick={() => pick.current?.click()}>Choose files</button>
            <input ref={pick} type="file" multiple hidden accept={data.supported.join(",")}
              onChange={(e) => { if (e.target.files?.length) upload(e.target.files); e.target.value = ""; }} />
          </div>
          {problems.length > 0 && <ul className="feed wide" role="alert">{problems.map((p) => <li key={p}><span>{p}</span></li>)}</ul>}
          <p className="note">Names, emails, phone numbers, card numbers and the like are replaced with placeholders before the text is stored, so retrieval never returns them.</p>
        </section>}

        <section className="card span-12">
          <h2>Documents<small>{data.embedder}</small></h2>
          {data.docs.length === 0 ? <p className="muted" style={{ margin: 0 }}>Nothing uploaded. Without documents, agents get only the ticket.</p> : (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Document</th><th className="num">Passages</th><th className="num">Characters</th><th>Masked</th><th>Added</th>{can.settings && <th />}</tr></thead>
                <tbody>
                  {data.docs.map((d) => (
                    <tr key={d.id}>
                      <td>{d.name}</td>
                      <td className="num">{d.chunks}</td>
                      <td className="num">{d.chars.toLocaleString()}</td>
                      <td>{Object.keys(d.masked).length ? <span className="chip quiet">{maskedText(d.masked)}</span> : <span className="faint">none found</span>}</td>
                      <td>{ago(d.created_at)}</td>
                      {can.settings && <td><button className="btn small" aria-label={`Remove ${d.name}`}
                        onClick={() => run(() => del(`/api/knowledge/${d.id}`), () => { toast(`Removed ${d.name}`); reload(); })}>Remove</button></td>}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        <section className="card span-6">
          <h2>Try a search<small>what an agent would be given</small></h2>
          <form className="row" onSubmit={(e) => { e.preventDefault(); run(() => post<{ hits: Hit[] }>("/api/knowledge/search", { query }), (r) => setHits(r.hits)); }}>
            <input type="text" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="e.g. how long do customers have to ask for a refund?" aria-label="Search query" style={{ flex: 1 }} />
            <button className="btn small primary" disabled={!query.trim()}>Search</button>
          </form>
          {hits && (hits.length === 0 ? <p className="muted">Nothing close enough. The agents would get no background for this.</p> : (
            <ul className="feed wide">
              {hits.map((h, i) => (
                <li key={i}><span className="t">{h.score.toFixed(2)}</span>
                  <span><b>{h.source}</b>{h.section ? ` > ${h.section}` : ""}<span className="why">{h.text.length > 280 ? `${h.text.slice(0, 280)}…` : h.text}</span></span></li>
              ))}
            </ul>
          ))}
        </section>

        <section className="card span-6">
          <h2>Try the guardrail<small>what a model would see</small></h2>
          <form onSubmit={(e) => { e.preventDefault(); run(() => post<{ masked: string; counts: Record<string, number> }>("/api/guardrails/preview", { text: sample }), setPreview); }}>
            <textarea value={sample} onChange={(e) => setSample(e.target.value)} rows={3} aria-label="Sample text" placeholder="Paste a ticket description with an email, a phone number…" style={{ width: "100%" }} />
            <button className="btn small primary" disabled={!sample.trim()} style={{ marginTop: 8 }}>Mask</button>
          </form>
          {preview && (
            <>
              <pre className="mono" style={{ whiteSpace: "pre-wrap" }}>{preview.masked}</pre>
              <p className="note">{Object.keys(preview.counts).length ? `Masked: ${maskedText(preview.counts)}` : "Nothing to mask."} Nothing typed here is stored.</p>
            </>
          )}
        </section>
      </div>
    </>
  );
}
