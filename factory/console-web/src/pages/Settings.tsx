import { useEffect, useState } from "react";
import { del, post, useLive } from "../api";
import { useAuth } from "../auth";
import { Icon, Skeleton } from "../ui";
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
    <div className="stack" style={{ maxWidth: 720 }}>
      <div className="seg" role="group" aria-label="Settings section" style={{ justifySelf: "start" }}>
        <button type="button" aria-pressed={tab === "model"} onClick={() => setTab("model")}>Model access</button>
        <button type="button" aria-pressed={tab === "integrations"} onClick={() => setTab("integrations")}>Integrations</button>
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
  const remove = () => run(() => del(`/api/byo/${provider}`), `Removed your ${p.name} key from this computer`);

  return (
    <>
      <section className="card">
        <h2 style={{ marginTop: 0 }}>Use my own API key</h2>
        <p className="faint" style={{ marginTop: 0 }}>
          Software Factory ships without a key. Add yours and every agent runs on it: your account, your spend. Leave it off and the
          factory runs on its scripted model, which costs nothing.
        </p>

        <label className="row" style={{ gap: 10, alignItems: "center", margin: "14px 0" }}>
          <input
            type="checkbox"
            role="switch"
            checked={data.enabled}
            disabled={busy || (!data.enabled && !hasKey)}
            onChange={(e) => toggle(e.target.checked)}
            aria-describedby="byo-help"
          />
          <b>{data.enabled ? "On: agents use your key" : "Off: scripted model"}</b>
        </label>
        {!data.enabled && !hasKey && <p id="byo-help" className="faint" style={{ marginTop: -6 }}>Save a key below to turn this on.</p>}

        <div className="seg" role="group" aria-label="Provider" style={{ marginBottom: 12 }}>
          {data.providers.map((x) => (
            <button key={x.id} type="button" aria-pressed={x.id === provider} onClick={() => { setProvider(x.id); setProblem(null); setKey(""); }}>
              {x.name}
              {x.hint ? <Icon name="check" size={13} /> : null}
            </button>
          ))}
        </div>
        <p className="faint" style={{ marginTop: 0 }}>
          {p.models}. Get a key at <b>{p.where}</b>.
        </p>

        {hasKey && (
          <p className="row" style={{ gap: 8, alignItems: "center" }}>
            <Icon name="key" size={15} />
            <span>
              A key ending <code>…{p.hint}</code> is stored on this computer.
            </span>
            <button className="btn small" onClick={remove} disabled={busy}>Remove</button>
          </p>
        )}

        <form
          onSubmit={(e) => { e.preventDefault(); if (key.trim()) save(); }}
          className="row"
          style={{ gap: 8, flexWrap: "wrap" }}
        >
          <input
            type="password"
            value={key}
            onChange={(e) => setKey(e.target.value)}
            placeholder={hasKey ? "Paste a new key to replace it" : `${p.prefix}…`}
            autoComplete="off"
            spellCheck={false}
            aria-label={`${p.name} API key`}
            style={{ flex: "1 1 280px", minWidth: 0 }}
          />
          <button className="btn primary" type="submit" disabled={busy || !key.trim()}>
            <Icon name="check" size={16} />
            {hasKey ? "Replace and use" : "Save and use"}
          </button>
        </form>
        {problem && <p role="alert" className="stopped" style={{ marginTop: 10 }}>{problem}</p>}
      </section>

      <section className="card">
        <h3 style={{ marginTop: 0 }}>Where your key goes</h3>
        <ul className="faint" style={{ margin: 0, paddingLeft: 18 }}>
          <li>Into this computer's keychain (macOS Keychain, Windows Credential Locker, or the Linux Secret Service). Not into the repo, the database, the run records or the logs.</li>
          <li>The console only ever shows its last four characters. Nothing can read it back out through the page.</li>
          <li>Calls go from this machine straight to {p.name.split(" ")[0]}. Nobody else sees the key or the traffic.</li>
          <li>
            A budget cap still protects you: a ticket stops at <b>${data.budget.ticket}</b>
            {data.budget.daily ? <>, and the whole line pauses at <b>${data.budget.daily}</b> a day</> : null}. Change both in <code>factory.yaml</code> (<code>budget_usd</code>).
          </li>
        </ul>
      </section>
    </>
  );
}
