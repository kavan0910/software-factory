import { useEffect, useState } from "react";
import { del, post, useLive } from "../api";
import { useAuth } from "../auth";
import { Logo } from "../logos";
import { Icon, Skeleton, Switch } from "../ui";
import { Integrations } from "./Integrations";

type Provider = { id: string; name: string; prefix: string; where: string; models: string; hint: string | null };
type Data = { enabled: boolean; provider: string; providers: Provider[]; budget: { ticket: number; daily: number | null } };

const say = (e: unknown) => String(e).replace(/^Error: /, "");

/** Bring your own API key: the repo ships none. The key is sent once to this computer's console, which stores it in the
    OS keychain; it is never shown again (only its last four characters) and never leaves this machine except in calls to
    the provider the person chose. */
export function Settings({ version, toast }: { version?: string; toast: (m: string) => void }) {
  const [tab, setTab] = useState<"model" | "integrations">("model");
  const { me } = useAuth();
  return (
    <div className="stack settings">
      <section className="head">
        <div>
          <p className="page">Settings</p>
          <h1>{tab === "model" ? "Model access" : "Integrations"}</h1>
          <p className="lede">
            {tab === "model"
              ? "Choose what the agents run on. Bring your own key, or leave it off and the factory runs on its free scripted model."
              : "Connect the tools the factory reads tickets from and reports to. Secrets are kept in this computer's keychain."}
          </p>
        </div>
      </section>
      <div className="tabs" role="tablist" aria-label="Settings section">
        <button type="button" role="tab" aria-selected={tab === "model"} onClick={() => setTab("model")}>Model access</button>
        <button type="button" role="tab" aria-selected={tab === "integrations"} onClick={() => setTab("integrations")}>Integrations</button>
      </div>
      {me && !me.auth_required && (
        <section className="card" aria-labelledby="acct-h">
          <h2 id="acct-h" style={{ marginBottom: 8 }}>Accounts</h2>
          <p className="faint" style={{ marginTop: 0 }}>
            Anyone who can open this page can change everything. {me.setup_needed ? "Create the first admin account to turn on sign-in." : "Sign-in is available on this server."}
          </p>
          {me.setup_needed && <a className="btn small" href="/console/#/setup">Create the admin account</a>}
        </section>
      )}
      {tab === "model" ? <ModelAccess version={version} toast={toast} /> : <Integrations toast={toast} />}
    </div>
  );
}

