import { useEffect, useRef, useState } from "react";
import { Avatar, projectRoleName, roleHelp, roleName, useAuth } from "./auth";
import { PAGES, type Page } from "./routes";
import type { Theme } from "./theme";
import { Icon } from "./ui";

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

type Props = { current: Page | "overview"; waiting: number; theme: Theme; setTheme: (t: Theme) => void };

const WIDE = "(min-width: 900px)";
const RAIL_KEY = "factory.side";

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

/** The console's chrome: a slim top bar (menu button, brand, theme, account) and the page menu down the left side.
    On a wide screen the menu is open or folded to an icon rail (remembered); on a phone it is a drawer that slides in
    over the page, closes when you pick a page, press Escape or tap outside, and holds the page still while it is open. */
export function Header({ current, waiting, theme, setTheme }: Props) {
  const wide = useMedia(WIDE);
  const [rail, setRail] = useState(() => localStorage.getItem(RAIL_KEY) === "rail");
  const [open, setOpen] = useState(false);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const { me, user, can } = useAuth();
  // A page is listed only when the server would answer it: the whole-factory pages are for admins (and managers).
  const seesPage = (id: string) =>
    id === "users" ? !!user && can.admin
    : id === "benchmarks" || id === "definition" ? can.admin
    : id === "knowledge" || id === "settings" ? can.settings
    : true;
  const pages = PAGES.filter((p) => seesPage(p.id));

  // the layout reads the width of the menu from the document
  useEffect(() => {
    document.documentElement.dataset.side = wide && rail ? "rail" : "full";
    return () => { delete document.documentElement.dataset.side; };
  }, [wide, rail]);
  useEffect(() => setOpen(false), [current, wide]); // picking a page, or growing past the breakpoint, closes the drawer
  useEffect(() => {
    if (!open) return;
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); toggleRef.current?.focus(); } };
    document.addEventListener("keydown", esc);
    const prev = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => { document.removeEventListener("keydown", esc); document.body.style.overflow = prev; };
  }, [open]);

  const toggle = () => {
    if (wide) {
      const next = !rail;
      setRail(next);
      localStorage.setItem(RAIL_KEY, next ? "rail" : "full");
    } else setOpen((o) => !o);
  };
  const expanded = wide ? !rail : open;

  return (
    <>
      <header className="top app-top" data-shell>
        <div className="top-in">
          <button ref={toggleRef} type="button" className="side-toggle" onClick={toggle} aria-expanded={expanded} aria-controls="side"
            aria-label={wide ? (rail ? "Expand the menu" : "Collapse the menu") : open ? "Close the menu" : "Open the menu"}>
            <Icon name="menu" size={18} />
          </button>
          <a className="brand" href="/" aria-label="Software Factory, overview">
            <Mark />
            <span className="word">Software Factory</span>
          </a>
          <div className="top-right">
            {user ? <UserMenu /> : me && !me.auth_required && can.admin && (
              <a className="setup-link" href="/console/#/settings" title="Add sign-in accounts for your team">Set up accounts</a>
            )}
            <div className="seg" role="group" aria-label="Theme">
              {([["light", "sun", "Day"], ["dark", "moon", "Night"], ["auto", "auto", "System"]] as const).map(([t, icon, name]) => (
                <button key={t} type="button" aria-pressed={theme === t} onClick={() => setTheme(t)} aria-label={`${name} theme`} title={`${name} theme`}>
                  <Icon name={icon} size={14} />
                  <span>{name}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      </header>
      <div className="side-scrim" data-open={open} onClick={() => setOpen(false)} aria-hidden="true" />
      <aside id="side" className="side" data-shell data-open={open} aria-label="Menu">
        <div className="side-head">
          <a className="brand" href="/" aria-label="Software Factory, overview"><Mark /><span className="word">Software Factory</span></a>
          <button type="button" className="side-close" onClick={() => setOpen(false)} aria-label="Close the menu"><Icon name="x" size={18} /></button>
        </div>
        <nav className="side-nav" aria-label="Pages">
          {pages.map((p) => (
            <a key={p.id} href={`/console/#/${p.id}`} aria-current={p.id === current ? "page" : undefined} title={p.name}>
              <Icon name={p.icon} size={18} />
              <span className="side-label">{p.name}</span>
              {p.id === "runs" && waiting > 0 && (
                <span className="count" title={`${waiting} ${waiting === 1 ? "ticket waits" : "tickets wait"} on a person`}>
                  <Icon name="person" size={11} />
                  {waiting}
                  <span className="sr"> waiting on a person</span>
                </span>
              )}
            </a>
          ))}
        </nav>
      </aside>
    </>
  );
}

/** Who is signed in, and the way out. */
function UserMenu() {
  const { user, signOut, projects } = useAuth();
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { setOpen(false); box.current?.querySelector<HTMLElement>("button")?.focus(); } };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc); };
  }, [open]);
  if (!user) return null;
  return (
    <div className="usermenu" ref={box}>
      <button type="button" className="btn small usertrigger" aria-expanded={open} aria-controls="user-pop" aria-haspopup="true" onClick={() => setOpen(!open)}>
        <Avatar name={user.name} email={user.email} size={22} />
        <span className="un">{user.name || user.email}</span>
        <Icon name="chevron" size={14} />
      </button>
      {open && (
        <div className="user-pop" id="user-pop" role="group" aria-label="Account">
          <div className="up-who">
            <Avatar name={user.name} email={user.email} size={44} you />
            <div>
              <b>{user.name || user.email}</b>
              <span title={user.email}>{user.email}</span>
            </div>
          </div>
          <div className="up-role">
            <span className="chip role" data-role={user.role}>{roleName(user.role)}</span>
            <p>{roleHelp(user.role)}.</p>
            {user.role !== "admin" && projects.length > 0 && (
              <ul className="up-projects" aria-label="Your projects">
                {projects.map((p) => <li key={p.id}><span>{p.name}</span><span className="faint">{projectRoleName(p.role)}</span></li>)}
              </ul>
            )}
          </div>
          <button type="button" className="up-out" autoFocus onClick={signOut}>
            <Icon name="logout" size={16} />Sign out
          </button>
        </div>
      )}
    </div>
  );
}
