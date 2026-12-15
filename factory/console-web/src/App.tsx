import { useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { LineState, post, useLine } from "./api";
import { Blueprint } from "./pages/Blueprint";
import { Runs } from "./pages/Runs";
import { Dashboard } from "./pages/Dashboard";
import { Scorers } from "./pages/Scorers";
import { Benchmarks } from "./pages/Benchmarks";
import { Definition } from "./pages/Definition";
import { ENTERING, Icon, type IconName } from "./ui";

export type Page = "blueprint" | "runs" | "dashboard" | "scorers" | "benchmarks" | "definition";
export type Go = (page: Page, ticket?: string) => void;

const PAGES: { id: Page; name: string; icon: IconName }[] = [
  { id: "blueprint", name: "The line", icon: "line" },
  { id: "runs", name: "Runs", icon: "runs" },
  { id: "dashboard", name: "Dashboard", icon: "dashboard" },
  { id: "scorers", name: "Scorers", icon: "scorers" },
  { id: "benchmarks", name: "Benchmarks", icon: "benchmarks" },
  { id: "definition", name: "Definition", icon: "definition" },
];

function parseHash(): { page: Page; ticket?: string } {
  const [p, t] = window.location.hash.replace(/^#\/?/, "").split("/");
  const page = (PAGES.find((x) => x.id === p)?.id ?? "blueprint") as Page;
  return { page, ticket: t ? decodeURIComponent(t) : undefined };
}

type Theme = "dark" | "light" | "auto";
function useTheme() {
  const [theme, setTheme] = useState<Theme>(() => {
    try {
      return (localStorage.getItem("theme") as Theme) || "light";
    } catch {
      return "light";
    }
  });
  useEffect(() => {
    const mq = window.matchMedia("(prefers-color-scheme: light)");
    const apply = () => {
      const t = theme === "auto" ? (mq.matches ? "light" : "dark") : theme;
      document.documentElement.dataset.theme = t;
      document.querySelector('meta[name="color-scheme"]')?.setAttribute("content", t);
    };
    apply();
    try {
      localStorage.setItem("theme", theme);
    } catch {
      /* private mode */
    }
    mq.addEventListener("change", apply);
    return () => mq.removeEventListener("change", apply);
  }, [theme]);
  // The choice is shared with the landing page: follow it when another tab changes it, or on coming Back to this page.
  useEffect(() => {
    const sync = () => {
      try {
        setTheme((localStorage.getItem("theme") as Theme) || "light");
      } catch {
        /* private mode */
      }
    };
    window.addEventListener("storage", sync);
    window.addEventListener("pageshow", sync);
    return () => {
      window.removeEventListener("storage", sync);
      window.removeEventListener("pageshow", sync);
    };
  }, []);
  return [theme, setTheme] as const;
}

export default function App() {
  const [{ page, ticket }, setRoute] = useState(parseHash);
  const { state, error } = useLine();
  const [toast, setToast] = useState<string | null>(null);
  const [theme, setTheme] = useTheme();
  const [entering, setEntering] = useState(ENTERING);
  const startRef = useRef<HTMLDialogElement>(null);
  const navRef = useRef<HTMLElement>(null);

  useEffect(() => {
    // Page changes cross-fade (View Transitions where the browser has them); the entrance never replays.
    const on = () => {
      const next = parseHash();
      const doc = document as Document & { startViewTransition?: (cb: () => void) => void };
      if (doc.startViewTransition && !window.matchMedia("(prefers-reduced-motion: reduce)").matches)
        doc.startViewTransition(() => flushSync(() => setRoute(next)));
      else setRoute(next);
    };
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => {
    if (!entering) return;
    const id = window.setTimeout(() => setEntering(false), 2400);
    return () => window.clearTimeout(id);
  }, [entering]);
  useEffect(() => {
    if (!toast) return;
    const id = window.setTimeout(() => setToast(null), 4600);
    return () => window.clearTimeout(id);
  }, [toast]);
  useEffect(() => {
    // On a phone the nav scrolls sideways: keep the current page in view.
    const cur = navRef.current?.querySelector<HTMLElement>('[aria-current="page"]');
    const nav = navRef.current;
    if (cur && nav && nav.scrollWidth > nav.clientWidth) nav.scrollLeft = cur.offsetLeft - (nav.clientWidth - cur.offsetWidth) / 2;
    window.scrollTo({ top: 0 });
  }, [page]);

  const go: Go = (p, t) => {
    window.location.hash = t ? `/${p}/${encodeURIComponent(t)}` : `/${p}`;
  };
  const start = () => startRef.current?.showModal();
  const v = state?.version;
  const current = PAGES.find((p) => p.id === page)!;
  const waiting = state?.waiting.length ?? 0;
  const live = !!state?.runner.alive && state.line === "running";

  return (
    <div className={`shell${entering ? " entering" : ""}`}>
      <a className="skip" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById("main")?.focus(); }}>Skip to content</a>
      <header className="top" data-shell>
        <div className="top-in">
          <a className="brand" href="/" aria-label="Software Factory, overview">
            <span className="mark" aria-hidden="true">
              <svg width="18" height="18" viewBox="0 0 20 20">
                <path d="M2 14h4.5L10 6l3.5 8H18" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
                <circle cx="10" cy="5.5" r="2.4" fill="var(--person)" />
              </svg>
            </span>
            <span className="word">Software Factory</span>
          </a>
          <nav className="nav" ref={navRef} aria-label="Pages">
            <a href="/"><Icon name="home" size={16} />Overview</a>
            {PAGES.map((p) => (
              <a key={p.id} href={`#/${p.id}`} aria-current={p.id === page ? "page" : undefined}>
                <Icon name={p.icon} size={16} />
                {p.name}
                {p.id === "runs" && waiting > 0 && (
                  <span className="count" title={`${waiting} ${waiting === 1 ? "ticket waits" : "tickets wait"} on a person`}>
                    <Icon name="person" size={11} />{waiting}<span className="sr"> waiting on a person</span>
                  </span>
                )}
              </a>
            ))}
          </nav>
          <div className="top-right">
            <div className="seg" role="group" aria-label="Theme">
              {([["light", "sun", "Day"], ["dark", "moon", "Night"], ["auto", "auto", "System"]] as const).map(([t, icon, name]) => (
                <button key={t} type="button" aria-pressed={theme === t} onClick={() => setTheme(t)} aria-label={`${name} theme`} title={`${name} theme`}>
                  <Icon name={icon} size={14} /><span>{name}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      </header>
      <div className="status-strip" data-shell>
        <div className="row status-row" role="status" aria-live="polite">
          <Runner state={state} error={error} />
          {state && <LineChip state={state} />}
          {state?.held.length ? <HoldChip held={state.held} onDone={setToast} /> : null}
          {state && !state.runner.alive && (
            <span className="stopped">
              <Icon name="terminal" size={14} />Nothing moves until the runner starts: <code>factory run</code> or <code>factory console --run</code>
            </span>
          )}
          {state && state.harness === "fake" && (
            <span className="chip quiet" title="Real model calls are off; outputs are scripted and priced at real rates">Scripted model</span>
          )}
        </div>
        <div className="actions">
          <LineToggle state={state} onDone={setToast} />
          <button className={`btn small${waiting || error ? "" : " primary"}`} onClick={start} disabled={!!error}
            title={error ? "The console can't reach the factory" : waiting ? `${waiting} tickets wait on a person first` : undefined}>
            <Icon name="plus" size={16} />
            Start a ticket
          </button>
        </div>
      </div>
      <main className="content" id="main" tabIndex={-1} aria-label={current.name}>
        {page === "blueprint" && <Blueprint version={v} go={go} now={state?.now} live={live} paused={state?.line === "paused"} start={start} />}
        {page === "runs" && <Runs version={v} go={go} selected={ticket} toast={setToast} now={state?.now} start={start} />}
        {page === "dashboard" && <Dashboard version={v} />}
        {page === "scorers" && <Scorers version={v} go={go} />}
        {page === "benchmarks" && <Benchmarks version={v} />}
        {page === "definition" && <Definition />}
      </main>
      <StartDialog dialog={startRef} onStarted={(msg, key) => { setToast(msg); if (key) go("blueprint"); }} />
      {toast && (
        <div className="toast" role="status">
          <Icon name="check" />
          <span>{toast}</span>
        </div>
      )}
    </div>
  );
}

function Runner({ state, error }: { state: LineState | null; error: string | null }) {
  if (error) return <span className="lamp down"><i />Console can't reach the factory</span>;
  if (!state) return <span className="lamp"><i />Connecting</span>;
  const live = state.runner.alive;
  const beat = state.runner.last_beat_s_ago;
  return (
    <span className={`lamp${live ? " live" : ""}`}
      title={live ? "The runner is ticking" : "Start it with: factory run (or factory console --run)"}>
      <i />
      {live ? <><b>Runner live</b>{beat !== null && beat < 90 ? <span className="faint">last beat {Math.round(beat)}s ago</span> : null}</> : <b>Runner stopped</b>}
    </span>
  );
}

function LineChip({ state }: { state: LineState }) {
  if (state.line === "paused") return <span className="chip person"><Icon name="pause" size={13} />Line paused</span>;
  if (!state.runner.alive) return <span className="chip quiet">Line idle</span>;
  return <span className="chip line">Line running</span>;
}

function HoldChip({ held, onDone }: { held: string[]; onDone: (m: string) => void }) {
  return (
    <span className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
      <span className="chip person"><Icon name="hold" size={13} />Held at {held.join(", ")}</span>
      <button className="btn small release"
        onClick={async () => {
          try {
            await post("/api/hold/release");
            onDone(`Released: tickets can move past ${held.join(", ")} again`);
          } catch (e) {
            onDone(String(e).replace(/^Error: /, ""));
          }
        }}>Release</button>
    </span>
  );
}

function LineToggle({ state, onDone }: { state: LineState | null; onDone: (m: string) => void }) {
  const [busy, setBusy] = useState(false);
  if (!state || (!state.runner.alive && state.line !== "paused")) return null; // nothing to pause without a runner
  const paused = state.line === "paused";
  return (
    <button
      className={`btn${paused ? " person" : ""}`}
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        try {
          await post(`/api/line/${paused ? "resume" : "pause"}`);
          onDone(paused ? "Line resumed" : "Line paused: no ticket moves until you resume");
        } catch (e) {
          onDone(String(e).replace(/^Error: /, ""));
        } finally {
          setBusy(false);
        }
      }}
    >
      <Icon name={paused ? "play" : "pause"} size={16} />
      {paused ? "Resume line" : "Pause line"}
    </button>
  );
}

function StartDialog({ dialog, onStarted }: { dialog: React.RefObject<HTMLDialogElement>; onStarted: (msg: string, key?: string) => void }) {
  const [mode, setMode] = useState<"key" | "new">("key");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <dialog ref={dialog} aria-labelledby="start-title"
      onClick={(e) => { if (e.target === dialog.current) dialog.current?.close(); }}
      onClose={() => setError(null)}>
      <form
        method="dialog"
        onSubmit={async (e) => {
          e.preventDefault();
          const fd = new FormData(e.currentTarget);
          setBusy(true);
          setError(null);
          try {
            const r = await post<{ key: string; title: string }>("/api/tickets",
              mode === "key"
                ? { key: String(fd.get("key")).trim().toUpperCase() }
                : { title: fd.get("title"), description: fd.get("description"), reporter: fd.get("reporter") || "creator" });
            dialog.current?.close();
            (e.target as HTMLFormElement).reset();
            onStarted(`${r.key} started: ${r.title}`, r.key);
          } catch (err) {
            setError(String(err).replace(/^Error: /, ""));
          } finally {
            setBusy(false);
          }
        }}
      >
        <div className="dhead">
          <h2 id="start-title">Start a ticket</h2>
          <p>The Factory Bot takes it, and the runner moves it within seconds.</p>
        </div>
        <div className="dbody">
        <div className="seg" role="group" aria-label="Ticket source" style={{ justifySelf: "start" }}>
          <button type="button" aria-pressed={mode === "key"} onClick={() => setMode("key")}>Existing ticket</button>
          <button type="button" aria-pressed={mode === "new"} onClick={() => setMode("new")}>New ticket</button>
        </div>
        {mode === "key" ? (
          <label>Ticket key<input type="text" name="key" placeholder="FACT-12" required autoFocus autoComplete="off" spellCheck={false}
            aria-invalid={error ? true : undefined} aria-describedby={error ? "start-error" : undefined} /></label>
        ) : (
          <>
            <label>Title<input type="text" name="title" required placeholder="Let people export their tasks as CSV" /></label>
            <label>Description<textarea name="description" rows={3} placeholder="What people should be able to do, and why" /></label>
            <label>Reporter<input type="text" name="reporter" placeholder="alice" autoComplete="off" /></label>
          </>
        )}
        {error && <p className="error" id="start-error" role="alert" style={{ margin: 0, textWrap: "pretty" }}>{error}</p>}
        {error && mode === "key" && (
          <button type="button" className="btn small ghost" style={{ justifySelf: "start" }} onClick={() => { setMode("new"); setError(null); }}>
            Create a new ticket instead
          </button>
        )}
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button type="button" className="btn ghost" onClick={() => dialog.current?.close()}>Cancel</button>
          <button type="submit" className="btn primary" disabled={busy}>{busy ? "Starting…" : "Start ticket"}</button>
        </div>
        </div>
      </form>
    </dialog>
  );
}
