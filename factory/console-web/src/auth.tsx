import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { get, post, say } from "./api";
import { Mark } from "./header";

export type Role = "admin" | "manager" | "operator" | "viewer";
export type User = { id: string; email: string; name: string; role: Role };
export type MyProject = { id: string; name: string; role: ProjectRole | null };
export type Me = { auth_required: boolean; setup_needed: boolean; user: User | null; can: { write: boolean; admin: boolean; settings: boolean }; projects: MyProject[]; parts: { knowledge: boolean; security: boolean } };

type Auth = {
  me: Me | null;
  error: string | null;
  user: User | null;
  can: Me["can"];
  projects: MyProject[];
  /** Replace the session state with a me-shaped reply (sign-in, setup and sign-up all return one). */
  set: (m: Me) => void;
  refresh: () => Promise<void>;
  signOut: () => Promise<void>;
};

const NONE = { write: false, admin: false, settings: false };
const Ctx = createContext<Auth | null>(null);

export function useAuth(): Auth {
  const c = useContext(Ctx);
  if (!c) throw new Error("useAuth outside AuthProvider");
  return c;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);
  const refresh = useCallback(async () => {
    try {
      setMe(await get<Me>("/api/auth/me"));
      setError(null);
    } catch (e) {
      setError(say(e));
    }
  }, []);
  useEffect(() => {
    refresh();
    // any /api call that comes back 401 means the session is gone
    const gone = () => setMe((m) => (m && m.auth_required ? { ...m, user: null, can: NONE } : m));
    window.addEventListener("factory:unauth", gone);
    return () => window.removeEventListener("factory:unauth", gone);
  }, [refresh]);
  const signOut = useCallback(async () => {
    try {
      await post("/api/auth/logout");
    } finally {
      await refresh();
    }
  }, [refresh]);
  const value = useMemo<Auth>(
    () => ({ me, error, user: me?.user ?? null, can: me?.can ?? NONE, projects: me?.projects ?? [], set: setMe, refresh, signOut }),
    [me, error, refresh, signOut],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

/** What an account is. Almost everything a person may do is decided by their role in each project (PROJECT_ROLES);
    the account only says whether they run the whole factory (admin), own its settings (manager) or are a member. An old
    "operator" account is a member too: the projects say what it may do. */
export const ROLES: { id: Role; name: string; help: string }[] = [
  { id: "admin", name: "Admin", help: "Sees and manages every project, repo and account" },
  { id: "manager", name: "Manager", help: "Owns API keys and integrations, and works in the projects they are added to" },
  { id: "viewer", name: "Member", help: "Works only in the projects they are added to" },
];
export const accountKind = (r: string): Role => (r === "operator" ? "viewer" : (r as Role));
export const roleName = (r: string) => ROLES.find((x) => x.id === accountKind(r))?.name ?? r;
export const roleHelp = (r: string) => ROLES.find((x) => x.id === accountKind(r))?.help ?? "";
export const aRole = (r: string) => (/^[aeiou]/i.test(roleName(r)) ? "an " : "a ") + roleName(r);

export type ProjectRole = "manager" | "operator" | "viewer";
export const PROJECT_ROLES: { id: ProjectRole; name: string; help: string }[] = [
  { id: "manager", name: "Manager", help: "Runs the project and who is in it" },
  { id: "operator", name: "Operator", help: "Starts, steers and approves tickets" },
  { id: "viewer", name: "Viewer", help: "Can look, not change" },
];
export const projectRoleName = (r: string | null | undefined) => PROJECT_ROLES.find((x) => x.id === r)?.name ?? "";

/** Two letters from a name (or the start of an email), for the avatar. */
export const initials = (name: string, email = "") => {
  const words = (name || email.split("@")[0] || "?").split(/[\s._-]+/).filter(Boolean);
  return ((words[0]?.[0] ?? "?") + (words.length > 1 ? words[words.length - 1][0] : "")).toUpperCase();
};

export function Avatar({ name, email, size = 36, you = false }: { name: string; email?: string; size?: number; you?: boolean }) {
  return (
    <span className={`avatar${you ? " you" : ""}`} style={{ width: size, height: size, fontSize: Math.round(size * 0.38) }} aria-hidden="true">
      {initials(name, email)}
    </span>
  );
}

/** What the console shows to someone who may not see a page. */
export function NotInUse() {
  return (
    <div className="empty" role="status">
      <h1>Not in use</h1>
      <p>This factory runs without this part, so there is nothing to show here. factory.yaml says which part it uses.</p>
    </div>
  );
}

export function AdminsOnly({ settings = false }: { settings?: boolean }) {
  return (
    <div className="empty" role="status">
      <h1>{settings ? "Admins and managers only" : "Admins only"}</h1>
      <p>{settings ? "Settings are for admins and managers." : "This page is for administrators."} Ask an admin if you need a change here.</p>
    </div>
  );
}

/** Generate a password people can read out: no look-alike characters. */
export function generatePassword(len = 16) {
  const chars = "abcdefghijkmnopqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789";
  const buf = crypto.getRandomValues(new Uint32Array(len));
  return Array.from(buf, (n) => chars[n % chars.length]).join("");
}

function Frame({ title, lede, children, footer }: { title: string; lede: string; children: ReactNode; footer?: ReactNode }) {
  return (
    <main className="auth" aria-labelledby="auth-title">
      <a className="auth-brand" href="/" aria-label="Software Factory, overview">
        <Mark size={20} />
        <span>Software Factory</span>
      </a>
      <section className="card auth-card">
        <h1 id="auth-title" tabIndex={-1}>{title}</h1>
        <p className="muted">{lede}</p>
        {children}
      </section>
      {footer && <p className="auth-foot">{footer}</p>}
    </main>
  );
}

type FieldProps = { label: string; name: string; type?: string; autoComplete?: string; hint?: string; required?: boolean; autoFocus?: boolean; minLength?: number };
function Field({ label, name, type = "text", autoComplete, hint, required = true, autoFocus, minLength }: FieldProps) {
  const hid = `${name}-hint`;
  return (
    <label className="field">
      <span>{label}</span>
      <input name={name} type={type} required={required} autoFocus={autoFocus} minLength={minLength}
        autoComplete={autoComplete} spellCheck={false} aria-describedby={hint ? hid : undefined}
        autoCapitalize={type === "email" || type === "password" ? "none" : undefined} />
      {hint && <small id={hid}>{hint}</small>}
    </label>
  );
}

/** One form, three screens: it posts the fields and takes the me-shaped reply. */
function AuthForm({ path, submit, fields, extra, onDone }: { path: string; submit: string; fields: ReactNode; extra?: (fd: FormData) => Record<string, unknown>; onDone: (m: Me) => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const errRef = useRef<HTMLParagraphElement>(null);
  return (
    <form
      className="form"
      onSubmit={async (e) => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget);
        const body: Record<string, unknown> = {};
        fd.forEach((v, k) => { const t = String(v).trim(); if (k === "password") body[k] = String(v); else if (t || k !== "setup_token") body[k] = t; });
        if (extra) Object.assign(body, extra(fd));
        setBusy(true);
        setError(null);
        try {
          onDone(await post<Me>(path, body));
        } catch (err) {
          setError(say(err));
          requestAnimationFrame(() => errRef.current?.focus());
        } finally {
          setBusy(false);
        }
      }}
    >
      {fields}
      {error && <p className="error" role="alert" tabIndex={-1} ref={errRef}>{error}</p>}
      <button type="submit" className="btn primary" disabled={busy}>{busy ? "One moment…" : submit}</button>
    </form>
  );
}

