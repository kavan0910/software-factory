import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ago, clock, label, tidy, useLive, usd, type TicketRow } from "../api";
import type { Go } from "../App";
import { ENTERING, Figure, Icon, Plate, Spark, Waits } from "../ui";

type BP = {
  start: string;
  states: Record<string, { desc: string; human: boolean; terminal: boolean; global: boolean; built: boolean }>;
  transitions: { from: string; to: string; when: string | null }[];
  layout: { nodes: { id: string; rank: number; lane: number }[]; globals: string[]; ranks: number };
  tickets: Record<string, { key: string; title: string; paused: boolean }[]>;
  recent: { id: number; ticket: string; from_state: string | null; to_state: string; why: string; at: number }[];
};
type Spend = { by_day: { day: string; cost_usd: number }[]; by_agent: { cost_usd: number }[] };

// The map is drawn at the card's real pixel width (never a scaled viewBox), so type and plates keep one size.
const MIN_W = 980; // below this the map scrolls sideways (phones), as decided in the backlog
const PADL = 76;
const PADR = 108; // room for the turn between the rows
const TURN = 52; // the radius of each quarter of the turn
const TOKEN_W = 80;
const TOKEN_H = 26;
const STEP_Y = 34;
const STACK = 3; // plates shown per station; more collapse into "+n more"
const LANE_GAP = 112;

type Pos = { x: number; y: number; row: 0 | 1 | 2; lane: number; order: number };

/** The line runs left to right on the top row, turns, and runs back on the second, like a transit map. The
 *  mission and reject siding (lanes 1+) gets its own band between the rows; the stations every ticket can fall
 *  into sit on a row of their own below. Positions come from the blueprint's ranks, so a new state places itself,
 *  and the bands size themselves from how many plates really stack at a station. */
