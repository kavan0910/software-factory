import { useEffect, useRef, useState } from "react";
import { ago, del, patch, post, useLive } from "../api";
import { generatePassword, useAuth, type Role } from "../auth";
import { Icon, Skeleton } from "../ui";

type Account = { id: string; email: string; name: string; role: Role; disabled: boolean; created_at: number; last_login: number | null };
type Invite = { id: string; hint: string; role: Role; status: "active" | "used" | "expired" | "revoked"; created_at: number; expires_at: number; used_by: string | null };
type Data = { users: Account[]; invites: Invite[] };
type Fresh = { id: string; code: string; expires_at: number; role: Role };

const say = (e: unknown) => String(e).replace(/^Error: /, "");
const ROLES: { id: Role; name: string; help: string }[] = [
  { id: "admin", name: "Admin", help: "Everything, including accounts and invite codes" },
  { id: "manager", name: "Manager", help: "Runs the factory and owns Settings (API keys, integrations), but not people" },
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

const roleName = (r: Role) => ROLES.find((x) => x.id === r)?.name ?? r;
const aRole = (r: Role) => `${r === "admin" || r === "operator" ? "an" : "a"} ${roleName(r)}`;

type Ask = { title: string; body: React.ReactNode; confirm: string; danger?: boolean; run: () => Promise<unknown> };

/** Every change to people goes through this: nothing happens until the admin says yes. */
function ConfirmDialog({ ask, onClose }: { ask: Ask | null; onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const [working, setWorking] = useState(false);
  const last = useRef<Ask | null>(null);
  if (ask) last.current = ask;
  const shown = ask ?? last.current;
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (ask && !d.open) d.showModal();
    if (!ask && d.open) d.close();
  }, [ask]);
  if (!shown) return null;
  return (
    <dialog ref={ref} className="confirm" aria-labelledby="confirm-title" aria-describedby="confirm-body"
      onCancel={(e) => { if (working) e.preventDefault(); else onClose(); }}
      onClick={(e) => { if (e.target === ref.current && !working) onClose(); }}>
      <div className="dhead">
        <h2 id="confirm-title">{shown.title}</h2>
        <p id="confirm-body">{shown.body}</p>
      </div>
      <div className="dbody">
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn ghost" autoFocus disabled={working} onClick={onClose}>Cancel</button>
          <button type="button" className={`btn primary${shown.danger ? " danger" : ""}`} disabled={working}
            onClick={async () => {
              setWorking(true);
              try { await shown.run(); } finally { setWorking(false); onClose(); }
            }}>{working ? "Working…" : shown.confirm}</button>
        </div>
      </div>
    </dialog>
  );
}

