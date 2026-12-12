import { useEffect, useRef, useState } from "react";
import { LineState, post, useLine } from "./api";
import { Blueprint } from "./pages/Blueprint";
import { Runs } from "./pages/Runs";
import { Dashboard } from "./pages/Dashboard";
import { Scorers } from "./pages/Scorers";
import { Benchmarks } from "./pages/Benchmarks";
import { Definition } from "./pages/Definition";

export type Page = "blueprint" | "runs" | "dashboard" | "scorers" | "benchmarks" | "definition";
export type Go = (page: Page, ticket?: string) => void;

const PAGES: { id: Page; name: string; icon: JSX.Element }[] = [
  { id: "blueprint", name: "The line", icon: <Icon d="M3 12h4l3-7 4 14 3-7h4" /> },
  { id: "runs", name: "Runs", icon: <Icon d="M4 6h16M4 12h16M4 18h10" /> },
  { id: "dashboard", name: "Dashboard", icon: <Icon d="M4 20V10M10 20V4M16 20v-7M22 20H2" /> },
  { id: "scorers", name: "Scorers", icon: <Icon d="M5 13l4 4L19 7" /> },
  { id: "benchmarks", name: "Benchmarks", icon: <Icon d="M4 20l5-6 4 3 7-9M20 8V4h-4" /> },
  { id: "definition", name: "Definition", icon: <Icon d="M8 4H5v16h3M16 4h3v16h-3M10 9h4M10 15h4" /> },
];

export function Icon({ d, size = 18 }: { d: string; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.8}
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={d} />
    </svg>
  );
}

