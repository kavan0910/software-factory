import { useEffect, useRef } from "react";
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

/** The app's one header: brand, menu and theme, the same on every page. */
export function Header({ current, waiting, theme, setTheme }: Props) {
  const navRef = useRef<HTMLElement>(null);
  useEffect(() => {
    // On a phone the nav scrolls sideways: keep the current page in view.
    const nav = navRef.current;
    const cur = nav?.querySelector<HTMLElement>('[aria-current="page"]');
    if (cur && nav && nav.scrollWidth > nav.clientWidth) nav.scrollLeft = cur.offsetLeft - (nav.clientWidth - cur.offsetWidth) / 2;
  }, [current]);
  return (
    <header className="top" data-shell>
      <div className="top-in">
        <a className="brand" href="/" aria-label="Software Factory, overview">
          <Mark />
          <span className="word">Software Factory</span>
        </a>
        <nav className="nav" ref={navRef} aria-label="Pages">
          <a href="/" aria-current={current === "overview" ? "page" : undefined}>
            <Icon name="home" size={16} />
            Overview
          </a>
          {PAGES.map((p) => (
            <a key={p.id} href={`/console/#/${p.id}`} aria-current={p.id === current ? "page" : undefined}>
              <Icon name={p.icon} size={16} />
              {p.name}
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
        <div className="top-right">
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
  );
}
