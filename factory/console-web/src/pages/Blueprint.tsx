import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import { ago, tidy, useLive, usd, type LineState, type TicketRow } from "../api";
import type { Go, Toast } from "../App";
import { useAuth } from "../auth";
import { Decide, Matter, acts } from "../decide";
import { LineControls } from "../header";
import { useSent } from "../sent";
import { LineMap, MIN_W, geometry, useWidth, type BP } from "../linemap";
import { station } from "../stations";
import type { Detail } from "../ticket";
import { Dialog, EASE, Empty, Failed, GLIDE, Icon, PageHead, Plate, Skeleton, Spark, Stat, StateChip } from "../ui";

type Spend = { merged: number; by_day: { day: string; cost_usd: number }[]; by_agent: { cost_usd: number }[] };
export type Table = { rows: TicketRow[] | null; error: string | null; retry: () => void };

const cap = (s: string) => (s ? s[0].toUpperCase() + s.slice(1) : s);
const QUEUE = 4; // more than this and the list is for Runs, not for here
const ROWS = 5;
export const since = (ts: number, now?: number) => ago(ts, now).replace(/ ago$/, "");

/** Home. One question first: what needs me? Then the line itself, small enough to read at a glance. */
export function Blueprint({ version, go, table, state, now, live, toast, start }: { version?: string; go: Go; table: Table; state: LineState | null; now?: number; live: boolean; toast: Toast; start?: () => void }) {
  const { data: bp, error, reload } = useLive<BP>("/api/blueprint", version);
  const sent = useSent();
  const [picked, setPicked] = useState<string | null>(null);
  const [activity, setActivity] = useState(false);
  const card = useRef<HTMLDivElement>(null);
  const { rows } = table;

  const waiting = useMemo(() => (rows ?? []).filter((t) => t.human && !t.terminal).sort((a, b) => a.updated_at - b.updated_at), [rows]); // longest wait first
  const queue = waiting.filter((t) => !sent[t.key] || t.key === picked);
  const cur = queue.find((t) => t.key === picked) ?? queue[0];
  const need = waiting.filter((t) => !sent[t.key]);
  const mine = need.some(acts);

  // The reply is in: let the check land, then bring up the next ticket. Picking another one yourself wins.
  const next = useRef(0);
  const onSent = () => {
    const key = cur?.key ?? null;
    setPicked(key);
    window.clearTimeout(next.current);
    next.current = window.setTimeout(() => setPicked((p) => (p === key ? null : p)), 1500);
  };
  useEffect(() => () => window.clearTimeout(next.current), []);
  // keyboard: the ticket that came up takes the place of the one that left
  const shown = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (shown.current && cur && shown.current !== cur.key && document.activeElement?.closest(".sent, body") && !document.activeElement.closest(".queue, .side, dialog, .line")) card.current?.focus({ preventScroll: true });
    shown.current = cur?.key;
  }, [cur?.key]); // eslint-disable-line react-hooks/exhaustive-deps
  const pick = (key: string) => {
    window.clearTimeout(next.current);
    setPicked(key);
    if (window.innerWidth < 1100) card.current?.scrollIntoView({ block: "nearest", behavior: "smooth" });
  };

  if (error || (table.error && !rows)) return (
    <>
      <PageHead title="The line" />
      <Failed what={error ? "the blueprint" : "the tickets"} error={error ?? table.error!} retry={() => { reload(); table.retry(); }} />
    </>
  );
  if (!bp || !rows) return (
    <div aria-busy="true" aria-label="Reading the line">
      <PageHead title={<span className="faint">Reading the line</span>} />
      <div className="card desk-wait"><Skeleton lines={4} /></div>
      <div className="card" style={{ marginTop: "var(--gap)" }}><Skeleton lines={4} /></div>
    </div>
  );

  const title = rows.length === 0 ? "The line is empty"
    : need.length === 0 ? "Nothing needs you"
    : mine ? `${need.length} ${need.length === 1 ? "ticket needs" : "tickets need"} you`
    : `${need.length} ${need.length === 1 ? "ticket waits" : "tickets wait"} on a person`;

  return (
    <>
      <PageHead title={title}>
        {bp.recent.length > 0 && <button type="button" className="btn ghost" onClick={() => setActivity(true)}><Icon name="clock" size={17} />Activity</button>}
      </PageHead>
      <Halt state={state} toast={toast} />

      {rows.length === 0 && (
        <Empty title="Send the first ticket in" action={start && <button className="btn primary lead" onClick={start}><Icon name="plus" size={17} />Start a ticket</button>}>
          <p>Start one here, or assign a ticket to the Factory Bot in the tracker. It appears at Intake within seconds.</p>
        </Empty>
      )}

      {cur && (
        <div className={`desk${queue.length > 1 ? "" : " solo"}`}>
          <div className="card desk-card" ref={card} tabIndex={-1} role="group" aria-label={`Up next: ${cur.key}`}>
            <AnimatePresence mode="popLayout" initial={false}>
              <motion.div key={cur.key} initial={{ opacity: 0, y: 14 }} animate={{ opacity: 1, y: 0 }} exit={{ opacity: 0, x: 40, transition: { duration: 0.14 } }} transition={{ duration: 0.24, ease: EASE }}>
                <Desk row={cur} version={version} state={state} now={now} toast={toast} go={go} onSent={onSent} />
              </motion.div>
            </AnimatePresence>
          </div>
          {queue.length > 1 && (
            <nav className="queue" aria-label="Also waiting">
              <AnimatePresence initial={false} mode="popLayout">
                {queue.slice(0, QUEUE).map((t) => (
                  <motion.button layout="position" exit={{ opacity: 0, x: 24, transition: { duration: 0.14 } }} transition={GLIDE} key={t.key} type="button" aria-pressed={t.key === cur.key} onClick={() => pick(t.key)}>
                    {t.key === cur.key && <motion.span layoutId="queue-pick" className="queue-pick" transition={GLIDE} />}
                    <b title={t.title}>{t.title}</b>
                    <span>{t.held ? `Look at ${station(t.state)}` : station(t.state)}<time title={new Date(t.updated_at * 1000).toLocaleString()}>{since(t.updated_at, now)}</time></span>
                  </motion.button>
                ))}
              </AnimatePresence>
              {queue.length > QUEUE && <a className="queue-all" href="#/runs">All {queue.length} waiting</a>}
            </nav>
          )}
        </div>
      )}

      <Line bp={bp} rows={rows} live={live} now={now} go={go} />
      <Dialog kind="drawer" open={activity} onClose={() => setActivity(false)} title="Activity"><Activity bp={bp} rows={rows} version={version} now={now} /></Dialog>
    </>
  );
}