/** Admin: who can sign in, and what they may do. */
export function Users({ toast }: { toast: (m: string) => void }) {
  const { user: me } = useAuth();
  const { data, error, reload } = useLive<Data>("/api/users", undefined);
  const createRef = useRef<HTMLDialogElement>(null);
  const [panel, setPanel] = useState<{ id: string } | null>(null);
  const [ask, setAsk] = useState<Ask | null>(null);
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
          <p className="lede">Admins can do everything. Managers run the factory and Settings but not people. Operators start and steer work. Viewers can only look.</p>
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
                const open = panel?.id === u.id;
                const lastAdmin = u.role === "admin" && !u.disabled && admins <= 1;
                return [
                  <tr key={u.id}>
                    <td>{u.name}{self && <span className="chip quiet" style={{ marginLeft: 8 }}>you</span>}</td>
                    <td className="wrap-any">{u.email}</td>
                    <td>
                      <RoleSelect label={`Role for ${u.name}`} value={u.role} disabled={self || busy === u.id || lastAdmin}
                        onChange={(r) => setAsk({
                          title: "Change this role?",
                          body: <><b>{u.name}</b> goes from {roleName(u.role)} to {roleName(r)}. {ROLES.find((x) => x.id === r)?.help}.</>,
                          confirm: `Make ${u.name.split(" ")[0]} ${aRole(r)}`,
                          run: () => change(u, { role: r }, `${u.name} is now ${aRole(r)}`),
                        })} />
                    </td>
                    <td>{u.disabled ? <span className="chip fail">Disabled</span> : <span className="chip pass">Active</span>}</td>
                    <td>{u.last_login ? ago(u.last_login) : <span className="faint">never</span>}</td>
                    <td>
                      <div className="row" style={{ flexWrap: "nowrap" }}>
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
                        <button className="btn small" disabled={self || lastAdmin} aria-label={`Remove ${u.name}`}
                          title={self ? "You cannot remove yourself" : undefined}
                          onClick={() => setAsk({
                            title: "Remove this account?",
                            body: <><b>{u.name}</b> ({u.email}) loses access at once. This cannot be undone.</>,
                            confirm: "Remove account",
                            danger: true,
                            run: () => run(u.id, () => del(`/api/users/${u.id}`), `${u.name} was removed`),
                          })}>Remove</button>
                      </div>
                    </td>
                  </tr>,
                  open && (
                    <tr key={`${u.id}-panel`} className="user-panel">
                      <td colSpan={6}>
                        {(
                          <form className="row" onSubmit={(e) => {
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
        <form className="row invite-form" onSubmit={(e) => {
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
                        onClick={() => setAsk({
                          title: "Revoke this invite?",
                          body: <>The code ending <b>{i.hint}</b> stops working at once.</>,
                          confirm: "Revoke invite",
                          danger: true,
                          run: () => run(i.id, () => del(`/api/invites/${i.id}`), "Invite revoked"),
                        })}>Revoke</button>
                    )}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <ConfirmDialog ask={ask} onClose={() => setAsk(null)} />
      <CreateDialog dialog={createRef} onCreated={(name) => { toast(`${name}'s account is ready`); reload(); }} />
    </div>
  );
}

function CreateDialog({ dialog, onCreated }: { dialog: React.RefObject<HTMLDialogElement>; onCreated: (name: string) => void }) {
  const [pw, setPw] = useState("");
  const [role, setRole] = useState<Role>("operator");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [sure, setSure] = useState<{ name: string; email: string } | null>(null); // second step: "are you sure?" before anything is created
  return (
    <dialog ref={dialog} aria-labelledby="create-title"
      onClick={(e) => { if (e.target === dialog.current) dialog.current?.close(); }}
      onClose={() => { setError(null); setPw(""); setSure(null); }}>
      <form method="dialog" onSubmit={async (e) => {
        e.preventDefault();
        const form = e.currentTarget;
        const fd = new FormData(form);
        if (!sure) { setSure({ name: String(fd.get("name")).trim(), email: String(fd.get("email")).trim() }); return; }
        setBusy(true);
        setError(null);
        try {
          await post("/api/users", { email: String(fd.get("email")).trim(), name: String(fd.get("name")).trim(), password: pw, role });
          dialog.current?.close();
          form.reset();
          setSure(null);
          onCreated(String(fd.get("name")));
        } catch (err) {
          setError(say(err));
        } finally {
          setBusy(false);
        }
      }}>
        <div className="dhead">
          <h2 id="create-title">{sure ? "Create this account?" : "Create account"}</h2>
          <p>{sure
            ? <>An account for <b>{sure.name}</b> ({sure.email}) is created as {aRole(role)}. They can sign in at once with the password you set.</>
            : "Make the account yourself and pass the password on. Or invite them and let them choose."}</p>
        </div>
        <div className="dbody">
          <div style={{ display: sure ? "none" : "grid", gap: 16 }}>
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
          </div>
          {error && <p className="error" role="alert" style={{ margin: 0 }}>{error}</p>}
          <div className="row" style={{ justifyContent: "flex-end" }}>
            <button type="button" className="btn ghost" onClick={() => (sure ? setSure(null) : dialog.current?.close())}>{sure ? "Back" : "Cancel"}</button>
            <button type="submit" className="btn primary" disabled={busy}>{busy ? "Creating…" : sure ? "Yes, create account" : "Create account"}</button>
          </div>
        </div>
      </form>
    </dialog>
  );
}
