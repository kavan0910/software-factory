import { useId, useRef, useState } from "react";
import { del, post, put, useLive } from "../api";
import { Logo } from "../logos";
import { Dialog, Empty, Failed, Icon, Result, Skeleton, Switch } from "../ui";

type Field = { key: string; label: string; type: "text" | "url" | "secret" | "select" | "bool"; required: boolean; help: string; options: string[] | null; value: string | null; secret_hint: string | null };
type Item = { id: string; name: string; kind: string; enabled: boolean; configured: boolean; status: "unset" | "configured" | "ok" | "error"; docs: string; test_label: string | null; fields: Field[] };

const say = (e: unknown) => String(e).replace(/^Error: /, "");
const isOn = (v: string | null | undefined) => ["true", "1", "yes", "on"].includes(String(v ?? "").toLowerCase());
const Status = ({ s }: { s: Item["status"] }) => s === "ok" ? <Result ok>Working</Result> : s === "error" ? <Result ok={false}>Not working</Result> : <span className="faint">{s === "configured" ? "Saved" : "Not set up"}</span>;
const KIND: Record<string, string> = { tracker: "Where tickets come from", monitoring: "Where charters read errors", githost: "Where code and pull requests live", alerts: "Where the factory calls for you", chat: "Where the factory calls for you" };

/** One row per service; its form opens beside it. */
export function Integrations({ toast }: { toast: (m: string) => void }) {
  const { data, error, reload } = useLive<{ items: Item[] }>("/api/integrations", undefined);
  const [openId, setOpenId] = useState<string | null>(null);
  if (error && !data) return <Failed what="the integrations" error={error} retry={reload} />;
  if (!data) return <div className="card"><Skeleton lines={5} /></div>;
  if (!data.items.length) return <Empty title="No integrations"><p>This factory has nothing to connect yet.</p></Empty>;
  const item = data.items.find((x) => x.id === openId);
  return (
    <section className="card narrow" aria-label="Integrations">
      <ul className="rows">
        {data.items.map((it) => (
          <li key={it.id}>
            <button type="button" className="rowline" onClick={() => setOpenId(it.id)}>
              <Logo id={it.id} size={36} />
              <span className="main"><b>{it.name}</b><span>{KIND[it.kind] ?? it.kind}{it.configured && !it.enabled ? ", turned off" : ""}</span></span>
              <Status s={it.status} />
              <Icon name="next" size={17} />
            </button>
          </li>
        ))}
      </ul>
      <Drawer item={item} onClose={() => setOpenId(null)}>{(it) => <Form key={it.id} item={it} toast={toast} reload={reload} />}</Drawer>
    </section>
  );
}

function Drawer({ item, onClose, children }: { item?: Item; onClose: () => void; children: (it: Item) => React.ReactNode }) {
  const last = useRef<Item | undefined>(item);
  if (item) last.current = item;
  const it = item ?? last.current;
  return <Dialog kind="drawer" open={!!item} onClose={onClose} title={it?.name ?? ""} lede={it?.docs}>{it && children(it)}</Dialog>;
}

