import { useEffect, useRef, useState } from "react";
import { LineState, post } from "./api";
import { Blueprint } from "./pages/Blueprint";
import { Runs } from "./pages/Runs";
import { Dashboard } from "./pages/Dashboard";
import { Knowledge } from "./pages/Knowledge";
import { Scorers } from "./pages/Scorers";
import { Benchmarks } from "./pages/Benchmarks";
import { Definition } from "./pages/Definition";
import { Settings } from "./pages/Settings";
import { Users } from "./pages/Users";
import { Projects } from "./pages/Projects";
import { AdminsOnly, useAuth } from "./auth";
import { ENTERING, Icon } from "./ui";
import { Header } from "./header";
import { PAGES, type Page } from "./routes";
import type { Theme } from "./theme";

export type { Page };
export type Go = (page: Page, ticket?: string) => void;

let entered = false; // the entrance plays once, not every time someone comes back from the overview

type Props = {
  page: Page;
  ticket?: string;
  state: LineState | null;
  error: string | null;
  theme: Theme;
  setTheme: (t: Theme) => void;
};

export default function App({ page, ticket, state, error, theme, setTheme }: Props) {
  const [toast, setToast] = useState<string | null>(null);
  const [entering, setEntering] = useState(() => ENTERING && !entered);
  const startRef = useRef<HTMLDialogElement>(null);
  const { can, user } = useAuth();

  useEffect(() => () => { entered = true; }, []);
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
      <Header current={page} waiting={waiting} theme={theme} setTheme={setTheme} />
      <div className="status-strip" data-shell>
        <div className="row status-row" role="status" aria-live="polite">
          <Runner state={state} error={error} />
          {state && <LineChip state={state} />}
          {state?.held.length ? <HoldChip held={state.held} onDone={setToast} canWrite={can.settings} /> : null}
          {state && !state.runner.alive && (
            <span className="stopped">
              <Icon name="terminal" size={14} />Nothing moves until the runner starts: <code>factory run</code> or <code>factory console --run</code>
            </span>
          )}
          {state?.byo && (
            <span className="chip line" title="Agent calls run on the API key you added in Settings">Your own API key</span>
          )}
          {state && state.harness === "fake" && (
            <span className="chip quiet" title="Real model calls are off; outputs are scripted and priced at real rates">Scripted model</span>
          )}
        </div>
        <div className="actions">
          {can.settings && <LineToggle state={state} onDone={setToast} />}
          {can.write ? <button className={`btn small${waiting || error ? "" : " primary"}`} onClick={start} disabled={!!error}
            title={error ? "The console can't reach the factory" : waiting ? `${waiting} tickets wait on a person first` : undefined}>
            <Icon name="plus" size={16} />
            Start a ticket
          </button> : <span className="chip quiet" title="Your role can look but not change anything">Read-only</span>}
        </div>
      </div>
      <main className="content" id="main" tabIndex={-1} aria-label={current.name}>
        {page === "blueprint" && <Blueprint version={v} go={go} now={state?.now} live={live} paused={state?.line === "paused"} start={can.write ? start : undefined} />}
        {page === "runs" && <Runs version={v} go={go} selected={ticket} toast={setToast} now={state?.now} start={can.write ? start : undefined} />}
        {page === "dashboard" && <Dashboard version={v} />}
        {page === "scorers" && <Scorers version={v} go={go} />}
        {page === "benchmarks" && (can.admin ? <Benchmarks version={v} /> : <AdminsOnly />)}
        {page === "knowledge" && (can.settings ? <Knowledge version={v} toast={setToast} /> : <AdminsOnly settings />)}
        {page === "definition" && (can.admin ? <Definition /> : <AdminsOnly />)}
        {page === "projects" && <Projects id={ticket} go={go} toast={setToast} version={v} />}
        {page === "users" && (user && can.admin ? <Users toast={setToast} /> : <AdminsOnly />)}
        {page === "settings" && (can.settings ? <Settings version={v} toast={setToast} /> : <AdminsOnly settings />)}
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

function HoldChip({ held, onDone, canWrite }: { held: string[]; onDone: (m: string) => void; canWrite: boolean }) {
  return (
    <span className="row" style={{ gap: 6, flexWrap: "nowrap" }}>
      <span className="chip person"><Icon name="hold" size={13} />Held at {held.join(", ")}</span>
      {canWrite && <button className="btn small release"
        onClick={async () => {
          try {
            await post("/api/hold/release");
            onDone(`Released: tickets can move past ${held.join(", ")} again`);
          } catch (e) {
            onDone(String(e).replace(/^Error: /, ""));
          }
        }}>Release</button>}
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
  const { projects } = useAuth();
  const writable = projects.filter((p) => p.role === "manager" || p.role === "operator");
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
                : { title: fd.get("title"), description: fd.get("description"), reporter: fd.get("reporter") || "creator", project: String(fd.get("project") ?? "") });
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
            {writable.length > 1 && (
              <label>Project
                <select name="project" defaultValue={writable[0].id}>{writable.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
              </label>
            )}
            {writable.length === 1 && <input type="hidden" name="project" value={writable[0].id} />}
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
