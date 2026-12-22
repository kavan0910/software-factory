import { useId, useState } from "react";
import { del, post, put, useLive } from "../api";
import { Logo } from "../logos";
import { Icon, Skeleton, Switch } from "../ui";

type Field = { key: string; label: string; type: "text" | "url" | "secret" | "select" | "bool"; required: boolean; help: string; options: string[] | null; value: string | null; secret_hint: string | null };
type Item = { id: string; name: string; kind: string; enabled: boolean; configured: boolean; status: "unset" | "configured" | "ok" | "error"; docs: string; test_label: string | null; fields: Field[] };

const say = (e: unknown) => String(e).replace(/^Error: /, "");
const isOn = (v: string | null | undefined) => ["true", "1", "yes", "on"].includes(String(v ?? "").toLowerCase());
const STATUS: Record<Item["status"], [string, string]> = { unset: ["quiet", "Not set up"], configured: ["line", "Saved"], ok: ["pass", "Working"], error: ["fail", "Not working"] };

export function Integrations({ toast }: { toast: (m: string) => void }) {
  const { data, error, reload } = useLive<{ items: Item[] }>("/api/integrations", undefined);
  if (error) return <div className="empty" role="alert"><h2>The console can't read the integrations</h2><p>{error}</p></div>;
  if (!data) return <div className="card"><Skeleton lines={5} /></div>;
  if (!data.items.length) return <div className="empty"><h2>No integrations</h2><p>This factory has nothing to connect yet.</p></div>;
  return <div className="integ-grid">{data.items.map((it) => <Card key={it.id} item={it} toast={toast} reload={reload} />)}</div>;
}

function Card({ item, toast, reload }: { item: Item; toast: (m: string) => void; reload: () => void }) {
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
  const [chip, label] = STATUS[current.status];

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
    <section className="card integ" aria-labelledby={`${uid}-h`}>
      <header className="integ-head">
        <Logo id={item.id} size={44} />
        <div>
          <h2 id={`${uid}-h`}>{item.name}</h2>
          <span className="faint">{item.kind}</span>
        </div>
        <span className={`chip ${chip}`} style={{ marginLeft: "auto" }}>{label}</span>
      </header>
      {item.docs && <p className="faint integ-docs">{item.docs}</p>}
      <form onSubmit={save} className="integ-form">
        <div className="integ-on">
          <span><b>{enabled ? "Enabled" : "Turned off"}</b><small className="faint">{enabled ? "The factory uses this connection." : "Saved settings are kept, but not used."}</small></span>
          <Switch checked={enabled} onChange={(on) => edit(() => setEnabled(on))} label={item.name + " enabled"} />
        </div>
        {current.fields.map((f) => {
          const id = `${uid}-${f.key}`;
          const help = f.help ? `${id}-help` : undefined;
          const hint = f.type === "secret" ? f.secret_hint : null;
          return (
            <div className="af" key={f.key}>
              {f.type === "bool" ? (
                <label className="row" style={{ gap: 10, alignItems: "center" }}>
                  <input type="checkbox" checked={isOn(values[f.key])} aria-describedby={help}
                    onChange={(e) => edit(() => setValues({ ...values, [f.key]: e.target.checked ? "true" : "false" }))} />
                  <span>{f.label}{f.required ? " (required)" : ""}</span>
                </label>
              ) : (
                <>
                  <label htmlFor={id}><span>{f.label}{f.required ? " (required)" : ""}</span></label>
                  {f.type === "select" ? (
                    <select id={id} value={values[f.key] ?? ""} aria-describedby={help} style={{ width: "100%" }}
                      onChange={(e) => edit(() => setValues({ ...values, [f.key]: e.target.value }))}>
                      {!f.required && <option value="">Not chosen</option>}
                      {(f.options ?? []).map((o) => <option key={o} value={o}>{o}</option>)}
                    </select>
                  ) : f.type === "secret" ? (
                    <>
                      {hint && (
                        <span className="row" style={{ gap: 8 }}>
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
          {test && <span role="status" className={`test-result ${test.ok ? "ok" : "bad"}`}><Icon name={test.ok ? "check" : "x"} size={15} />{test.ok ? "Works" : "Failed"}{test.detail ? `: ${test.detail}` : ""}</span>}
        </div>
        {problem && <p role="alert" className="error" style={{ margin: 0 }}>{problem}</p>}
      </form>
    </section>
  );
}
