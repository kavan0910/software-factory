import { useEffect, useMemo, useRef, useState } from "react";
import { ago, clock, label, useLive, usd, type TicketRow } from "../api";
import type { Go } from "../App";

type BP = {
  start: string;
  states: Record<string, { desc: string; human: boolean; terminal: boolean; global: boolean; built: boolean }>;
  transitions: { from: string; to: string; when: string | null }[];
  layout: { nodes: { id: string; rank: number; lane: number }[]; globals: string[]; ranks: number };
  tickets: Record<string, { key: string; title: string; paused: boolean }[]>;
  recent: { id: number; ticket: string; from_state: string | null; to_state: string; why: string; at: number }[];
};

const W = 1200;
const PADX = 64;
const PADR = 150; // room for the U-turn between the rows
const ROW1 = 150;
const ROW2 = 360;
const GLOBAL_Y = 530;
const H = 590;
const STACK = 3; // tokens shown per station; more collapse into "+n"
const TOKEN_W = 96;

/** The line snakes: ranks left to right on the top row, then back right to left on the second, like a transit
 *  map. Positions come from the blueprint's own ranks, so a new state appears in the right place by itself. */
function place(bp: BP) {
  const ranks = bp.layout.ranks;
  const perRow = Math.ceil(ranks / 2);
  const step = (W - PADX - PADR) / Math.max(1, perRow - 1);
  const pos: Record<string, { x: number; y: number; row: number }> = {};
  for (const n of bp.layout.nodes) {
    const row = n.rank < perRow ? 0 : 1;
    const col = row === 0 ? n.rank : perRow - 1 - (n.rank - perRow);
    const x = PADX + col * step;
    const base = row === 0 ? ROW1 : ROW2;
    pos[n.id] = { x, y: base + n.lane * 92, row };
  }
  const g = bp.layout.globals;
  const gstep = (W - 2 * PADX) / Math.max(1, g.length + 1);
  g.forEach((id, i) => (pos[id] = { x: PADX + gstep * (i + 1), y: GLOBAL_Y, row: 2 }));
  return { pos, perRow, step };
}

export function Blueprint({ version, go, now }: { version?: string; go: Go; now?: number }) {
  const { data: bp, error } = useLive<BP>("/api/blueprint", version);
  const { data: tickets } = useLive<TicketRow[]>("/api/tickets", version);
  const seen = useRef<Set<number>>(new Set());
  const [fresh, setFresh] = useState<Set<number>>(new Set());

  useEffect(() => {
    if (!bp) return;
    const ids = bp.recent.map((r) => r.id);
    if (seen.current.size) setFresh(new Set(ids.filter((i) => !seen.current.has(i))));
    ids.forEach((i) => seen.current.add(i));
  }, [bp]);

  const geo = useMemo(() => (bp ? place(bp) : null), [bp]);
  if (error) return <p className="error">The console can't read the blueprint: {error}</p>;
  if (!bp || !geo) return <div className="empty">Reading stages/blueprint.yaml…</div>;

  const active = (tickets ?? []).filter((t) => !t.terminal);
  const waiting = active.filter((t) => t.human);
  const lastMove = bp.recent[0];
  const spent = (tickets ?? []).reduce((a, t) => a + t.cost_usd, 0);

  return (
    <>
      <section className="head">
        <div>
          <h1>The line</h1>
          <p>
            {active.length === 0
              ? "No ticket is on the line. Start one, or assign a ticket to the Factory Bot."
              : `${active.length} ${active.length === 1 ? "ticket is" : "tickets are"} on the line; ${waiting.length} ${waiting.length === 1 ? "waits" : "wait"} on a person.`}
            {lastMove ? ` Last move ${ago(lastMove.at, now)}: ${lastMove.ticket} to ${label(lastMove.to_state)}.` : ""}
          </p>
        </div>
        <div className="right legend" aria-label="Legend">
          <span><i />The factory works</span>
          <span><i className="person" />A person acts</span>
          <span><i className="unbuilt" />Declared, built in a later phase</span>
        </div>
      </section>

      <div className="grid" style={{ marginBottom: 16 }}>
        <Stat v={String(active.length)} k="On the line" s={`${(tickets ?? []).length} tickets in all`} />
        <Stat v={String(waiting.length)} k="Waiting on a person" s={waiting.map((t) => t.key).join(", ") || "nobody"} person={waiting.length > 0} />
        <Stat v={String((tickets ?? []).filter((t) => ["merged", "monitor", "done"].includes(t.state)).length)} k="Merged by people" s="the factory never merges" />
        <Stat v={usd(spent, 2)} k="Spent on tickets" s="scorers and improver counted apart" />
      </div>

      <div className="grid" style={{ alignItems: "start" }}>
        <div className="card span-8 map-card" style={{ padding: "12px 12px 4px" }}>
          <LineMap bp={bp} geo={geo} go={go} fresh={fresh} />
        </div>
        <div className="card span-4">
          <h2>Latest moves<small>from the run store</small></h2>
          {bp.recent.length === 0 ? (
            <p className="muted">Nothing has moved yet.</p>
          ) : (
            <ol className="feed">
              {bp.recent.slice(0, 9).map((r) => (
                <li key={r.id} className={fresh.has(r.id) ? "fresh" : undefined}>
                  <span className="t">{clock(r.at)}</span>
                  <span>
                    <a href={`#/runs/${encodeURIComponent(r.ticket)}`}>{r.ticket}</a>{" "}
                    {r.from_state ? `${label(r.from_state)} → ` : "entered at "}
                    <b style={{ fontWeight: 500, color: bp.states[r.to_state]?.human ? "var(--person)" : "var(--text)" }}>
                      {label(r.to_state)}
                    </b>
                    {r.why && <span className="why">{r.why}</span>}
                  </span>
                </li>
              ))}
            </ol>
          )}
        </div>
      </div>
    </>
  );
}