function geometry(bp: BP, W: number) {
  const perRow = Math.ceil(bp.layout.ranks / 2);
  const step = (W - PADL - PADR) / Math.max(1, perRow - 1);
  const nodes = bp.layout.nodes;
  const rowOf = (rank: number): 0 | 1 => (rank < perRow ? 0 : 1);
  const colOf = (rank: number) => (rank < perRow ? rank : perRow - 1 - (rank - perRow));
  const slots = (id: string) => Math.min(STACK + 1, bp.tickets[id]?.length ?? 0);
  const spine = nodes.filter((n) => n.lane === 0);
  const s1 = Math.max(2, ...spine.filter((n) => rowOf(n.rank) === 0).map((n) => slots(n.id)));
  const s2 = Math.max(2, ...spine.filter((n) => rowOf(n.rank) === 1).map((n) => slots(n.id)));
  const maxLane = Math.max(0, ...nodes.map((n) => n.lane));

  const ROW1 = 20 + 46 + (s1 - 1) * STEP_Y;
  const laneY = (lane: number, row: 0 | 1, row2: number) =>
    row === 0 ? ROW1 + 108 + (lane - 1) * LANE_GAP : row2 - 108 - (lane - 1) * LANE_GAP;
  const sidingBottom = maxLane ? ROW1 + 108 + (maxLane - 1) * LANE_GAP + 60 : ROW1 + 56;
  const ROW2 = Math.max(sidingBottom + 58, ROW1 + 2 * TURN + 20);
  const row2Bottom = ROW2 + 20 + s2 * STEP_Y - 8;

  const pos: Record<string, Pos> = {};
  const byRank = [...nodes].sort((a, b) => a.rank - b.rank || a.lane - b.lane);
  byRank.forEach((n, i) => {
    const row = rowOf(n.rank);
    pos[n.id] = {
      x: PADL + colOf(n.rank) * step,
      y: n.lane === 0 ? (row === 0 ? ROW1 : ROW2) : laneY(n.lane, row, ROW2),
      row, lane: n.lane, order: i,
    };
  });

  const g = bp.layout.globals;
  const labelY = row2Bottom + 34;
  const dividerY = labelY + 12;
  const GY = dividerY + 40 + 46;
  const gstep = (W - PADL - PADR - 80) / Math.max(1, g.length - 1);
  g.forEach((id, i) => (pos[id] = { x: PADL + 40 + i * gstep, y: GY, row: 2, lane: 0, order: byRank.length + i }));
  const H = g.length ? GY + 52 : row2Bottom + 24;

  // Spine track: across, a turn made of two quarter arcs, and back.
  const sorted = spine.sort((a, b) => a.rank - b.rank);
  const first = pos[sorted[0].id];
  const turn = pos[sorted[Math.min(perRow - 1, sorted.length - 1)].id];
  const last = pos[sorted[sorted.length - 1].id];
  const track = sorted.length > perRow
    ? `M ${first.x} ${ROW1} H ${turn.x} A ${TURN} ${TURN} 0 0 1 ${turn.x + TURN} ${ROW1 + TURN} V ${ROW2 - TURN} A ${TURN} ${TURN} 0 0 1 ${turn.x} ${ROW2} H ${last.x}`
    : `M ${first.x} ${ROW1} H ${turn.x}`;
  const len = sorted.length > perRow
    ? turn.x - first.x + Math.PI * TURN + (ROW2 - ROW1 - 2 * TURN) + (turn.x - last.x)
    : turn.x - first.x;

  // The siding: each branch station is reached from its nearest earlier station (so the band reads as one track).
  const sidings: string[] = [];
  for (const n of nodes.filter((x) => x.lane > 0)) {
    const sources = bp.transitions
      .filter((t) => t.to === n.id && pos[t.from] && !bp.states[t.from]?.global)
      .map((t) => nodes.find((x) => x.id === t.from)!)
      .filter((s) => s && s.rank < n.rank);
    const best = Math.max(...sources.map((s) => s.rank));
    for (const s of sources.filter((x) => x.rank === best)) {
      const a = pos[s.id], b = pos[n.id];
      sidings.push(a.y === b.y
        ? `M ${a.x} ${a.y} H ${b.x}`
        : `M ${a.x} ${a.y} C ${a.x + (b.x - a.x) * 0.55} ${a.y}, ${a.x + (b.x - a.x) * 0.45} ${b.y}, ${b.x} ${b.y}`); // leaves sideways, so it never crosses the station's own name
    }
  }

  return { pos, track, len, sidings, H, labelY, dividerY, perRow };
}

/** A callback ref: the card mounts only after the blueprint has loaded, so an effect on mount would miss it. */
function useWidth() {
  const [w, setW] = useState(0);
  const ro = useRef<ResizeObserver | null>(null);
  const ref = useCallback((el: HTMLElement | null) => {
    ro.current?.disconnect();
    if (!el) return;
    ro.current = new ResizeObserver(([e]) => setW(Math.round(e.contentRect.width)));
    ro.current.observe(el);
  }, []);
  return { ref, w };
}

const since = (ts: number, now?: number) => ago(ts, now).replace(/ ago$/, "");