function parseHash(): { page: Page; ticket?: string } {
  const [p, t] = window.location.hash.replace(/^#\/?/, "").split("/");
  const page = (PAGES.find((x) => x.id === p)?.id ?? "blueprint") as Page;
  return { page, ticket: t ? decodeURIComponent(t) : undefined };
}

export default function App() {
  const [{ page, ticket }, setRoute] = useState(parseHash);
  const { state, error } = useLine();
  const [toast, setToast] = useState<string | null>(null);
  const startRef = useRef<HTMLDialogElement>(null);

  useEffect(() => {
    const on = () => setRoute(parseHash());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => {
    if (!toast) return;
    const id = window.setTimeout(() => setToast(null), 4200);
    return () => window.clearTimeout(id);
  }, [toast]);

  const go: Go = (p, t) => {
    window.location.hash = t ? `/${p}/${encodeURIComponent(t)}` : `/${p}`;
  };
  const v = state?.version;
  const current = PAGES.find((p) => p.id === page)!;

  return (
    <div className="shell">
      <aside className="rail" aria-label="Console">
        <div className="brand">
          <svg width="26" height="26" viewBox="0 0 26 26" aria-hidden="true">
            <path d="M3 18h6l4-10 4 10h6" fill="none" stroke="var(--line)" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
            <circle cx="13" cy="8" r="2.6" fill="var(--bg)" stroke="var(--person)" strokeWidth="2" />
          </svg>
          <div>
            Software Factory
            <small>console</small>
          </div>
        </div>
        <nav className="nav">
          {PAGES.map((p) => (
            <button key={p.id} aria-current={p.id === page ? "page" : undefined} onClick={() => go(p.id)}>
              {p.icon}
              {p.name}
            </button>
          ))}
        </nav>
        <div className="rail-foot">
          Amber means a person acts. The factory never merges its own pull requests.
        </div>
      </aside>
      <div className="main">
        <header className="topbar">
          <div className="status">
          <Runner state={state} error={error} />
          {state && <LineChip state={state} />}
          {state?.held.length ? <HoldChip held={state.held} onDone={setToast} /> : null}
          {state && state.harness === "fake" && (
            <span className="chip quiet" title="Real model calls are off; outputs are scripted and priced at real rates">
              Scripted model
            </span>
          )}
          </div>
          <div className="actions">
          <LineToggle state={state} onDone={setToast} />
          <button className={`btn${state?.waiting.length ? "" : " primary"}`} onClick={() => startRef.current?.showModal()}
            title={state?.waiting.length ? `${state.waiting.length} tickets wait on a person first` : undefined}>
            <Icon d="M12 5v14M5 12h14" size={16} />
            Start a ticket
          </button>
          </div>
        </header>
        {state && !state.runner.alive && (
          <div className="banner" role="status">
            <b>The runner is stopped</b>, so nothing on the line moves. Start it in a terminal with{" "}
            <code>factory run</code>, or run the console with <code>factory console --run</code>.
          </div>
        )}
        <main className="content" id="main" aria-label={current.name}>
          {page === "blueprint" && <Blueprint version={v} go={go} now={state?.now} />}
          {page === "runs" && <Runs version={v} go={go} selected={ticket} toast={setToast} now={state?.now} />}
          {page === "dashboard" && <Dashboard version={v} />}
          {page === "scorers" && <Scorers version={v} go={go} />}
          {page === "benchmarks" && <Benchmarks version={v} />}
          {page === "definition" && <Definition />}
        </main>
      </div>
      <StartDialog dialog={startRef} onStarted={(msg, key) => { setToast(msg); if (key) go("blueprint"); }} />
      {toast && <div className="toast" role="status">{toast}</div>}
    </div>
  );
}

function Runner({ state, error }: { state: LineState | null; error: string | null }) {
  if (error) return <span className="lamp"><i style={{ background: "var(--fail)" }} />Console can't reach the factory</span>;
  if (!state) return <span className="lamp"><i />Connecting…</span>;
  const live = state.runner.alive;
  return (
    <span className={`lamp${live ? " live" : ""}`} title={live ? "The runner is ticking" : "Start it with: factory run (or factory console --run)"}>
      <i />
      {live ? "Runner live" : "Runner stopped"}
    </span>
  );
}

function LineChip({ state }: { state: LineState }) {
  if (state.line === "paused") return <span className="chip person">Line paused</span>;
  if (!state.runner.alive) return <span className="chip quiet">Line idle</span>;
  return <span className="chip line">Line running</span>;
}

function HoldChip({ held, onDone }: { held: string[]; onDone: (m: string) => void }) {
  return (
    <span className="chip person" style={{ paddingRight: 4 }}>
      Held at {held.join(", ")}
      <button className="btn small" style={{ minHeight: 24, padding: "0 8px", marginLeft: 4 }}
        onClick={async () => {
          try {
            await post("/api/hold/release");
            onDone(`Released: tickets can move past ${held.join(", ")} again`);
          } catch (e) {
            onDone(String(e));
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
      className="btn"
      disabled={busy}
      onClick={async () => {
        setBusy(true);
        try {
          await post(`/api/line/${paused ? "resume" : "pause"}`);
          onDone(paused ? "Line resumed" : "Line paused: no ticket moves until you resume");
        } catch (e) {
          onDone(String(e));
        } finally {
          setBusy(false);
        }
      }}
    >
      {paused ? "Resume line" : "Pause line"}
    </button>
  );
}

function StartDialog({ dialog, onStarted }: { dialog: React.RefObject<HTMLDialogElement>; onStarted: (msg: string, key?: string) => void }) {
  const [mode, setMode] = useState<"key" | "new">("key");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  return (
    <dialog ref={dialog} aria-labelledby="start-title">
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
        <div>
          <h2 id="start-title">Start a ticket</h2>
          <p className="muted" style={{ margin: 0 }}>The Factory Bot takes it, and the runner moves it within seconds.</p>
        </div>
        <div className="tabs" role="tablist">
          <button type="button" role="tab" aria-selected={mode === "key"} onClick={() => setMode("key")}>Existing ticket</button>
          <button type="button" role="tab" aria-selected={mode === "new"} onClick={() => setMode("new")}>New ticket</button>
        </div>
        {mode === "key" ? (
          <label>Ticket key<input type="text" name="key" placeholder="FACT-12" required autoFocus /></label>
        ) : (
          <>
            <label>Title<input type="text" name="title" required placeholder="Let people export their tasks as CSV" /></label>
            <label>Description<textarea name="description" rows={3} /></label>
            <label>Reporter<input type="text" name="reporter" placeholder="alice" /></label>
          </>
        )}
        {error && <p className="error" role="alert" style={{ margin: 0 }}>{error}</p>}
        <div style={{ display: "flex", gap: 8, justifyContent: "flex-end" }}>
          <button type="button" className="btn" onClick={() => dialog.current?.close()}>Cancel</button>
          <button type="submit" className="btn primary" disabled={busy}>{busy ? "Starting…" : "Start"}</button>
        </div>
      </form>
    </dialog>
  );
}
