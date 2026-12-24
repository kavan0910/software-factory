import { memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { AnimatePresence, MotionConfig, motion } from "motion/react";
import { post, say, useLive, type LineState, type TicketRow } from "./api";
import { Blueprint as BlueprintPage } from "./pages/Blueprint";
import { Runs as RunsPage } from "./pages/Runs";
import { Dashboard as DashboardPage } from "./pages/Dashboard";
import { Knowledge } from "./pages/Knowledge";
import { Security } from "./pages/Security";
import { System } from "./pages/System";
import { Scorers } from "./pages/Scorers";
import { Benchmarks as BenchmarksPage } from "./pages/Benchmarks";
import { Definition } from "./pages/Definition";
import { Settings as SettingsPage } from "./pages/Settings";
import { Users } from "./pages/Users";
import { Projects as ProjectsPage } from "./pages/Projects";
import { AdminsOnly, NotInUse, useAuth } from "./auth";
import { Dialog, EASE, Icon, Seg } from "./ui";
import { Header as AppHeader } from "./header";
import { Palette } from "./palette";
import { PAGES, type Page } from "./routes";
import { pruneSent, useSent } from "./sent";
import type { Theme } from "./theme";

export type { Page };
export type Go = (page: Page, ticket?: string) => void;
export type Toast = (message: string, bad?: boolean) => void;

type Props = {
  page: Page;
  ticket?: string;
  state: LineState | null;
  error: string | null;
  theme: Theme;
  setTheme: (t: Theme) => void;
};

const NO_ROWS: TicketRow[] = [];

// The poll renders App every 1.2 s, so what does not depend on the time of day is memoised. A page may only be in this
// list if it takes "now" as a prop. Security, System, Knowledge, Scorers and Users read the clock themselves ("5s ago"), and it
// is that render which keeps them right: leave them out.
const Header = memo(AppHeader), Blueprint = memo(BlueprintPage), Runs = memo(RunsPage), Dashboard = memo(DashboardPage);
const Benchmarks = memo(BenchmarksPage), Settings = memo(SettingsPage), Projects = memo(ProjectsPage);

/** The last state that says something new: every poll carries a new clock and heartbeat age, which no page shows. */
function useSteady(state: LineState | null) {
  const kept = useRef(state);
  const says = (s: LineState) => JSON.stringify({ ...s, now: 0, runner: s.runner.alive });
  if (!state || !kept.current || says(kept.current) !== says(state)) kept.current = state;
  return kept.current;
}

export default function App({ page, ticket, state, error, theme, setTheme }: Props) {
  const [note, setNote] = useState<{ id: number; text: string; bad?: boolean } | null>(null);
  const [starting, setStarting] = useState(false);
  const [searching, setSearching] = useState(false);
  const { can, user, me } = useAuth();
  const knows = !!me?.parts.knowledge;
  const v = state?.version;
  const tickets = useLive<TicketRow[]>(state ? "/api/tickets" : null, v);
  const rows = tickets.data;
  const sent = useSent();

  const toast = useCallback<Toast>((text, bad) => setNote({ id: Date.now(), text, bad }), []);
  const go = useCallback<Go>((p, t) => { window.location.hash = t ? `/${p}/${encodeURIComponent(t)}` : `/${p}`; }, []);
  const start = useMemo(() => (can.write ? () => setStarting(true) : undefined), [can.write]);
  const search = useCallback(() => setSearching(true), []);

  useEffect(() => { if (rows) pruneSent(rows); }, [rows]);
  useEffect(() => {
    if (!note) return;
    const id = window.setTimeout(() => setNote(null), note.bad ? 9000 : 4200);
    return () => window.clearTimeout(id);
  }, [note]);
  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && !e.shiftKey && !e.altKey && e.key.toLowerCase() === "k") { e.preventDefault(); setSearching((s) => !s); }
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, []);
  // A new page opens at its top; going back from a ticket returns to the same place in the list.
  const place = `${page}/${ticket ?? ""}`;
  const last = useRef(place);
  const scrolls = useRef<Record<string, number>>({});
  useEffect(() => {
    const save = () => { scrolls.current[last.current] = window.scrollY; };
    window.addEventListener("scroll", save, { passive: true });
    return () => window.removeEventListener("scroll", save);
  }, []);
  useLayoutEffect(() => {
    const back = !ticket && last.current.startsWith(`${page}/`) && last.current !== place;
    const y = back ? scrolls.current[place] ?? 0 : 0;
    last.current = place;
    window.scrollTo({ top: y, behavior: "instant" });
  }, [place]); // eslint-disable-line react-hooks/exhaustive-deps
  const current = PAGES.find((p) => p.id === page)!;
  useEffect(() => { document.title = `${ticket ?? current.name} · Software Factory`; }, [current, ticket]);

  const waiting = state?.waiting.filter((k) => !sent[k]).length ?? 0;
  const live = !!state?.runner.alive && state.line === "running";
  const now = state ? Math.floor(state.now / 20) * 20 : undefined; // the poll asks every second; "3 min ago" need not
  const line = useSteady(state);
  const failed = tickets.error ?? (state ? null : error);
  const table = useMemo(() => ({ rows, error: failed, retry: tickets.reload }), [rows, failed, tickets.reload]);

  return (
    <MotionConfig reducedMotion="user">
      <div className="shell">
        <a className="skip" href="#main" onClick={(e) => { e.preventDefault(); document.getElementById("main")?.focus(); }}>Skip to content</a>
        <Header current={page} waiting={waiting} theme={theme} setTheme={setTheme} state={line} error={error} start={start} search={search} toast={toast} />
        <main className="content" id="main" tabIndex={-1} aria-label={current.name}>
          <motion.div key={`${page}${ticket ? "/one" : ""}`} initial={{ opacity: 0, y: 6 }} animate={{ opacity: 1, y: 0 }} transition={{ duration: 0.2, ease: EASE }}>
            {page === "blueprint" && <Blueprint version={v} go={go} table={table} state={line} now={now} live={live} toast={toast} start={start} />}
            {page === "runs" && <Runs version={v} go={go} selected={ticket} table={table} state={line} toast={toast} now={now} start={start} />}
            {page === "dashboard" && <Dashboard version={v} />}
            {page === "scorers" && <Scorers version={v} go={go} />}
            {page === "benchmarks" && (can.admin ? <Benchmarks version={v} /> : <AdminsOnly />)}
            {page === "security" && (me?.parts.security === false ? <NotInUse /> : <Security version={v} go={go} toast={toast} />)}
            {page === "knowledge" && (knows ? <Knowledge version={v} toast={toast} /> : <NotInUse />)}
            {page === "system" && (knows ? <System version={v} toast={toast} /> : <NotInUse />)}
            {page === "definition" && (can.admin ? <Definition /> : <AdminsOnly />)}
            {page === "projects" && <Projects id={ticket} go={go} toast={toast} version={v} />}
            {page === "users" && (user && can.admin ? <Users toast={toast} /> : <AdminsOnly />)}
            {page === "settings" && (can.settings ? <Settings version={v} toast={toast} /> : <AdminsOnly settings />)}
          </motion.div>
        </main>
        <StartDialog open={starting} onClose={() => setStarting(false)} onStarted={(msg) => { toast(msg); go("blueprint"); }} />
        <Palette open={searching} onClose={() => setSearching(false)} rows={rows ?? NO_ROWS} go={go} start={start} />
        <div className="toasts" role="status" aria-live="polite">
          <AnimatePresence mode="popLayout">
            {note && (
              <motion.div key={note.id} className="toast" initial={{ opacity: 0, y: 16, scale: 0.97 }} animate={{ opacity: 1, y: 0, scale: 1 }} exit={{ opacity: 0, y: 8, transition: { duration: 0.14 } }} transition={{ duration: 0.24, ease: EASE }}>
                <Icon name={note.bad ? "hold" : "check"} />
                <span>{note.text}</span>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </div>
    </MotionConfig>
  );
}

function StartDialog({ open, onClose, onStarted }: { open: boolean; onClose: () => void; onStarted: (msg: string) => void }) {
  const [mode, setMode] = useState<"key" | "new">("key");
  const { projects } = useAuth();
  const writable = projects.filter((p) => p.role === "manager" || p.role === "operator");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const close = () => { setError(null); onClose(); };
  return (
    <Dialog open={open} onClose={close} busy={busy} title="Start a ticket" lede="The runner moves it within seconds.">
      <Seg label="Ticket source" value={mode} onChange={(m) => { setMode(m); setError(null); }} options={[{ id: "key", label: "Existing ticket" }, { id: "new", label: "New ticket" }]} />
      <form className="form" onSubmit={async (e) => {
        e.preventDefault();
        const fd = new FormData(e.currentTarget);
        setBusy(true);
        setError(null);
        try {
          const r = await post<{ key: string; title: string }>("/api/tickets",
            mode === "key"
              ? { key: String(fd.get("key")).trim().toUpperCase() }
              : { title: fd.get("title"), description: fd.get("description"), reporter: fd.get("reporter") || "creator", project: String(fd.get("project") ?? "") });
          close();
          onStarted(`${r.key} started: ${r.title}`);
        } catch (err) {
          setError(say(err));
        } finally {
          setBusy(false);
        }
      }}>
        {mode === "key" ? (
          <label className="field"><span>Ticket key</span><input type="text" name="key" className="mono" placeholder="FACT-12" required data-autofocus autoComplete="off" spellCheck={false}
            aria-invalid={error ? true : undefined} aria-describedby={error ? "start-error" : undefined} /></label>
        ) : (
          <>
            {writable.length > 1 && (
              <label className="field"><span>Project</span>
                <select name="project" defaultValue={writable[0].id} style={{ width: "100%" }}>{writable.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}</select>
              </label>
            )}
            {writable.length === 1 && <input type="hidden" name="project" value={writable[0].id} />}
            <label className="field"><span>Title</span><input type="text" name="title" required placeholder="Let people export their tasks as CSV" /></label>
            <label className="field"><span>Description</span><textarea name="description" rows={3} placeholder="What people should be able to do, and why" /></label>
            <label className="field"><span>Reporter <small>(optional)</small></span><input type="text" name="reporter" placeholder="alice" autoComplete="off" /></label>
          </>
        )}
        {error && <p className="error" id="start-error" role="alert">{error}</p>}
        <div className="row end">
          {error && mode === "key" && <button type="button" className="btn ghost" onClick={() => { setMode("new"); setError(null); }}>Create a new ticket instead</button>}
          <button type="submit" className="btn primary" disabled={busy}>{busy ? "Starting…" : "Start ticket"}</button>
        </div>
      </form>
    </Dialog>
  );
}