/** The factory itself needs a person: the line is paused, or a station is held. */
export function Halt({ state, toast }: { state: LineState | null; toast: Toast }) {
  const { can } = useAuth();
  if (!state || (state.line !== "paused" && !state.held.length)) return null;
  return (
    <div className="notice" role="status">
      <Icon name="pause" size={17} />
      <p>{state.line === "paused" ? "The line is paused. No ticket moves until it resumes." : `Tickets are held at ${state.held.map(station).join(", ")}.`}</p>
      <LineControls state={state} toast={toast} settings={can.settings} only={state.line === "paused" ? "line" : "held"} />
    </div>
  );
}

function Desk({ row, version, state, now, toast, go, onSent }: { row: TicketRow; version?: string; state: LineState | null; now?: number; toast: Toast; go: Go; onSent: () => void }) {
  const { data, error, reload } = useLive<Detail>(`/api/tickets/${encodeURIComponent(row.key)}`, version);
  return (
    <>
      <div className="desk-meta">
        <Plate k={row.key} />
        <StateChip state={row.state} human={row.human} paused={row.paused} held={row.held} />
        <span className="faint" title={new Date(row.updated_at * 1000).toLocaleString()}>{since(row.updated_at, now)}</span>
        <a className="open" href={`#/runs/${encodeURIComponent(row.key)}`}>Open ticket</a>
      </div>
      <h2>{row.title}</h2>
      {error ? <p className="error" role="alert">{error} <button type="button" className="link" onClick={reload}>Try again</button></p>
        : !data ? <Skeleton lines={3} />
        : <Decide d={data} state={state} toast={toast} reload={reload} go={go} onSent={onSent}><Matter d={data} go={go} /></Decide>}
    </>
  );
}

// ---------------------------------------------------------------------------------------------------- the line

const PHONE = 640;

/** The whole line in one picture: every ticket at its station, on the map. On a phone the map would be mostly out of
 *  sight, so a compact strip of stations takes its place, with the tickets of the station you pick listed under it. */
