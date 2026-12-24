import { useEffect, useRef, useState } from "react";
import { LayoutGroup, motion } from "motion/react";
import { post, say, type LineState } from "./api";
import { Avatar, projectRoleName, roleHelp, roleName, useAuth } from "./auth";
import { PAGES, type Group, type Page } from "./routes";
import { station } from "./stations";
import type { Theme } from "./theme";
import { GLIDE, Icon, Popover, Seg, plain } from "./ui";

export function Mark({ size = 18 }: { size?: number }) {
  // the line rising to a station, and the person who acts there (orange)
  return (
    <span className="mark" aria-hidden="true">
      <svg width={size} height={size} viewBox="0 0 20 20">
        <path d="M2 14h4.5L10 6l3.5 8H18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
        <circle cx="10" cy="5.5" r="2.4" fill="var(--person)" />
      </svg>
    </span>
  );
}

const WIDE = "(min-width: 900px)";
const RAIL_KEY = "factory.side";
const GROUPS: Group[] = ["Work", "Measure", "Set up"];
const MOD = /Mac|iPhone|iPad/.test(navigator.platform) ? "⌘K" : "Ctrl K";

/** True while the viewport matches `query`; the sidebar is a rail or a drawer depending on it. */
function useMedia(query: string) {
  const [on, setOn] = useState(() => window.matchMedia(query).matches);
  useEffect(() => {
    const m = window.matchMedia(query);
    const f = () => setOn(m.matches);
    m.addEventListener("change", f);
    return () => m.removeEventListener("change", f);
  }, [query]);
  return on;
}

/** The pages this person may open: a page is listed only when the server would answer it. */
export function usePages() {
  const { me, user, can, projects } = useAuth();
  return PAGES.filter((p) =>
    (p.id === "knowledge" || p.id === "system") && !me?.parts.knowledge ? false
    : p.id === "security" && !me?.parts.security ? false
    : p.id === "users" ? !!user && can.admin
    : p.id === "benchmarks" || p.id === "definition" ? can.admin
    : p.id === "security" || p.id === "knowledge" || p.id === "system" ? can.admin || projects.length > 0
    : p.id === "settings" ? can.settings
    : true);
}

type Props = {
  current: Page; waiting: number; theme: Theme; setTheme: (t: Theme) => void; state: LineState | null; error: string | null;
  start?: () => void; search: () => void; toast: (m: string, bad?: boolean) => void;
};

/** The app's one piece of chrome: a sidebar with the way in (start, search), the pages in three groups, and at its foot
    the factory's pulse and the account. Wide screens: open, or folded to an icon rail (remembered). Phones: a slim bar
    on top and the same sidebar as a drawer, which closes on a pick, Escape or a tap outside. */