function Form({ item, toast, reload }: { item: Item; toast: (m: string) => void; reload: () => void }) {
  const uid = useId();
  const init = () => Object.fromEntries(item.fields.filter((f) => f.type !== "secret").map((f) => [f.key, f.value ?? ""]));
  const [values, setValues] = useState<Record<string, string>>(init);
  const [secrets, setSecrets] = useState<Record<string, string>>({});
  const [enabled, setEnabled] = useState(item.enabled);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [test, setTest] = useState<{ ok: boolean; detail: string } | null>(null);
  const [current, setCurrent] = useState(item);
  const [dirty, setDirty] = useState(false);

  const sync = (next: Item) => {
    setCurrent(next);
    setValues(Object.fromEntries(next.fields.filter((f) => f.type !== "secret").map((f) => [f.key, f.value ?? ""])));
    setSecrets({});
    setEnabled(next.enabled);
    setDirty(false);
  };
  const edit = (fn: () => void) => { fn(); setDirty(true); setTest(null); };

  async function work<T>(name: string, fn: () => Promise<T>, then: (r: T) => void) {
    setBusy(name);
    setProblem(null);
    try {
      then(await fn());
    } catch (e) {
      setProblem(say(e));
    } finally {
      setBusy(null);
    }
  }

  const save = (e: React.FormEvent) => {
    e.preventDefault();
    const sent = Object.fromEntries(Object.entries(secrets).filter(([, v]) => v.trim()));
    work("save", () => put<Item>(`/api/integrations/${item.id}`, { values, secrets: sent, enabled }), (n) => { sync(n); toast(`${item.name} saved`); reload(); });
  };

  return (
      <form onSubmit={save} className="form">
        <div className="setrow">
          <div className="grow"><h3>{enabled ? "Enabled" : "Turned off"}</h3><p className="faint">{enabled ? "The factory uses this connection." : "Saved settings are kept, but not used."}</p></div>
          <Switch checked={enabled} onChange={(on) => edit(() => setEnabled(on))} label={item.name + " enabled"} />
        </div>
        {current.fields.map((f) => {
          const id = `${uid}-${f.key}`;
          const help = f.help ? `${id}-help` : undefined;
          const hint = f.type === "secret" ? f.secret_hint : null;
          return (
            <div className="field" key={f.key}>
              {f.type === "bool" ? (
                <label className="row" >
                  <input type="checkbox" checked={isOn(values[f.key])} aria-describedby={help}
                    onChange={(e) => edit(() => setValues({ ...values, [f.key]: e.target.checked ? "true" : "false" }))} />
                  <span>{f.label}{f.required ? "" : <small> (optional)</small>}</span>
                </label>
              ) : (
                <>
                  <label htmlFor={id}><span>{f.label}{f.required ? "" : <small> (optional)</small>}</span></label>
                  {f.type === "select" ? (
                    <select id={id} value={values[f.key] ?? ""} aria-describedby={help} style={{ width: "100%" }}
                      onChange={(e) => edit(() => setValues({ ...values, [f.key]: e.target.value }))}>
                      {!f.required && <option value="">Not chosen</option>}
                      {(f.options ?? []).map((o) => <option key={o} value={o}>{o}</option>)}
                    </select>
                  ) : f.type === "secret" ? (
                    <>
                      {hint && (
                        <span className="row">
                          <Icon name="key" size={14} /><code>…{hint}</code> stored
                          <button type="button" className="btn small ghost" disabled={!!busy} aria-label={`Remove the stored ${f.label}`}
                            onClick={() => work(`rm-${f.key}`, () => del<Item>(`/api/integrations/${item.id}/secrets/${f.key}`), (n) => { sync(n); toast(`Removed the stored ${f.label}`); reload(); })}>Remove</button>
                        </span>
                      )}
                      <input id={id} type="password" value={secrets[f.key] ?? ""} aria-describedby={help} autoComplete="new-password" spellCheck={false}
                        placeholder={hint ? "Paste a new one to replace it" : ""}
                        onChange={(e) => edit(() => setSecrets({ ...secrets, [f.key]: e.target.value }))} />
                    </>
                  ) : (
                    <input id={id} type={f.type === "url" ? "url" : "text"} value={values[f.key] ?? ""} aria-describedby={help} autoComplete="off" spellCheck={false}
                      onChange={(e) => edit(() => setValues({ ...values, [f.key]: e.target.value }))} />
                  )}
                </>
              )}
              {f.help && <small id={help}>{f.help}</small>}
            </div>
          );
        })}
        <div className="row">
          <button className="btn primary" disabled={!!busy || !dirty}>{busy === "save" ? "Saving…" : "Save"}</button>
          <button type="button" className="btn" disabled={!!busy || dirty || !current.configured}
            title={dirty ? "Save first, then test" : !current.configured ? "Fill in the required fields first" : undefined}
            onClick={() => work("test", () => post<{ ok: boolean; detail: string }>(`/api/integrations/${item.id}/test`), (r) => { setTest(r); reload(); })}>
            {busy === "test" ? "Testing…" : item.test_label ?? "Test connection"}
          </button>
          {test && <span role="status" ><Result ok={test.ok}>{test.ok ? "Works" : "Failed"}</Result>{test.detail ? ` ${test.detail}` : ""}</span>}
        </div>
        {problem && <p role="alert" className="error">{problem}</p>}
      </form>
  );
}