export function Blueprint({ version, go, now, live, paused, start }: { version?: string; go: Go; now?: number; live: boolean; paused?: boolean; start?: () => void }) {
  const { data: bp, error, reload } = useLive<BP>("/api/blueprint", version);
  const { data: tickets } = useLive<TicketRow[]>("/api/tickets", version);
  // Metrics only after the blueprint has landed: one request at a time is gentler on the console's one DB connection.
  const { data: spend } = useLive<Spend>(bp ? "/api/metrics" : null, version);
  const seen = useRef<Set<number>>(new Set());
  const [fresh, setFresh] = useState<Set<number>>(new Set());
  const { ref, w } = useWidth();

  useEffect(() => {
    if (!bp) return;
    const ids = bp.recent.map((r) => r.id);
    if (seen.current.size) setFresh(new Set(ids.filter((i) => !seen.current.has(i))));
    ids.forEach((i) => seen.current.add(i));
  }, [bp]);

  const W = Math.max(MIN_W, w || MIN_W);
  const geo = useMemo(() => (bp ? geometry(bp, W) : null), [bp, W]);
  if (error) return (
    <>
    <section className="head"><div><p className="page">The line</p><h1>The line can't be drawn right now</h1></div></section>
    <div className="empty" role="alert">
      <h2>The console can't read the blueprint</h2>
      <p>{error}</p>
      <p className="faint">The line is drawn from stages/blueprint.yaml. Fix the file, or check that the factory is running, then try again.</p>
      <button className="btn" onClick={reload}>Try again</button>
    </div>
    </>
  );
  if (!bp || !geo || !tickets) return <LineSkeleton />;

  const all = tickets ?? [];
  const active = all.filter((t) => !t.terminal);
  const waiting = active.filter((t) => t.human).sort((a, b) => a.updated_at - b.updated_at); // longest wait first
  const lastMove = bp.recent[0];
  const onTickets = all.reduce((a, t) => a + t.cost_usd, 0);
  const spentAll = spend ? spend.by_agent.reduce((a, r) => a + r.cost_usd, 0) : null;
  const merged = all.filter((t) => ["merged", "deploy", "canary", "released", "monitor", "done"].includes(t.state)).length;
  const n = waiting.length;

  return (
    <>
      <section className={`band reveal${live ? "" : " idle"}`} style={{ ["--d" as string]: 0 }} aria-labelledby="line-title">
        <div className="band-head">
          <p className="page"><span className="dot" aria-hidden="true" />{paused ? "The line is paused" : live ? "The line is running" : "The line is idle"}</p>
          <h1 id="line-title">
            {active.length === 0 ? "The line is empty"
              : n === 0 ? `${active.length} ${active.length === 1 ? "ticket is" : "tickets are"} on the line, and nobody is waiting`
              : n === 1 ? `${waiting[0].key} waits on a person`
              : `${n} tickets wait on a person`}
          </h1>
          <p className="lede">
            {active.length === 0
              ? "Start a ticket, or assign one to the Factory Bot in the tracker. It appears at intake within seconds."
              : `${active.length} on the line out of ${all.length} taken.`}
            {lastMove ? ` Last move ${ago(lastMove.at, now)}: ${lastMove.ticket} to ${label(lastMove.to_state)}.` : ""}
          </p>
        </div>
        <div className="ledger">
          {n > 0 ? (
            <div className="stat lead lit">
              <div className="v">{n}</div>
              <div className="k">Waiting on a person</div>
              <div className="s">longest: {waiting[0].key}, {since(waiting[0].updated_at, now)}</div>
              <a className="btn small person" href={`#/runs/${encodeURIComponent(waiting[0].key)}`}>
                <Waits size={14} />Answer {waiting[0].key}<Icon name="arrow" size={14} />
              </a>
            </div>
          ) : (
            <div className="stat lit">
              <div className="v">0</div>
              <div className="k">Waiting on a person</div>
              <div className="s">nobody is waiting</div>
            </div>
          )}
          <div className="stat lit">
            <div className="v"><Figure value={active.length} format={(x) => String(Math.round(x))} /><small>of {all.length}</small></div>
            <div className="k">On the line</div>
            <div className="s">the rest finished, or left it</div>
          </div>
          <div className="stat lit">
            <div className="v"><Figure value={merged} format={(x) => String(Math.round(x))} /></div>
            <div className="k">Merged by people</div>
            <div className="s">the factory never merges</div>
          </div>
          <div className="stat lit">
            <div className="v">{spentAll === null ? <span className="faint">…</span> : <Figure value={spentAll} format={(x) => usd(x, 3)} />}</div>
            <div className="k">Spent in all</div>
            <div className="s">{usd(onTickets, 3)} on tickets; scorers and improver counted apart</div>
            {spend && spend.by_day.length > 1 && (
              <>
                <Spark points={spend.by_day.map((d) => d.cost_usd)} openLast
                  label={`Spend per day over the last ${spend.by_day.length} active days, today still open`} />
                <div className="s">per day, last {spend.by_day.length} active days</div>
              </>
            )}
          </div>
        </div>
      </section>

      <section className="card map-card" aria-labelledby="map-title">
        <div className="map-head">
          <h2 id="map-title">Every ticket, at its station<small>drawn from stages/blueprint.yaml</small></h2>
          <div className="legend" style={{ marginLeft: "auto" }} aria-label="Legend">
            <span><i className="track" />The line</span>
            <span><i />The factory works</span>
            <span><i className="person" />A person acts</span>
            <span><i className="unbuilt" />Declared, built later</span>
            <span><Plate k="FACT-1" />A ticket</span>
          </div>
        </div>
        <p className="swipe">Swipe sideways to follow the line</p>
        <div className="map-scroll" ref={ref} tabIndex={0} aria-label="The line, scrolls sideways on small screens">
          <LineMap bp={bp} geo={geo} W={W} go={go} fresh={fresh} live={live} />
        </div>
        <OffLine bp={bp} go={go} />
      </section>

      <div className="line-row">
        <section className="card reveal" style={{ ["--d" as string]: 3 }} aria-labelledby="q-title">
          <h2 id="q-title">Waiting on a person<small>longest wait first</small></h2>
          {waiting.length === 0 ? (
            <div className="queue-empty">
              <b>Nobody is waiting.</b>
              <span className="muted">The factory has every answer and approval it needs.{active.length === 0 ? "" : " It asks in the ticket thread when that changes."}</span>
              {active.length === 0 && start && <button className="btn small" style={{ justifySelf: "start", marginTop: 6 }} onClick={start}><Icon name="plus" size={16} />Start a ticket</button>}
            </div>
          ) : (
            <ol className="queue">
              {waiting.map((t) => (
                <li key={t.key}>
                  <a href={`#/runs/${encodeURIComponent(t.key)}`}>
                    <Plate k={t.key} tone="person" />
                    <span className="what">
                      <b>{t.title}</b>
                      <span>{label(t.state)}: {firstSentence(bp.states[t.state]?.desc)}</span>
                    </span>
                    <span className="since" title={`Waiting since ${new Date(t.updated_at * 1000).toLocaleString()}`}>{since(t.updated_at, now)}</span>
                  </a>
                </li>
              ))}
            </ol>
          )}
          <Gates bp={bp} />
        </section>
        <section className="card reveal" style={{ ["--d" as string]: 4 }} aria-labelledby="f-title">
          <h2 id="f-title">Latest moves<small>from the run store</small></h2>
          {bp.recent.length === 0 ? (
            <p className="muted">Nothing has moved yet. Moves appear here the moment the runner makes them.</p>
          ) : (
            <ol className="feed">
              {bp.recent.slice(0, 10).map((r) => {
                const person = bp.states[r.to_state]?.human;
                return (
                  <li key={r.id} className={fresh.has(r.id) ? "fresh" : undefined}>
                    <span className="t" title={new Date(r.at * 1000).toLocaleString()}>{clock(r.at)}</span>
                    <span>
                      <span className="move">
                        <a href={`#/runs/${encodeURIComponent(r.ticket)}`} aria-label={`Open ${r.ticket}`} style={{ textDecoration: "none" }}>
                          <Plate k={r.ticket} tone={person ? "person" : "line"} />
                        </a>
                        <span>
                          {r.from_state ? `${label(r.from_state)} → ` : "entered at "}
                          <span className={`to${person ? " person" : ""}`}>{label(r.to_state)}</span>
                        </span>
                      </span>
                      {r.why && <span className="why">{tidy(r.why)}</span>}
                    </span>
                  </li>
                );
              })}
            </ol>
          )}
        </section>
      </div>
    </>
  );
}