export function Header({ current, waiting, theme, setTheme, state, error, start, search, toast }: Props) {
  const wide = useMedia(WIDE);
  const [rail, setRail] = useState(() => localStorage.getItem(RAIL_KEY) === "rail");
  const [open, setOpen] = useState(false);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const side = useRef<HTMLElement>(null);
  const pages = usePages();
  const folded = wide && rail;

  // the layout reads the width of the menu from the document
  useEffect(() => {
    document.documentElement.dataset.side = folded ? "rail" : "full";
    return () => { delete document.documentElement.dataset.side; };
  }, [folded]);
  useEffect(() => setOpen(false), [current, wide]); // picking a page, or growing past the breakpoint, closes the drawer
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); toggleRef.current?.focus(); } };
    document.addEventListener("keydown", esc);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    side.current?.querySelector<HTMLElement>(".side-close")?.focus();
    return () => { document.removeEventListener("keydown", esc); document.body.style.overflow = prev; };
  }, [open]);

  const fold = () => {
    const next = !rail;
    setRail(next);
    localStorage.setItem(RAIL_KEY, next ? "rail" : "full");
  };

  return (
    <>
      <header className="topbar">
        <button ref={toggleRef} type="button" className="iconbtn" onClick={() => setOpen(true)} aria-expanded={open} aria-controls="side" aria-label="Open the menu"><Icon name="menu" size={20} /></button>
        <a className="brand" href="/" aria-label="Software Factory, overview"><Mark /></a>
        <span className="grow" />
        {!wide && <Pulse state={state} error={error} toast={toast} compact />}
        <button type="button" className="iconbtn" onClick={search} aria-label="Search"><Icon name="search" size={20} /></button>
        {start && <button type="button" className="iconbtn filled" onClick={start} disabled={!!error} aria-label="Start a ticket"><Icon name="plus" size={20} /></button>}
      </header>
      <div className="side-scrim" data-open={open} onClick={() => setOpen(false)} aria-hidden="true" />
      <aside id="side" className="side" ref={side} data-open={open} aria-label="Menu">
        <div className="side-head">
          <a className="brand" href="/" aria-label="Software Factory, overview"><Mark /><span className="side-label">Software Factory</span></a>
          {wide
            ? <button type="button" className="iconbtn side-fold" onClick={fold} aria-expanded={!rail} aria-controls="side" aria-label={rail ? "Expand the menu" : "Collapse the menu"} title={rail ? "Expand the menu" : "Collapse the menu"}><Icon name="side" size={18} /></button>
            : <button type="button" className="iconbtn side-close" onClick={() => { setOpen(false); toggleRef.current?.focus(); }} aria-label="Close the menu"><Icon name="x" size={18} /></button>}
        </div>
        {start && (
          <button type="button" className="side-start" onClick={() => { setOpen(false); start(); }} disabled={!!error} title={error ? "The console can't reach the factory" : "Start a ticket"}>
            <Icon name="plus" size={18} /><span className="side-label">Start a ticket</span>
          </button>
        )}
        <button type="button" className="side-item" onClick={() => { setOpen(false); search(); }} title={`Search (${MOD})`}>
          <Icon name="search" size={18} /><span className="side-label">Search</span><kbd className="side-label" aria-hidden="true">{MOD}</kbd>
        </button>
        <nav className="side-nav" aria-label="Pages">
          <LayoutGroup id="app-nav">
            {GROUPS.map((g) => {
              const list = pages.filter((p) => p.group === g);
              return list.length > 0 && (
                <div key={g} role="group" aria-label={g}>
                  <p aria-hidden="true"><span className="side-label">{g}</span></p>
                  {list.map((p) => (
                    <a key={p.id} className="side-item" href={`/console/#/${p.id}`} aria-current={p.id === current ? "page" : undefined} title={folded ? p.name : undefined}>
                      {p.id === current && <motion.span layoutId="nav-ink" className="nav-ink" transition={GLIDE} />}
                      <Icon name={p.icon} size={18} />
                      <span className="side-label">{p.name}</span>
                      {p.id === "blueprint" && waiting > 0 && <motion.span key={waiting} className="side-count" initial={{ scale: 0.7 }} animate={{ scale: 1 }} transition={GLIDE}>{waiting}<span className="sr"> waiting on a person</span></motion.span>}
                    </a>
                  ))}
                </div>
              );
            })}
          </LayoutGroup>
        </nav>
        <div className="side-foot">
          {wide && <Pulse state={state} error={error} toast={toast} />}
          <Account theme={theme} setTheme={setTheme} />
        </div>
      </aside>
    </>
  );
}

/** The factory's state in one word, everywhere. What it means, and the switch that stops the line, sit behind it. */
function Pulse({ state, error, toast, compact }: { state: LineState | null; error: string | null; toast: Props["toast"]; compact?: boolean }) {
  const { can } = useAuth();
  const live = !!state?.runner.alive;
  const paused = state?.line === "paused";
  const held = state?.held ?? [];
  const [tone, word] = error ? ["down", "Can't reach the factory"] : !state ? ["", "Connecting"]
    : paused ? ["person", "Line paused"] : held.length ? ["person", `Held at ${held.map(station).join(", ")}`]
    : live ? ["live", "Runner live"] : ["", "Runner stopped"];
  return (
    <Popover label="Factory status" className="pulse" place={compact ? "down" : "up"}
      button={(p) => (
        <button type="button" className={compact ? "iconbtn" : "side-item"} {...p} aria-label={compact ? `Factory status: ${word}` : undefined} title={compact ? undefined : word}>
          <span className={`lamp ${tone}`} aria-hidden="true"><i /></span>{!compact && <span className="side-label cut">{word}</span>}
        </button>
      )}>
      {(close) => (
        <div className="stack">
          <div>
            <h3>{word}</h3>
            <p className="muted">
              {error ? plain(error) : !state ? "Asking the factory for its state." : live ? "Tickets move on their own, and stop at every gate a person owns." : <>Nothing moves until the runner starts. Start it with <code>factory console --run</code></>}
            </p>
          </div>
          {state?.byo && <p className="faint">Agent calls use the API key you added in Settings.</p>}
          {state?.harness === "fake" && <p className="faint">Real model calls are off: outputs are scripted.</p>}
          <LineControls state={state} toast={toast} settings={can.settings} done={close} />
        </div>
      )}
    </Popover>
  );
}