function Line({ bp, rows, live, now, go }: { bp: BP; rows: TicketRow[]; live: boolean; now?: number; go: Go }) {
  const { ref, w } = useWidth();
  const W = Math.max(MIN_W, w);
  const geo = useMemo(() => geometry(bp, W), [bp, W]);
  const seen = useRef<Set<number>>(new Set());
  const [fresh, setFresh] = useState<Set<number>>(new Set());
  useEffect(() => {
    const ids = bp.recent.map((r) => r.id);
    if (seen.current.size) setFresh(new Set(ids.filter((i) => !seen.current.has(i))));
    ids.forEach((i) => seen.current.add(i));
  }, [bp]);
  return (
    <motion.section layout="position" transition={GLIDE} className="card line map-card" aria-labelledby="line-h">
      <div className="line-head">
        <h2 id="line-h">Every ticket, at its station</h2>
        <div className="map-legend" aria-label="Legend"><span><i />The factory works</span><span><i className="person" />A person acts</span></div>
      </div>
      <div ref={ref}>
        {w > 0 && (w < PHONE ? <Compact bp={bp} rows={rows} live={live} now={now} />
          : <div className="map-scroll" tabIndex={w < MIN_W ? 0 : undefined} role={w < MIN_W ? "group" : undefined} aria-label={w < MIN_W ? "The line, scrolls sideways" : undefined}><LineMap bp={bp} geo={geo} W={W} go={go} fresh={fresh} live={live} /></div>)}
      </div>
    </motion.section>
  );
}

function Compact({ bp, rows, live, now }: { bp: BP; rows: TicketRow[]; live: boolean; now?: number }) {
  const [at, setAt] = useState<string | null>(null);
  const picked = at ? rows.filter((r) => r.state === at) : [];
  const chosen = at && picked.length ? at : null;
  const list = chosen ? picked : rows.filter((r) => !r.human && !r.terminal);
  const toggle = (id: string) => setAt(chosen === id ? null : id);
  const aside = [...bp.layout.nodes.filter((n) => n.lane > 0).map((n) => n.id), ...bp.layout.globals].filter((id) => bp.tickets[id]?.length);
  return (
    <>
      {aside.length > 0 && (
        <div className="aside" role="group" aria-label="Off the main line">
          {aside.map((id) => <button key={id} type="button" aria-pressed={chosen === id} onClick={() => toggle(id)}>{station(id)}<small>{bp.tickets[id].length}</small></button>)}
        </div>
      )}
      <Strip bp={bp} live={live} chosen={chosen} toggle={toggle} />
      {rows.length > 0 && (
        <div className="line-list">
          <h3>{chosen ? <>At {station(chosen)}<button type="button" className="link" onClick={() => setAt(null)}>Show what is moving</button></> : list.length ? "With the factory" : "Nothing is moving: every open ticket waits on a person"}</h3>
          <TicketRows rows={list.slice(0, ROWS)} now={now} />
          {list.length > ROWS && <a className="line-all" href="#/runs">All {list.length} in Runs</a>}
        </div>
      )}
    </>
  );
}

type Flight = { id: string; key: string; person: boolean; from: [number, number]; to: [number, number] };

