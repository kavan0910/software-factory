import { useState } from "react";
import { ago, del, patch, post, useLive } from "../api";
import { Avatar, ROLES, accountKind, aRole, generatePassword, projectRoleName, roleHelp, roleName, useAuth, type ProjectRole, type Role } from "../auth";
import { ConfirmDialog, type Ask } from "../confirm";
import { Dialog, Failed, Icon, More, PageHead, Result, Skeleton, TabPanel, Tabs } from "../ui";

type Account = { id: string; email: string; name: string; role: Role; disabled: boolean; created_at: number; last_login: number | null; projects: { id: string; name: string; role: ProjectRole }[] };
type Invite = { id: string; hint: string; role: Role; status: "active" | "used" | "expired" | "revoked"; created_at: number; expires_at: number; used_by: string | null };
type Data = { users: Account[]; invites: Invite[] };
type Fresh = { id: string; code: string; expires_at: number; role: Role };

const say = (e: unknown) => String(e).replace(/^Error: /, "");
const LIFETIMES: [number, string][] = [[5, "5 minutes"], [10, "10 minutes"], [15, "15 minutes"], [30, "30 minutes"], [60, "1 hour"], [1440, "1 day"]];

async function copy(text: string) {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}

function RoleSelect({ id, value, onChange, disabled, label }: { id?: string; value: Role; onChange: (r: Role) => void; disabled?: boolean; label: string }) {
  return (
    <select id={id} aria-label={label} value={accountKind(value)} disabled={disabled} onChange={(e) => onChange(e.target.value as Role)}>
      {ROLES.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
    </select>
  );
}

/** Admin: who can sign in, and what they may do. */
export function Users({ toast }: { toast: (m: string) => void }) {
  const { user: me } = useAuth();
  const { data, error, reload } = useLive<Data>("/api/users", undefined);
  const [openRow, setOpenRow] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [tab, setTab] = useState<"accounts" | "invites">("accounts");
  const [panel, setPanel] = useState<{ id: string } | null>(null);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [newPw, setNewPw] = useState("");
  const [fresh, setFresh] = useState<Fresh | null>(null);
  const [inviteRole, setInviteRole] = useState<Role>("viewer");
  const [minutes, setMinutes] = useState(30);
  const [copied, setCopied] = useState<string | null>(null);

  if (error && !data) return <><PageHead title="Users" /><Failed what="the accounts" error={error} retry={reload} /></>;
  if (!data) return <><PageHead title="Users" /><div className="card" aria-busy="true"><Skeleton lines={6} /></div></>;

  async function run(key: string, work: () => Promise<unknown>, done: string) {
    setBusy(key);
    setProblem(null);
    try {
      await work();
      toast(done);
      reload();
      return true;
    } catch (e) {
      setProblem(say(e));
      return false;
    } finally {
      setBusy(null);
    }
  }
  const change = (u: Account, body: object, done: string) => run(u.id, () => patch(`/api/users/${u.id}`, body), done);
  const link = `${window.location.origin}/console/#/join`;
  const admins = data.users.filter((u) => u.role === "admin" && !u.disabled).length;

  return (
    <>
      <PageHead title="Users">
        <button className="btn primary lead" onClick={() => setCreating(true)}><Icon name="plus" size={17} />Create account</button>
      </PageHead>
      {problem && <p role="alert" className="error problem">{problem}</p>}
      <Tabs id="us" label="Users sections" value={tab} onChange={setTab} options={[{ id: "accounts", label: "Accounts", count: data.users.length }, { id: "invites", label: "Invites", count: data.invites.filter((i) => i.status === "active").length || undefined }]} />
      <TabPanel id="us" tab={tab}>
      {tab === "accounts" && <div className="stack"><section className="card" aria-label="Accounts">
        <ul className="rows people">
          {data.users.map((u) => {
            const self = u.id === me?.id;
            const open = panel?.id === u.id;
            const lastAdmin = u.role === "admin" && !u.disabled && admins <= 1;
            return (
              <li key={u.id} className={u.disabled ? "off" : undefined}>
                <div className="who">
                  <Avatar name={u.name} email={u.email} size={36} you={self} />
                  <span className="main">
                    <b>{u.name}{self ? " (you)" : ""}{u.disabled && <span className="fail"> Disabled</span>}</b>
                    <span title={u.last_login ? `Signed in ${ago(u.last_login)}` : "Never signed in"}>{u.email}</span>
                  </span>
                </div>
                <div className="prole">
                  <RoleSelect label={`Role for ${u.name}`} value={u.role} disabled={self || busy === u.id || lastAdmin}
                    onChange={(r) => setAsk({
                      title: "Change this role?",
                      body: <><b>{u.name}</b> goes from {roleName(u.role)} to {roleName(r)}. {roleHelp(r)}.</>,
                      confirm: `Make ${u.name.split(" ")[0]} ${aRole(r)}`,
                      run: () => change(u, { role: r }, `${u.name} is now ${aRole(r)}`),
                    })} />
                </div>
                <button className="iconbtn" aria-expanded={openRow === u.id} aria-label={`More about ${u.name}`} onClick={() => { setOpenRow(openRow === u.id ? null : u.id); setPanel(null); }}><Icon name="chevron" size={17} /></button>
                {openRow === u.id && <div className="pmore">
                <p className="muted">{u.last_login ? `Signed in ${ago(u.last_login)}` : "Never signed in"}{u.role !== "admin" ? `. ${u.projects.length ? u.projects.map((p) => `${p.name} (${projectRoleName(p.role)})`).join(", ") : "Not in any project yet"}` : ""}</p>
                <div className="row">
                  <button className="btn small" disabled={self || busy === u.id || lastAdmin}
                    aria-label={`${u.disabled ? "Enable" : "Disable"} ${u.name}`}
                    title={self ? "You cannot disable yourself" : undefined}
                    onClick={() => setAsk(u.disabled ? {
                      title: "Let them sign in again?",
                      body: <><b>{u.name}</b> will be able to sign in with their password again.</>,
                      confirm: "Enable",
                      run: () => change(u, { disabled: false }, `${u.name} can sign in again`),
                    } : {
                      title: "Disable this account?",
                      body: <><b>{u.name}</b> is signed out at once and cannot sign in until you enable them again.</>,
                      confirm: "Disable",
                      danger: true,
                      run: () => change(u, { disabled: true }, `${u.name} is signed out and blocked`),
                    })}>
                    {u.disabled ? "Enable" : "Disable"}
                  </button>
                  <button className="btn small" aria-expanded={open} aria-label={`Reset password for ${u.name}`}
                    onClick={() => { setNewPw(generatePassword()); setPanel(open ? null : { id: u.id }); }}>Reset password</button>
                  <button className="btn small quiet-danger" disabled={self || lastAdmin} aria-label={`Remove ${u.name}`}
                    title={self ? "You cannot remove yourself" : undefined}
                    onClick={() => setAsk({
                      title: "Remove this account?",
                      body: <><b>{u.name}</b> ({u.email}) loses access at once. This cannot be undone.</>,
                      confirm: "Remove account",
                      danger: true,
                      run: () => run(u.id, () => del(`/api/users/${u.id}`), `${u.name} was removed`),
                    })}>Remove account</button>
                </div>
                {open && (
                  <form className="inline" onSubmit={(e) => {
                    e.preventDefault();
                    const pw = newPw;
                    setAsk({
                      title: "Set a new password?",
                      body: <><b>{u.name}</b>'s current password stops working and they are signed out everywhere. The new one is copied for you to pass on.</>,
                      confirm: "Set new password",
                      danger: true,
                      run: async () => {
                        if (await run(u.id, () => patch(`/api/users/${u.id}`, { password: pw }), `New password set for ${u.name}`)) {
                          await copy(pw);
                          setPanel(null);
                        }
                      },
                    });
                  }}>
                    <label className="sr" htmlFor={`pw-${u.id}`}>New password for {u.name}</label>
                    <input id={`pw-${u.id}`} type="text" value={newPw} onChange={(e) => setNewPw(e.target.value)} minLength={10} required
                      autoComplete="off" spellCheck={false} autoFocus className="mono" />
                    <button type="button" className="btn small" onClick={() => setNewPw(generatePassword())}>Generate</button>
                    <button className="btn primary" disabled={busy === u.id || newPw.length < 10}>Set password</button>
                    <button type="button" className="btn small ghost" onClick={() => setPanel(null)}>Cancel</button>
                    <small className="faint full">At least 10 characters. It is copied when you save; pass it on in person, not in a ticket.</small>
                  </form>
                )}
                </div>}
              </li>
            );
          })}
        </ul>
      </section>

      <More label="What each role can do">
        <dl className="kv">{ROLES.map((r) => <div key={r.id} className="contents"><dt>{r.name}, {data.users.filter((u) => accountKind(u.role) === r.id && !u.disabled).length}</dt><dd>{r.help}.</dd></div>)}</dl>
        <p className="faint">What someone may do inside a project is set on that project.</p>
      </More></div>}

      {tab === "invites" && <div className="stack">
      <section className="card" aria-labelledby="invite-h">
        <h2 id="invite-h">Invite someone</h2>
        <form className="inline invite" onSubmit={(e) => {
          e.preventDefault();
          const role = inviteRole, mins = minutes;
          setAsk({
            title: "Generate an invite code?",
            body: <>Anyone holding the code can create {aRole(role)} account for the next {LIFETIMES.find(([m]) => m === mins)?.[1]}. You will see the code once.</>,
            confirm: "Generate code",
            run: async () => {
              setBusy("invite");
              setProblem(null);
              try {
                setFresh(await post<Fresh>("/api/invites", { role, minutes: mins }));
                reload();
              } catch (err) {
                setProblem(say(err));
              } finally {
                setBusy(null);
              }
            },
          });
        }}>
          <label className="field"><span>Role</span>
            <RoleSelect label="Role" value={inviteRole} onChange={setInviteRole} />
          </label>
          <label className="field"><span>Code works for</span>
            <select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
              {LIFETIMES.map(([m, n]) => <option key={m} value={m}>{n}</option>)}
            </select>
          </label>
          <button className="btn primary" disabled={busy === "invite"}>{busy === "invite" ? "Making…" : "Generate invite code"}</button>
        </form>
        <p className="faint">{ROLES.find((r) => r.id === inviteRole)?.help}.</p>

        {fresh && (
          <div className="fresh" role="status">
            <p><b>Copy this now: it is shown only once.</b> It expires {new Date(fresh.expires_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.</p>
            <div className="row">
              <code className="code-big" aria-label="Invite code">{fresh.code}</code>
              <button className="btn small" onClick={async () => setCopied((await copy(fresh.code)) ? "code" : "fail")}>
                <Icon name={copied === "code" ? "check" : "doc"} size={15} />{copied === "code" ? "Copied" : "Copy code"}
              </button>
              <button className="btn small ghost" aria-label="Hide the code" onClick={() => { setFresh(null); setCopied(null); }}>Done</button>
            </div>
            <p className="faint wrap-any">They sign up at <a href={link}>{link}</a>
              {" "}<button className="btn small ghost" onClick={async () => setCopied((await copy(link)) ? "link" : "fail")}>{copied === "link" ? "Copied" : "Copy link"}</button></p>
            {copied === "fail" && <p className="error" role="alert">The browser would not copy it. Select the code and copy it by hand.</p>}
          </div>
        )}

      </section>
      {data.invites.length > 0 && (
        <section className="card" aria-label="Invites">
          <ul className="rows">
            {data.invites.map((i) => (
              <li key={i.id} className="rowline">
                <span className="main"><b><code>…{i.hint}</code> as {roleName(i.role)}</b><span>{i.status === "used" ? `Used by ${i.used_by ?? "someone"}` : `${i.status === "active" ? "Expires" : "Expiry was"} ${new Date(i.expires_at * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}`}</span></span>
                {i.status === "used" ? <Result ok>Used</Result> : <span className="faint">{i.status[0].toUpperCase() + i.status.slice(1)}</span>}
                {i.status === "active" && (
                  <button className="btn small quiet-danger" disabled={busy === i.id} aria-label={`Revoke invite ending ${i.hint}`}
                    onClick={() => setAsk({
                      title: "Revoke this invite?",
                      body: <>The code ending <b>{i.hint}</b> stops working at once.</>,
                      confirm: "Revoke invite",
                      danger: true,
                      run: () => run(i.id, () => del(`/api/invites/${i.id}`), "Invite revoked"),
                    })}>Revoke</button>
                )}
              </li>
            ))}
          </ul>
        </section>
      )}
      </div>}
      </TabPanel>

      <ConfirmDialog ask={ask} onClose={() => setAsk(null)} />
      <CreateDialog open={creating} onClose={() => setCreating(false)} onCreated={(name) => { toast(`${name}'s account is ready`); reload(); }} />
    </>
  );
}

function CreateDialog({ open, onClose, onCreated }: { open: boolean; onClose: () => void; onCreated: (name: string) => void }) {
  const [v, setV] = useState({ name: "", email: "", password: "" });
  const [role, setRole] = useState<Role>("viewer");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sure, setSure] = useState(false); // second step: "are you sure?" before anything is created
  const close = () => { setError(null); setSure(false); setV({ name: "", email: "", password: "" }); onClose(); };
  const name = v.name.trim(), email = v.email.trim();
  return (
    <Dialog open={open} onClose={close} busy={busy} title={sure ? "Create this account?" : "Create account"}
      lede={sure
        ? <>An account for <b>{name}</b> ({email}) is created as {aRole(role)}. They can sign in at once with the password you set.</>
        : "Set a password and pass it on. To let them choose their own, send an invite."}>
      <form className="form" onSubmit={async (e) => {
        e.preventDefault();
        if (!sure) { setSure(true); return; }
        setBusy(true);
        setError(null);
        try {
          await post("/api/users", { email, name, password: v.password, role });
          close();
          onCreated(name);
        } catch (err) {
          setError(say(err));
        } finally {
          setBusy(false);
        }
      }}>
        {!sure && <>
          <label className="field"><span>Name</span><input type="text" value={v.name} onChange={(e) => setV({ ...v, name: e.target.value })} required data-autofocus autoComplete="off" /></label>
          <label className="field"><span>Email</span><input type="email" value={v.email} onChange={(e) => setV({ ...v, email: e.target.value })} required autoComplete="off" spellCheck={false} /></label>
          <div className="field"><label htmlFor="new-pw">Password</label>
            <div className="inline"><input id="new-pw" type="text" className="mono" value={v.password} onChange={(e) => setV({ ...v, password: e.target.value })} required minLength={10} autoComplete="off" spellCheck={false} aria-describedby="new-pw-h" />
              <button type="button" className="btn" onClick={() => setV({ ...v, password: generatePassword() })}>Generate</button></div>
            <small id="new-pw-h">At least 10 characters</small></div>
          <label className="field"><span>Role</span><RoleSelect label="Role" value={role} onChange={setRole} /><small>{roleHelp(role)}</small></label>
        </>}
        {error && <p className="error" role="alert">{error}</p>}
        <div className="row end">
          {sure && <button type="button" className="btn ghost" onClick={() => setSure(false)}>Back</button>}
          <button type="submit" className="btn primary" disabled={busy}>{busy ? "Creating…" : sure ? "Yes, create account" : "Create account"}</button>
        </div>
      </form>
    </Dialog>
  );
}