/** Every station where a person acts, and how many tickets sit at each: where people's attention goes. */
function Gates({ bp }: { bp: BP }) {
  const gates = Object.entries(bp.states).filter(([, s]) => s.human && !s.terminal)
    .map(([id, s]) => ({ id, n: bp.tickets[id]?.length ?? 0, global: s.global }))
    .sort((a, b) => Number(a.global) - Number(b.global));
  return (
    <div className="gates">
      <h3>Where people act on this line</h3>
      <ul>
        {gates.map((g) => (
          <li key={g.id} className={g.n ? "on" : undefined}>
            <i aria-hidden="true" />
            <span title={bp.states[g.id].desc}>{label(g.id)}{g.global ? ", from any station" : ""}</span>
            <b>{g.n}<span className="sr"> {g.n === 1 ? "ticket" : "tickets"}</span></b>
          </li>
        ))}
      </ul>
    </div>
  );
}

const firstSentence = (s?: string) => (s ?? "").split(/(?<=\.)\s/)[0].replace(/\.$/, "");

function LineMap({ bp, geo, W, go, fresh, live }: { bp: BP; geo: ReturnType<typeof geometry>; W: number; go: Go; fresh: Set<number>; live: boolean }) {
  const { pos, track, len, sidings, H, labelY, dividerY } = geo;
  const arrivals = new Set(bp.recent.filter((x) => fresh.has(x.id)).map((x) => x.ticket));
  const prev = useRef<Record<string, string>>({});
  const svgRef = useRef<SVGSVGElement>(null);
  const stationOf: Record<string, string> = {};
  for (const [state, list] of Object.entries(bp.tickets)) for (const t of list) stationOf[t.key] = state;
  const movedNow = new Set(Object.keys(stationOf).filter((k) => prev.current[k] && prev.current[k] !== stationOf[k]));
  useEffect(() => {
    prev.current = stationOf;
  });
  // A ticket glides only for a moment after its own station or stack slot changes. Resizes, theme switches and
  // re-renders never animate a token, so a plate can never be caught between two layouts.
  const slot = useRef<Record<string, string>>({});
  const glideUntil = useRef<Record<string, number>>({});

  // On a phone the map scrolls: open it on the first station where a person is needed.
  useEffect(() => {
    const scroller = svgRef.current?.parentElement;
    if (!scroller || scroller.scrollWidth <= scroller.clientWidth) return;
    const xs = Object.entries(bp.tickets)
      .filter(([s, l]) => l.length && bp.states[s]?.human && pos[s] && pos[s].row !== 2)
      .map(([s]) => pos[s].x);
    // Every amber station on the top row sits inside the first screen at 980px, so the line opens at its start.
    if (xs.length) scroller.scrollLeft = Math.max(0, Math.min(...xs) - 320);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const tokens: { key: string; title: string; paused: boolean; state: string; x: number; y: number; o: number; extra?: number }[] = [];
  const more: { state: string; n: number; x: number; y: number; keys: string[] }[] = [];
  let o = 0;
  for (const [state, list] of Object.entries(bp.tickets)) {
    const p = pos[state];
    if (!p) continue;
    const xy = (i: number) =>
      p.row === 2 ? { x: p.x - TOKEN_W / 2 + i * (TOKEN_W + 8), y: p.y - 46 } // above its own ring, then to the right
        : p.lane > 0 ? { x: p.x - TOKEN_W / 2, y: p.y - 46 } // the siding holds one plate; more show as a count on it
        : p.row === 0 ? { x: p.x - TOKEN_W / 2, y: p.y - 46 - i * STEP_Y } // newest nearest the line
        : { x: p.x - TOKEN_W / 2, y: p.y + 20 + i * STEP_Y }; // the return row hangs below its stations
    const cap = p.lane > 0 ? 1 : STACK;
    list.slice(0, cap).forEach((t, i) => tokens.push({ ...t, state, ...xy(i), o: o++, extra: p.lane > 0 && i === 0 && list.length > 1 ? list.length - 1 : undefined }));
    if (p.lane === 0 && list.length > STACK) more.push({ state, n: list.length - STACK, ...xy(STACK), keys: list.slice(STACK).map((t) => t.key) });
  }

  return (
    <svg ref={svgRef} className={`line-map${live ? "" : " idle"}`} width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="group"
      aria-label="The blueprint as a line: stations and the tickets at them">
      {sidings.map((d, i) => <path key={i} d={d} className="siding" />)}
      <path d={track} className="track" />
      <path d={track} className="track glow" />
      <path d={track} className={`track lit${ENTERING ? " drawn" : ""}`} style={{ ["--len" as string]: len }} />
      {live && (
        // The runner is ticking: one light travels the line now and then. It stops the moment the line does.
        <g className="runner-light" style={{ offsetPath: `path('${track}')` }} aria-hidden="true">
          <circle r={9} className="glow" /><circle r={3.5} className="core" />
        </g>
      )}
      {bp.layout.globals.length > 0 && (
        <>
          <text className="row-label" x={PADL - 24} y={labelY}>From any station, when needed</text>
          <line className="divider" x1={PADL - 24} x2={W - PADR + 60} y1={dividerY} y2={dividerY} />
        </>
      )}

      {Object.entries(pos).map(([id, p]) => {
        const s = bp.states[id];
        if (!s) return null;
        const n = bp.tickets[id]?.length ?? 0;
        const cls = ["station", s.human && "person", !s.built && "unbuilt", s.terminal && "terminal", n && "busy"].filter(Boolean).join(" ");
        const above = p.row === 1 && p.lane === 0; // the return row carries its names above the line
        return (
          <g key={id} className={cls} style={{ ["--o" as string]: p.order }}>
            <title>{`${label(id)}${s.human ? " (a person acts)" : ""}: ${s.desc}`}</title>
            {n > 0 && <circle className="halo" cx={p.x} cy={p.y} r={16} />}
            <circle className="ring" cx={p.x} cy={p.y} r={id === bp.start ? 7 : 6} />
            <StationLabel x={p.x} y={above ? p.y - 24 : p.y + 28} up={above} text={label(id)} />
          </g>
        );
      })}

      {tokens.map((t) => {
        const person = bp.states[t.state]?.human;
        const mover = movedNow.has(t.key);
        const here = `${t.state}:${t.o}:${t.y}`;
        const was = slot.current[t.key];
        if (was && was.split(":")[0] !== t.state) glideUntil.current[t.key] = Date.now() + 1400;
        else if (was && was !== here && was.split(":")[2] !== String(t.y)) glideUntil.current[t.key] = Date.now() + 700;
        slot.current[t.key] = here;
        const glide = (glideUntil.current[t.key] ?? 0) > Date.now();
        const w = t.extra ? TOKEN_W + 28 : TOKEN_W;
        return (
          <g key={t.key} className={`token${person ? " person" : ""}${t.paused ? " paused" : ""}${glide ? " glide" : ""}${mover ? " mover" : ""}${arrivals.has(t.key) ? " arrived" : ""}`}
            style={{ transform: `translate(${t.extra ? t.x - 14 : t.x}px, ${t.y}px)` }}
            tabIndex={0} role="link"
            aria-label={`${t.key} at ${label(t.state)}${person ? ", waiting on a person" : ""}${t.paused ? ", paused" : ""}${t.extra ? `, and ${t.extra} more here` : ""}`}
            onClick={() => go("runs", t.key)}
            onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go("runs", t.key); } }}>
            <title>{`${t.key}: ${t.title}`}</title>
            <g className="token-in" style={{ ["--o" as string]: t.o }}>
              <rect className="hit" x={-4} y={-9} width={w + 8} height={44} fill="transparent" />
              {/* water-drop ring: the plate's own border travels out and fades. Drawn first, so the plate covers it. */}
              {!t.paused && !bp.states[t.state]?.terminal && (
                <rect className="ripple" width={w} height={TOKEN_H} rx={6} aria-hidden="true"
                  style={{ ["--sx" as string]: (w + 52) / w, ["--sy" as string]: (TOKEN_H + 36) / TOKEN_H }} />
              )}
              <rect width={w} height={TOKEN_H} rx={6} />
              <text x={TOKEN_W / 2} y={17.5} textAnchor="middle">{t.key}</text>
              {t.extra ? <text className="extra" x={TOKEN_W + 12} y={17.5} textAnchor="middle">+{t.extra}</text> : null}
            </g>
          </g>
        );
      })}
      {more.map((m) => (
        <g key={m.state} className="token more" style={{ transform: `translate(${m.x}px, ${m.y}px)` }}>
          <title>{m.keys.join(", ")}</title>
          <rect width={TOKEN_W} height={TOKEN_H} rx={6} />
          <text x={TOKEN_W / 2} y={17.5} textAnchor="middle">+{m.n} more</text>
        </g>
      ))}
    </svg>
  );
}