/** The flat line: every station in order, a figure where tickets are, orange where a person acts. For phones. When a ticket changes station, its key travels there. */
function Strip({ bp, live, chosen, toggle }: { bp: BP; live: boolean; chosen: string | null; toggle: (id: string) => void }) {
  const still = useReducedMotion();
  const track = useRef<HTMLOListElement>(null);
  const prev = useRef<Record<string, string> | null>(null);
  const [flights, setFlights] = useState<Flight[]>([]);
  const spine = useMemo(() => bp.layout.nodes.filter((n) => n.lane === 0).sort((a, b) => a.rank - b.rank).map((n) => n.id), [bp]);
  const count = (id: string) => bp.tickets[id]?.length ?? 0;

  useLayoutEffect(() => {
    const here: Record<string, string> = {};
    for (const [s, list] of Object.entries(bp.tickets)) for (const t of list) here[t.key] = s;
    const was = prev.current;
    prev.current = here;
    const el = track.current;
    if (!was || !el || still || document.hidden) return;
    const spot = (id: string): [number, number] | null => {
      const n = el.querySelector<HTMLElement>(`[data-station="${id}"]`);
      return n ? [n.offsetLeft + n.offsetWidth / 2, n.offsetTop] : null;
    };
    const moved = Object.keys(here).filter((k) => was[k] && was[k] !== here[k]).slice(0, 4).flatMap((key): Flight[] => {
      const from = spot(was[key]), to = spot(here[key]);
      return from && to ? [{ id: `${key}:${here[key]}`, key, person: !!bp.states[here[key]]?.human, from, to }] : [];
    });
    if (moved.length) setFlights((f) => [...f, ...moved]);
  }, [bp, still]);

  return (
    <ol className={`stations${live ? " live" : ""}`} ref={track} aria-label="Stations, in order">
      {spine.map((id) => {
        const s = bp.states[id], n = count(id);
        const cls = `${s?.human ? "gate" : ""}${s?.terminal ? " end" : ""}${n ? " busy" : ""}`;
        const inner: ReactNode = (
          <>
            <span className="node">{n > 0 && <motion.b key={n} initial={{ scale: 0.8 }} animate={{ scale: 1 }} transition={{ type: "spring", stiffness: 500, damping: 24 }}>{n > 99 ? "99+" : n}</motion.b>}</span>
            {" "}<span className="nm">{station(id)}</span>
          </>
        );
        const tip = `${id}${s?.human ? " (a person acts)" : ""}: ${s?.desc ?? ""}`;
        return (
          <li key={id} data-station={id} className={cls}>
            {n > 0
              ? <button type="button" aria-pressed={chosen === id} title={tip} onClick={() => toggle(id)}>{inner}<span className="sr"> {n === 1 ? "ticket" : "tickets"}{s?.human ? ", a person acts" : ""}</span></button>
              : <span className="stop" title={tip}>{inner}</span>}
          </li>
        );
      })}
      {flights.map((f) => (
        <motion.li key={f.id} className={`flight${f.person ? " gate" : ""}`} aria-hidden="true"
          initial={{ x: f.from[0], y: f.from[1] - 8, opacity: 0, scale: 0.8 }} animate={{ x: f.to[0], y: f.to[1] - 8, opacity: [0, 1, 1, 0], scale: 1 }}
          transition={{ duration: 0.9, ease: [0.5, 0, 0.2, 1], opacity: { duration: 0.95, times: [0, 0.15, 0.8, 1] } }}
          onAnimationComplete={() => setFlights((all) => all.filter((x) => x.id !== f.id))}><span>{f.key}</span></motion.li>
      ))}
    </ol>
  );
}

export function TicketRows({ rows, now }: { rows: TicketRow[]; now?: number }) {
  return (
    <ul className="rows tickets">
      <AnimatePresence initial={false} mode="popLayout">
        {rows.map((t) => (
          <motion.li key={t.key} layout="position" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0, transition: { duration: 0.1 } }} transition={GLIDE}>
            <a className="rowline" href={`#/runs/${encodeURIComponent(t.key)}`}>
              <Plate k={t.key} />
              <span className="tt" title={t.title}>{t.title}</span>
              <StateChip state={t.state} human={t.human} terminal={t.terminal} paused={t.paused} held={t.held} />
              <time className="faint" title={new Date(t.updated_at * 1000).toLocaleString()}>{since(t.updated_at, now)}</time>
            </a>
          </motion.li>
        ))}
      </AnimatePresence>
    </ul>
  );
}

/** What happened lately and what it cost: asked for, not shown to everyone all day. */
function Activity({ bp, rows, version, now }: { bp: BP; rows: TicketRow[]; version?: string; now?: number }) {
  const { data: spend } = useLive<Spend>("/api/metrics", version);
  const all = spend ? spend.by_agent.reduce((a, r) => a + r.cost_usd, 0) : null;
  const merged = rows.filter((t) => ["merged", "deploy", "canary", "released", "monitor", "done"].includes(t.state)).length;
  const onTickets = rows.reduce((a, t) => a + t.cost_usd, 0);
  return (
    <>
      <dl className="fig-stats">
        <Stat label="Tickets taken" value={rows.length} />
        <Stat label="Merged" value={merged} />
        <Stat label="Spent" note={`${usd(onTickets, 3)} of it on tickets`} value={all === null ? "–" : usd(all, 2)} />
      </dl>
      {spend && spend.by_day.length > 1 && (
        <div className="row spread"><span className="faint">Spend per day</span>
          <Spark points={spend.by_day.map((d) => d.cost_usd)} openLast label={`Spend per day over the last ${spend.by_day.length} active days, today still open`} /></div>
      )}
      <ol className="feed">
        {bp.recent.map((r) => {
          return (
              <li key={r.id}>
                <a href={`#/runs/${encodeURIComponent(r.ticket)}`} aria-label={`Open ${r.ticket}`}><Plate k={r.ticket} /></a>
                <span>
                  <b>{r.from_state ? `${station(r.from_state)} to ${station(r.to_state)}` : `Entered at ${station(r.to_state)}`}</b>
                  {r.why && <small>{cap(tidy(r.why))}</small>}
                </span>
                <time className="faint" title={new Date(r.at * 1000).toLocaleString()}>{since(r.at, now)}</time>
              </li>
          );
        })}
      </ol>
    </>
  );
}
