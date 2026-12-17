import { useRef, useState } from "react";
import { ago, del, patch, post, useLive } from "../api";
import { generatePassword, useAuth, type Role } from "../auth";
import { Icon, Skeleton } from "../ui";

type Account = { id: string; email: string; name: string; role: Role; disabled: boolean; created_at: number; last_login: number | null };
type Invite = { id: string; hint: string; role: Role; status: "active" | "used" | "expired" | "revoked"; created_at: number; expires_at: number; used_by: string | null };
type Data = { users: Account[]; invites: Invite[] };
type Fresh = { id: string; code: string; expires_at: number; role: Role };

const say = (e: unknown) => String(e).replace(/^Error: /, "");
const ROLES: { id: Role; name: string; help: string }[] = [
  { id: "admin", name: "Admin", help: "Everything, including accounts and integrations" },
  { id: "operator", name: "Operator", help: "Can start, steer and approve work" },
  { id: "viewer", name: "Viewer", help: "Can look, not change" },
];
const LIFETIMES: [number, string][] = [[5, "5 minutes"], [10, "10 minutes"], [15, "15 minutes"], [30, "30 minutes"], [60, "1 hour"], [1440, "1 day"]];
const STATUS_CHIP: Record<string, string> = { active: "line", used: "pass", expired: "quiet", revoked: "quiet" };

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
    <select id={id} aria-label={label} value={value} disabled={disabled} onChange={(e) => onChange(e.target.value as Role)}>
      {ROLES.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
    </select>
  );
}

