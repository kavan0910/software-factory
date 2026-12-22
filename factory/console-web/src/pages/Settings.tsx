import { useEffect, useState } from "react";
import { del, post, useLive } from "../api";
import { useAuth } from "../auth";
import { Logo } from "../logos";
import { Failed, Icon, More, PageHead, Result, Skeleton, Stat, Switch, TabPanel, Tabs } from "../ui";
import { Integrations } from "./Integrations";

type Provider = { id: string; name: string; prefix: string; where: string; models: string; hint: string | null };
type Data = { enabled: boolean; provider: string; providers: Provider[]; budget: { ticket: number; daily: number | null } };

const say = (e: unknown) => String(e).replace(/^Error: /, "");

/** Bring your own API key: the repo ships none. The key is sent once to this computer's console, which stores it in the
    OS keychain; it is never shown again (only its last four characters) and never leaves this machine except in calls to
    the provider the person chose. */
type Tab = "model" | "integrations" | "accounts";
export function Settings({ version, toast }: { version?: string; toast: (m: string) => void }) {
  const [tab, setTab] = useState<Tab>("model");
  const { me } = useAuth();
  const open = !!me && !me.auth_required; // nobody has to sign in yet
  return (
    <>
      <PageHead title="Settings" />
      <Tabs id="set" label="Settings section" value={tab} onChange={setTab} options={[{ id: "model", label: "Model" }, { id: "integrations", label: "Integrations" }, ...(open ? [{ id: "accounts" as Tab, label: "Accounts" }] : [])]} />
      <TabPanel id="set" tab={tab}>
        {tab === "model" && <ModelAccess version={version} toast={toast} />}
        {tab === "integrations" && <Integrations toast={toast} />}
        {tab === "accounts" && (
          <section className="empty">
            <h2>Anyone who can open this page can change everything</h2>
            <p>{me?.setup_needed ? "Create the first admin account to turn on sign-in. You can invite people after that." : "Sign-in is available on this server."}</p>
            {me?.setup_needed && <div className="row"><a className="btn primary" href="/console/#/setup">Create the admin account</a></div>}
          </section>
        )}
      </TabPanel>
    </>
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

  if (error && !data) return <Failed what="the settings" error={error} retry={reload} />;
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
    <div className="stack narrow">
      <section className="card" aria-labelledby="byo-h">
        <div className="setrow">
          <div className="grow">
            <h2 id="byo-h">Run agents on my own key</h2>
            <p id="byo-help" className="muted">
              {data.enabled ? `On: every agent runs on your ${p.name} key, your account and your spend.`
                : hasKey ? "Off: agents run on the scripted model, which costs nothing." : "Off: agents run on the free scripted model. Save a key to turn this on."}
            </p>
          </div>
          <Switch checked={data.enabled} disabled={busy || (!data.enabled && !hasKey)} onChange={toggle} label="Use my own API key" describedBy="byo-help" />
        </div>
        <div className="providers" role="radiogroup" aria-label="Provider">
          {data.providers.map((x) => (
            <button key={x.id} type="button" role="radio" aria-checked={x.id === provider} onClick={() => { setProvider(x.id); setProblem(null); setKey(""); }}>
              <Logo id={x.id} size={36} />
              <span><b>{x.name}</b><small className={x.hint ? "pass" : "faint"}>{x.hint ? `Key saved, ending …${x.hint}` : "No key yet"}</small></span>
              {x.id === provider && <Icon name="check" size={17} />}
            </button>
          ))}
        </div>
        <form onSubmit={(e) => { e.preventDefault(); if (key.trim()) save(); }} className="inline">
          <input type="password" value={key} onChange={(e) => setKey(e.target.value)} placeholder={hasKey ? "Paste a new key to replace it" : `${p.prefix}…`} autoComplete="off" spellCheck={false} aria-label={`${p.name} API key`} aria-describedby="key-where" />
          <button className="btn primary" type="submit" disabled={busy || !key.trim()}>{hasKey ? "Replace and use" : "Save and use"}</button>
          {hasKey && <button type="button" className="btn" onClick={test} disabled={busy}>Test key</button>}
          {hasKey && <button type="button" className="btn quiet-danger" onClick={remove} disabled={busy}>Remove key</button>}
        </form>
        <p className="faint" id="key-where">Get a key at {p.where}. {p.models}.</p>
        {tested && tested.provider === provider && <p role="status" className="tested"><Result ok={tested.ok}>{tested.ok ? "Works" : "Failed"}</Result> {tested.detail}</p>}
        {problem && <p role="alert" className="error">{problem}</p>}
        <More label="Where your key goes">
          <ul className="goes">
            <li>Into this computer's keychain (macOS Keychain, Windows Credential Locker or the Linux Secret Service). Not the repo, the database, the run records or the logs.</li>
            <li>The console shows only its last four characters. Nothing can read it back through the page.</li>
            <li>Calls go from this machine straight to {p.name.split(" ")[0]}. Nobody else sees the key or the traffic.</li>
          </ul>
        </More>
      </section>
      <section className="card setrow">
        <div className="grow"><h2>Spending limits</h2><p className="muted">A ticket stops at its limit{data.budget.daily ? ", and the whole line pauses at the daily one" : ""}, key or no key.</p></div>
        <dl className="fig-stats"><Stat label="Per ticket" value={`$${data.budget.ticket}`} /><Stat label="Per day" value={data.budget.daily ? `$${data.budget.daily}` : "None"} /></dl>
      </section>
    </div>
  );
}