function Stat({ v, k, s, person }: { v: string; k: string; s: string; person?: boolean }) {
  return (
    <div className="card lit stat span-3">
      <div className="v" style={person ? { color: "var(--person)" } : undefined}>{v}</div>
      <div className="k">{k}</div>
      <div className="s">{s}</div>
    </div>
  );
}

function LineMap({ bp, geo, go, fresh }: { bp: BP; geo: ReturnType<typeof place>; go: Go; fresh: Set<number> }) {
  const { pos, perRow } = geo;
  const spine = bp.layout.nodes.filter((n) => n.lane === 0).sort((a, b) => a.rank - b.rank);
  const first = pos[spine[0].id];
  const turnTop = pos[spine[Math.min(perRow - 1, spine.length - 1)].id];
  const last = pos[spine[spine.length - 1].id];
  const r = (ROW2 - ROW1) / 2; // the U-turn reaches turnTop.x + r, inside PADR
  const track = `M ${first.x} ${ROW1} H ${turnTop.x} A ${r} ${r} 0 0 1 ${turnTop.x} ${ROW2} H ${last.x}`;
  const len = turnTop.x - first.x + Math.PI * r + (turnTop.x - last.x);
  const branches = bp.transitions.filter(
    (t) => bp.layout.nodes.find((n) => n.id === t.to)?.lane && pos[t.from] && !bp.states[t.from].global,
  );
  const arrivals = new Set(bp.recent.filter((r) => fresh.has(r.id)).map((r) => r.ticket));

  const tokens: { key: string; title: string; paused: boolean; state: string; x: number; y: number }[] = [];
  const more: { state: string; n: number; x: number; y: number; keys: string[] }[] = [];
  for (const [state, list] of Object.entries(bp.tickets)) {
    const p = pos[state];
    if (!p) continue;
    list.slice(0, STACK).forEach((t, i) => tokens.push({ ...t, state, x: p.x - TOKEN_W / 2, y: p.y - 62 - i * 34 }));
    if (list.length > STACK)
      more.push({ state, n: list.length - STACK, x: p.x - TOKEN_W / 2, y: p.y - 62 - STACK * 34, keys: list.slice(STACK).map((t) => t.key) });
  }

  return (
    <svg className="line-map" viewBox={`0 0 ${W} ${H}`} role="group" aria-label="The blueprint as a line: stations and the tickets at them">
      <path d={track} className="track" />
      <path d={track} className="track drawn" style={{ ["--len" as string]: len }} />
      {branches.map((t, i) => (
        <path key={i} className="branch" d={`M ${pos[t.from].x} ${pos[t.from].y} L ${pos[t.to].x} ${pos[t.to].y}`} />
      ))}
      <text className="row-label" x={PADX - 20} y={GLOBAL_Y - 44}>From any station, when needed</text>
      <line x1={PADX - 20} x2={W - PADX + 20} y1={GLOBAL_Y - 34} y2={GLOBAL_Y - 34} stroke="var(--hair)" />

      {Object.entries(pos).map(([id, p]) => {
        const s = bp.states[id];
        const n = bp.tickets[id]?.length ?? 0;
        const cls = ["station", s.human && "person", !s.built && "unbuilt", s.terminal && "terminal", n && "busy"]
          .filter(Boolean).join(" ");
        return (
          <g key={id} className={cls}>
            <title>{`${label(id)}: ${s.desc}`}</title>
            {n > 0 && <circle className="halo" cx={p.x} cy={p.y} r={18} />}
            <circle className="ring" cx={p.x} cy={p.y} r={id === bp.start ? 8 : 7} />
            <StationLabel x={p.x} y={p.y + 32} text={label(id)} />
          </g>
        );
      })}

      {tokens.map((t) => {
        const person = bp.states[t.state]?.human;
        return (
          <g
            key={t.key}
            className={`token${person ? " person" : ""}${t.paused ? " paused" : ""}${arrivals.has(t.key) ? " arrived" : ""}`}
            style={{ transform: `translate(${t.x}px, ${t.y}px)` }}
            tabIndex={0}
            role="link"
            aria-label={`${t.key} at ${label(t.state)}${person ? ", waiting on a person" : ""}${t.paused ? ", paused" : ""}`}
            onClick={() => go("runs", t.key)}
            onKeyDown={(e) => (e.key === "Enter" || e.key === " ") && go("runs", t.key)}
          >
            <title>{`${t.key}: ${t.title}`}</title>
            <rect width={TOKEN_W} height={28} rx={14} />
            <text x={TOKEN_W / 2} y={19} textAnchor="middle">{t.key}</text>
          </g>
        );
      })}
      {more.map((m) => (
        <g key={m.state} className="token more" style={{ transform: `translate(${m.x}px, ${m.y}px)` }}>
          <title>{m.keys.join(", ")}</title>
          <rect width={TOKEN_W} height={28} rx={14} />
          <text x={TOKEN_W / 2} y={19} textAnchor="middle">+{m.n} more</text>
        </g>
      ))}
    </svg>
  );
}

/** Two-word station names wrap onto two lines so neighbours never collide at this size. */
function StationLabel({ x, y, text }: { x: number; y: number; text: string }) {
  const words = text.split(" ");
  const lines = words.length > 2 ? [words.slice(0, words.length - 2).join(" "), words.slice(-2).join(" ")] : [text];
  return (
    <text x={x} y={y} textAnchor="middle">
      {lines.map((l, i) => <tspan key={i} x={x} dy={i ? 18 : 0}>{l}</tspan>)}
    </text>
  );
}