/** Admin: who can sign in, and what they may do. */
export function Users({ toast }: { toast: (m: string) => void }) {
  const { user: me } = useAuth();
  const { data, error, reload } = useLive<Data>("/api/users", undefined);
  const createRef = useRef<HTMLDialogElement>(null);
  const [panel, setPanel] = useState<{ id: string; kind: "reset" | "remove" } | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [newPw, setNewPw] = useState("");
  const [fresh, setFresh] = useState<Fresh | null>(null);
  const [inviteRole, setInviteRole] = useState<Role>("operator");
  const [minutes, setMinutes] = useState(30);
  const [copied, setCopied] = useState<string | null>(null);

  if (error) return <div className="empty" role="alert"><h2>The console can't read the accounts</h2><p>{error}</p></div>;
  if (!data) return <div className="card"><Skeleton lines={6} /></div>;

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
    <div className="stack users">
      <section className="head">
        <div>
          <p className="page">Users</p>
          <h1>{data.users.length} {data.users.length === 1 ? "account" : "accounts"}</h1>
          <p className="lede">Admins can do everything, operators can start and steer work, viewers can only look.</p>
        </div>
      </section>
      {problem && <p role="alert" className="error">{problem}</p>}

      <section className="card" aria-labelledby="accounts-h">
        <h2 id="accounts-h">Accounts
          <button className="btn small primary" style={{ marginLeft: "auto" }} onClick={() => createRef.current?.showModal()}>
            <Icon name="plus" size={15} />Create account
          </button>
        </h2>
        <div className="table-wrap">
          <table>
            <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Status</th><th>Last sign-in</th><th><span className="sr">Actions</span></th></tr></thead>
            <tbody>
              {data.users.map((u) => {
                const self = u.id === me?.id;
                const open = panel?.id === u.id ? panel.kind : null;
                const lastAdmin = u.role === "admin" && !u.disabled && admins <= 1;
                return [
                  <tr key={u.id}>
                    <td>{u.name}{self && <span className="chip quiet" style={{ marginLeft: 8 }}>you</span>}</td>
                    <td className="wrap-any">{u.email}</td>
                    <td>
                      <RoleSelect label={`Role for ${u.name}`} value={u.role} disabled={self || busy === u.id || lastAdmin}
                        onChange={(r) => change(u, { role: r }, `${u.name} is now ${r === "admin" ? "an admin" : `a${r === "operator" ? "n" : ""} ${r}`}`)} />
                    </td>
                    <td>{u.disabled ? <span className="chip fail">Disabled</span> : <span className="chip pass">Active</span>}</td>
                    <td>{u.last_login ? ago(u.last_login) : <span className="faint">never</span>}</td>
                    <td>
                      <div className="row" style={{ flexWrap: "nowrap" }}>
                        <button className="btn small" disabled={self || busy === u.id || lastAdmin}
                          aria-label={`${u.disabled ? "Enable" : "Disable"} ${u.name}`}
                          title={self ? "You cannot disable yourself" : undefined}
                          onClick={() => change(u, { disabled: !u.disabled }, u.disabled ? `${u.name} can sign in again` : `${u.name} is signed out and blocked`)}>
                          {u.disabled ? "Enable" : "Disable"}
                        </button>
                        <button className="btn small" aria-expanded={open === "reset"} aria-label={`Reset password for ${u.name}`}
                          onClick={() => { setNewPw(generatePassword()); setPanel(open === "reset" ? null : { id: u.id, kind: "reset" }); }}>Reset password</button>
                        <button className="btn small" disabled={self || lastAdmin} aria-expanded={open === "remove"} aria-label={`Remove ${u.name}`}
                          title={self ? "You cannot remove yourself" : undefined}
                          onClick={() => setPanel(open === "remove" ? null : { id: u.id, kind: "remove" })}>Remove</button>
                      </div>
                    </td>
                  </tr>,
                  open && (
                    <tr key={`${u.id}-panel`} className="user-panel">
                      <td colSpan={6}>
                        {open === "remove" ? (
                          <div className="row" role="group" aria-label={`Confirm removing ${u.name}`}>
                            <span>Remove <b>{u.name}</b>? They lose access at once and this cannot be undone.</span>
                            <button className="btn small primary" autoFocus disabled={busy === u.id}
                              onClick={async () => { if (await run(u.id, () => del(`/api/users/${u.id}`), `${u.name} was removed`)) setPanel(null); }}>Yes, remove</button>
                            <button className="btn small ghost" onClick={() => setPanel(null)}>Keep</button>
                          </div>
                        ) : (
                          <form className="row" onSubmit={async (e) => {
                            e.preventDefault();
                            if (await run(u.id, () => patch(`/api/users/${u.id}`, { password: newPw }), `New password set for ${u.name}`)) {
                              await copy(newPw);
                              setPanel(null);
                            }
                          }}>
                            <label htmlFor={`pw-${u.id}`}>New password for {u.name}</label>
                            <input id={`pw-${u.id}`} type="text" value={newPw} onChange={(e) => setNewPw(e.target.value)} minLength={10} required
                              autoComplete="off" spellCheck={false} autoFocus style={{ flex: "1 1 220px", fontFamily: "var(--mono)" }} />
                            <button type="button" className="btn small" onClick={() => setNewPw(generatePassword())}>Generate</button>
                            <button className="btn small primary" disabled={busy === u.id || newPw.length < 10}>Set password</button>
                            <button type="button" className="btn small ghost" onClick={() => setPanel(null)}>Cancel</button>
                            <small className="faint" style={{ flexBasis: "100%" }}>At least 10 characters. It is copied when you save; pass it on in person, not in a ticket.</small>
                          </form>
                        )}
                      </td>
                    </tr>
                  ),
                ];
              })}
            </tbody>
          </table>
        </div>
        <p className="note">You cannot remove or demote yourself, and the last admin stays an admin.</p>
      </section>

      <section className="card" aria-labelledby="invite-h">
        <h2 id="invite-h">Invite someone<small>they choose their own password</small></h2>
        <form className="row invite-form" onSubmit={async (e) => {
          e.preventDefault();
          setBusy("invite");
          setProblem(null);
          try {
            setFresh(await post<Fresh>("/api/invites", { role: inviteRole, minutes }));
            reload();
          } catch (err) {
            setProblem(say(err));
          } finally {
            setBusy(null);
          }
        }}>
          <label className="af inline"><span>Role</span>
            <RoleSelect label="Role" value={inviteRole} onChange={setInviteRole} />
          </label>
          <label className="af inline"><span>Code works for</span>
            <select value={minutes} onChange={(e) => setMinutes(Number(e.target.value))}>
              {LIFETIMES.map(([m, n]) => <option key={m} value={m}>{n}</option>)}
            </select>
          </label>
          <button className="btn primary" disabled={busy === "invite"}>{busy === "invite" ? "Making…" : "Generate invite code"}</button>
        </form>
        <p className="faint" style={{ margin: "8px 0 0", fontSize: 13 }}>{ROLES.find((r) => r.id === inviteRole)?.help}.</p>

        {fresh && (
          <div className="fresh" role="status">
            <p style={{ margin: 0 }}><b>Copy this now: it is shown only once.</b> It expires {new Date(fresh.expires_at * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.</p>
            <div className="row">
              <code className="code-big" aria-label="Invite code">{fresh.code}</code>
              <button className="btn small" onClick={async () => setCopied((await copy(fresh.code)) ? "code" : "fail")}>
                <Icon name={copied === "code" ? "check" : "doc"} size={15} />{copied === "code" ? "Copied" : "Copy code"}
              </button>
              <button className="btn small ghost" aria-label="Hide the code" onClick={() => { setFresh(null); setCopied(null); }}>Done</button>
            </div>
            <p style={{ margin: 0 }} className="faint">They sign up at <a href={link}>{link}</a>
              {" "}<button className="btn small ghost" onClick={async () => setCopied((await copy(link)) ? "link" : "fail")}>{copied === "link" ? "Copied" : "Copy link"}</button></p>
            {copied === "fail" && <p className="error" role="alert" style={{ margin: 0 }}>The browser would not copy it. Select the code and copy it by hand.</p>}
          </div>
        )}

        <h3 style={{ margin: "22px 0 8px", fontSize: 14, fontWeight: 600 }}>Invites</h3>
        {data.invites.length === 0 ? <p className="faint" style={{ margin: 0 }}>No invites yet.</p> : (
          <div className="table-wrap">
            <table>
              <thead><tr><th>Code</th><th>Role</th><th>Status</th><th>Expires</th><th>Used by</th><th><span className="sr">Actions</span></th></tr></thead>
              <tbody>
                {data.invites.map((i) => (
                  <tr key={i.id}>
                    <td className="mono">…{i.hint}</td>
                    <td>{i.role}</td>
                    <td><span className={`chip ${STATUS_CHIP[i.status]}`}>{i.status}</span></td>
                    <td>{new Date(i.expires_at * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })}</td>
                    <td>{i.used_by ?? <span className="faint">–</span>}</td>
                    <td>{i.status === "active" && (
                      <button className="btn small" disabled={busy === i.id} aria-label={`Revoke invite ending ${i.hint}`}
                        onClick={() => run(i.id, () => del(`/api/invites/${i.id}`), "Invite revoked")}>Revoke</button>
                    )}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <CreateDialog dialog={createRef} onCreated={(name) => { toast(`${name}'s account is ready`); reload(); }} />
    </div>
  );
}

function CreateDialog({ dialog, onCreated }: { dialog: React.RefObject<HTMLDialogElement>; onCreated: (name: string) => void }) {
  const [pw, setPw] = useState("");
  const [role, setRole] = useState<Role>("operator");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <dialog ref={dialog} aria-labelledby="create-title"
      onClick={(e) => { if (e.target === dialog.current) dialog.current?.close(); }}
      onClose={() => { setError(null); setPw(""); }}>
      <form method="dialog" onSubmit={async (e) => {
        e.preventDefault();
        const form = e.currentTarget;
        const fd = new FormData(form);
        setBusy(true);
        setError(null);
        try {
          await post("/api/users", { email: String(fd.get("email")).trim(), name: String(fd.get("name")).trim(), password: pw, role });
          dialog.current?.close();
          form.reset();
          onCreated(String(fd.get("name")));
        } catch (err) {
          setError(say(err));
        } finally {
          setBusy(false);
        }
      }}>
        <div className="dhead">
          <h2 id="create-title">Create account</h2>
          <p>Make the account yourself and pass the password on. Or invite them and let them choose.</p>
        </div>
        <div className="dbody">
          <label>Name<input type="text" name="name" required autoFocus autoComplete="off" /></label>
          <label>Email<input type="email" name="email" required autoComplete="off" spellCheck={false} /></label>
          <label>Password (at least 10 characters)
            <span className="row" style={{ flexWrap: "nowrap" }}>
              <input type="text" value={pw} onChange={(e) => setPw(e.target.value)} required minLength={10} autoComplete="off" spellCheck={false}
                style={{ fontFamily: "var(--mono)" }} />
              <button type="button" className="btn small" onClick={() => setPw(generatePassword())}>Generate</button>
            </span>
          </label>
          <label>Role<RoleSelect label="Role" value={role} onChange={setRole} /></label>
          {error && <p className="error" role="alert" style={{ margin: 0 }}>{error}</p>}
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn ghost" onClick={() => dialog.current?.close()}>Cancel</button>
            <button type="submit" className="btn primary" disabled={busy}>{busy ? "Creating…" : "Create account"}</button>
          </div>
        </div>
      </form>
    </dialog>
  );
}