/** Long station names wrap onto two lines so neighbours never collide. Above the line, they stack upward. */
function StationLabel({ x, y, text, up }: { x: number; y: number; text: string; up?: boolean }) {
  const words = text.split(" ");
  const lines = words.length > 2 ? [words.slice(0, words.length - 2).join(" "), words.slice(-2).join(" ")] : [text];
  const top = up ? y - (lines.length - 1) * 16 : y;
  return (
    <text x={x} y={top} textAnchor="middle">
      {lines.map((l, i) => <tspan key={i} x={x} dy={i ? 16 : 0}>{l}</tspan>)}
    </text>
  );
}

/** Phones: tickets that left the line (blocked, escalated, …) as a plain list, so they are never scrolled away. */
function OffLine({ bp, go }: { bp: BP; go: Go }) {
  const off = bp.layout.globals.flatMap((g) => (bp.tickets[g] ?? []).map((t) => ({ ...t, state: g })));
  if (!off.length) return null;
  return (
    <ul className="offline" aria-label="Tickets off the line">
      {off.map((t) => (
        <li key={t.key}>
          <button className="btn small person" onClick={() => go("runs", t.key)}>
            <Waits size={14} /><span className="mono">{t.key}</span> {label(t.state)}: a person acts
          </button>
        </li>
      ))}
    </ul>
  );
}