/** Pause or resume the line, and release a held station. Used in the status panel and in the notice on The line. */
export function LineControls({ state, toast, settings, done, only }: { state: LineState | null; toast: Props["toast"]; settings: boolean; done?: () => void; only?: "line" | "held" }) {
  const [busy, setBusy] = useState(false);
  if (!state || !settings) return null;
  const paused = state.line === "paused";
  const act = async (path: string, msg: string) => {
    setBusy(true);
    try { await post(path); toast(msg); done?.(); } catch (e) { toast(say(e), true); } finally { setBusy(false); }
  };
  const held = only !== "line" && state.held.length > 0;
  const line = only !== "held" && (state.runner.alive || paused); // nothing to pause without a runner
  if (!held && !line) return null;
  return (
    <div className="row">
      {held && <button type="button" className="btn small" disabled={busy} onClick={() => act("/api/hold/release", `Released: tickets can move past ${state.held.map(station).join(", ")} again`)}>Release {state.held.map(station).join(", ")}</button>}
      {line && (
        <button type="button" className={`btn small${paused ? " primary" : ""}`} disabled={busy}
          onClick={() => act(`/api/line/${paused ? "resume" : "pause"}`, paused ? "Line resumed" : "Line paused: no ticket moves until you resume")}>
          <Icon name={paused ? "play" : "pause"} size={15} />{paused ? "Resume line" : "Pause line"}
        </button>
      )}
    </div>
  );
}

/** Who is signed in (or that nobody has to), the theme, and the way out. */
function Account({ theme, setTheme }: { theme: Theme; setTheme: (t: Theme) => void }) {
  const { me, user, can, signOut, projects } = useAuth();
  const name = user ? user.name || user.email : "Local mode";
  return (
    <Popover label="Account" className="account"
      button={(p) => (
        <button type="button" className="side-item" {...p} title={name}>
          {user ? <Avatar name={user.name} email={user.email} size={24} /> : <Icon name="person" size={18} />}
          <span className="side-label cut">{name}</span>
          <Icon name="chevron" size={14} />
        </button>
      )}>
      {(close) => (
        <div className="stack">
          {user ? (
            <div className="who">
              <Avatar name={user.name} email={user.email} size={40} you />
              <div className="grow"><h3 className="wrap-any">{user.name || user.email}</h3><p className="faint wrap-any">{user.email}</p></div>
            </div>
          ) : (
            <div><h3>Local mode</h3><p className="muted">No accounts yet: anyone who can open this page can change everything.</p></div>
          )}
          {user && <p className="muted"><b>{roleName(user.role)}.</b> {roleHelp(user.role)}.</p>}
          {user && user.role !== "admin" && projects.length > 0 && (
            <ul className="mine" aria-label="Your projects">
              {projects.map((p) => <li key={p.id}><span className="cut">{p.name}</span><span className="faint">{projectRoleName(p.role)}</span></li>)}
            </ul>
          )}
          <Seg label="Theme" value={theme} onChange={setTheme} options={[
            { id: "light", name: "Day theme", label: <><Icon name="sun" size={15} />Day</> },
            { id: "dark", name: "Night theme", label: <><Icon name="moon" size={15} />Night</> },
            { id: "auto", name: "System theme", label: <><Icon name="auto" size={15} />System</> },
          ]} />
          {user ? <button type="button" className="btn small" onClick={signOut}><Icon name="logout" size={15} />Sign out</button>
            : me && !me.auth_required && can.admin && <a className="btn small" href="/console/#/settings" onClick={close}>Set up accounts</a>}
        </div>
      )}
    </Popover>
  );
}