export function SetupScreen({ onSkip }: { onSkip?: () => void }) {
  const { set } = useAuth();
  return (
    <Frame title="Create the admin account" lede="This is the first account, so it can see and change everything. You can invite other people afterwards."
      footer={onSkip ? <button type="button" className="link" onClick={onSkip}>Not now, keep using the console without accounts</button> : null}>
      <AuthForm path="/api/auth/setup" submit="Create the admin account" onDone={(m) => { set(m); window.location.hash = "/blueprint"; }}
        fields={<>
          <Field label="Email" name="email" type="email" autoComplete="email" autoFocus />
          <Field label="Your name" name="name" autoComplete="name" />
          <Field label="Password" name="password" type="password" autoComplete="new-password" minLength={10} hint="At least 10 characters." />
          <Field label="Setup token" hint="Only if the server printed one when it started." name="setup_token" autoComplete="off" required={false} />
        </>} />
    </Frame>
  );
}

export function LoginScreen() {
  const { set } = useAuth();
  return (
    <Frame title="Sign in" lede="Sign in to the Software Factory console."
      footer={<a href="/console/#/join">Have an invite code?</a>}>
      <AuthForm path="/api/auth/login" submit="Sign in" onDone={set}
        fields={<>
          <Field label="Email" name="email" type="email" autoComplete="username" autoFocus />
          <Field label="Password" name="password" type="password" autoComplete="current-password" />
        </>} />
    </Frame>
  );
}

export function JoinScreen() {
  const { set } = useAuth();
  return (
    <Frame title="Join with an invite code" lede="Enter the code an admin gave you (it looks like K7QM-4XPA) and choose your password."
      footer={<a href="/console/#/blueprint">Already have an account? Sign in</a>}>
      <AuthForm path="/api/auth/signup" submit="Create my account" onDone={(m) => { set(m); window.location.hash = "/blueprint"; }}
        fields={<>
          <Field label="Invite code" name="code" autoComplete="off" autoFocus />
          <Field label="Email" name="email" type="email" autoComplete="email" />
          <Field label="Your name" name="name" autoComplete="name" />
          <Field label="Password" name="password" type="password" autoComplete="new-password" minLength={10} hint="At least 10 characters." />
        </>} />
    </Frame>
  );
}

/** Wraps the console: it draws only once the server has said who is asking. */
export function AuthGate({ join, setup, children }: { join?: boolean; setup?: boolean; children: ReactNode }) {
  const { me, error, refresh, user } = useAuth();
  if (!me)
    return (
      <main className="auth">
        {error ? (
          <section className="card auth-card" role="alert">
            <h1>The console can't reach the factory</h1>
            <p className="faint">{error}</p>
            <button className="btn" onClick={refresh}>Try again</button>
          </section>
        ) : (
          <p className="faint" role="status">Loading…</p>
        )}
      </main>
    );
  if (user) return <>{children}</>;
  // Open local mode has no accounts and never blocks; its owner can ask for the setup screen (#/setup) on purpose.
  if (me.setup_needed && (me.auth_required || setup))
    return <SetupScreen onSkip={me.auth_required ? undefined : () => { window.location.hash = "/settings"; }} />;
  if (me.auth_required) return join ? <JoinScreen /> : <LoginScreen />;
  return <>{children}</>;
}