function ModelAccess({ version, toast }: { version?: string; toast: (m: string) => void }) {
  const { data, error, reload } = useLive<Data>("/api/byo", version);
  const [provider, setProvider] = useState<string>("anthropic");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [tested, setTested] = useState<{ provider: string; ok: boolean; detail: string } | null>(null);

  useEffect(() => {
    if (data) setProvider(data.provider);
  }, [data?.provider]);

  if (error) return <div className="empty" role="alert"><h2>The console can't read the settings</h2><p>{error}</p></div>;
  if (!data) return <div className="card"><Skeleton lines={5} /></div>;

  const p = data.providers.find((x) => x.id === provider) ?? data.providers[0];
  const hasKey = !!p.hint;

  async function run(work: () => Promise<unknown>, done: string) {
    setBusy(true);
    setProblem(null);
    try {
      await work();
      setKey("");
      toast(done);
      reload();
    } catch (e) {
      setProblem(say(e));
    } finally {
      setBusy(false);
    }
  }

  const toggle = (on: boolean) =>
    run(
      () => post("/api/byo", { enabled: on, provider }),
      on ? `Agents now run on your ${p.name} key` : "Back to the scripted model",
    );
  const save = () =>
    run(() => post("/api/byo", { enabled: true, provider, key }), `Saved. Agents now run on your ${p.name} key`);
  const test = async () => {
    setBusy(true);
    setTested(null);
    try {
      setTested({ provider, ...(await post<{ ok: boolean; detail: string }>(`/api/byo/${provider}/test`, {})) });
    } catch (e) {
      setTested({ provider, ok: false, detail: say(e) });
    } finally {
      setBusy(false);
    }
  };
  const remove = () => run(() => del(`/api/byo/${provider}`), `Removed your ${p.name} key from this computer`);

  return (
    <div className="set-grid">
      <section className="card byo" aria-labelledby="byo-h">
        <div className="byo-top">
          <div>
            <h2 id="byo-h" style={{ margin: 0 }}>Run agents on my own key</h2>
            <p id="byo-help" className="faint" style={{ margin: "6px 0 0" }}>
              {data.enabled
                ? `Every agent runs on your ${p.name} key: your account, your spend.`
                : hasKey ? "Off: the factory runs on its scripted model, which costs nothing." : "Off: save a key below to turn this on."}
            </p>
          </div>
          <span className="switch-wrap">
            <span className={`state ${data.enabled ? "on" : ""}`}>{data.enabled ? "On" : "Off"}</span>
            <Switch checked={data.enabled} disabled={busy || (!data.enabled && !hasKey)} onChange={toggle} label="Use my own API key" describedBy="byo-help" />
          </span>
        </div>

        <div className="providers" role="radiogroup" aria-label="Provider">
          {data.providers.map((x) => (
            <button key={x.id} type="button" role="radio" aria-checked={x.id === provider} className="provider"
              onClick={() => { setProvider(x.id); setProblem(null); setKey(""); }}>
              <Logo id={x.id} size={40} />
              <span className="ptext">
                <b>{x.name}</b>
                <span className={x.hint ? "has" : ""}>{x.hint ? <><Icon name="check" size={13} />Key saved, ending …{x.hint}</> : "No key yet"}</span>
              </span>
            </button>
          ))}
        </div>
        <p className="faint" style={{ margin: "14px 0 0" }}>
          {p.models}. Get a key at <b>{p.where}</b>.
        </p>

        <form onSubmit={(e) => { e.preventDefault(); if (key.trim()) save(); }} className="keyform">
          <input
            type="password"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder={hasKey ? "Paste a new key to replace it" : p.prefix + "…"}
            autoComplete="off"
            spellCheck={false}
            aria-label={p.name + " API key"}
          />
          <button className="btn primary" type="submit" disabled={busy || !key.trim()}>
            <Icon name="check" size={16} />
            {hasKey ? "Replace and use" : "Save and use"}
          </button>
          {hasKey && <button type="button" className="btn" onClick={test} disabled={busy}>Test key</button>}
          {hasKey && <button type="button" className="btn quiet-danger" onClick={remove} disabled={busy}>Remove key</button>}
        </form>
        {tested && tested.provider === provider && (
          <p role="status" className={tested.ok ? "ok-note" : "stopped"} style={{ marginTop: 10 }}>
            {tested.ok && <Icon name="check" size={14} />} {tested.detail}
          </p>
        )}
        {problem && <p role="alert" className="stopped" style={{ marginTop: 10 }}>{problem}</p>}
      </section>

      <aside className="stack" aria-label="About your key">
        <section className="card">
          <h2>Where your key goes</h2>
          <ul className="goes">
            <li><Icon name="key" size={16} /><span>Into this computer's keychain (macOS Keychain, Windows Credential Locker or the Linux Secret Service). Not the repo, the database, the run records or the logs.</span></li>
            <li><Icon name="check" size={16} /><span>The console shows only its last four characters. Nothing can read it back through the page.</span></li>
            <li><Icon name="arrow" size={16} /><span>Calls go from this machine straight to {p.name.split(" ")[0]}. Nobody else sees the key or the traffic.</span></li>
          </ul>
        </section>
        <section className="card">
          <h2>Spending limits</h2>
          <dl className="limits">
            <div><dt>Per ticket</dt><dd>${data.budget.ticket}</dd></div>
            <div><dt>Per day</dt><dd>{data.budget.daily ? "$" + data.budget.daily : "none"}</dd></div>
          </dl>
          <p className="faint" style={{ margin: "12px 0 0" }}>A ticket stops at its limit{data.budget.daily ? ", and the whole line pauses at the daily one" : ""}, key or no key.</p>
        </section>
      </aside>
    </div>
  );
}