/** Loading: the ledger and the line at their final size, rings at 40%, so nothing jumps when the data lands. */
function LineSkeleton() {
  const W = 1200, rows = [110, 440];
  return (
    <div aria-busy="true" aria-label="Reading stages/blueprint.yaml">
      <div className="band">
      <div className="band-head"><p className="page">The line</p><h1 style={{ opacity: 0.6 }}>Reading the blueprint…</h1></div>
      <div className="ledger">
        {[0, 1, 2, 3].map((i) => (
          <div className="stat" key={i}><div className="skeleton"><span style={{ height: 32, width: "40%" }} /><span style={{ width: "70%" }} /><span style={{ width: "55%" }} /></div></div>
        ))}
      </div>
      </div>
      <div className="card map-card" style={{ marginTop: "var(--gap)" }}>
        <svg className="ghost-map" viewBox={`0 0 ${W} 600`} preserveAspectRatio="xMidYMid meet" aria-hidden="true">
          <path d={`M 76 ${rows[0]} H ${W - 160} A 52 52 0 0 1 ${W - 108} ${rows[0] + 52} V ${rows[1] - 52} A 52 52 0 0 1 ${W - 160} ${rows[1]} H 76`} />
          {rows.map((y) => Array.from({ length: 9 }, (_, i) => <circle key={`${y}${i}`} cx={76 + (i * (W - 236)) / 8} cy={y} r={7} />))}
        </svg>
      </div>
    </div>
  );
}
