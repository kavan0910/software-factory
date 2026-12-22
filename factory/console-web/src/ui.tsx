import { useEffect, useId, useRef, useState, type KeyboardEvent as RKeyboardEvent, type ReactNode } from "react";
import { AnimatePresence, motion, type Transition } from "motion/react";
import { station } from "./stations";

/* The console's shared parts: one icon set (24px grid), page heads, tabs and segmented controls whose selection glides,
   rows, status words, dialogs and drawers, figures that tween from their last value, and the charts. */

/** One spring for everything that glides, one curve for everything that arrives. */
export const GLIDE: Transition = { type: "spring", stiffness: 420, damping: 36, mass: 0.8 };
export const EASE = [0.22, 1, 0.36, 1] as const;

const ICONS = {
  home: "M3 10.5 12 3l9 7.5M5 9v11h5v-6h4v6h5V9",
  line: "M5 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM12 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM19 10a2 2 0 1 0 0 4 2 2 0 0 0 0-4zM7 12h3M14 12h3",
  runs: "M9 6h11M9 12h11M9 18h11M4.5 6h.01M4.5 12h.01M4.5 18h.01",
  dashboard: "M4 4h7v9H4zM13 4h7v5h-7zM13 11h7v9h-7zM4 15h7v5H4z",
  scorers: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM8 12.5l2.7 2.7L16 9.8",
  benchmarks: "M22 7l-8.5 8.5-5-5L2 17M16 7h6v6",
  definition: "M8 6 3 12l5 6M16 6l5 6-5 6M14 4l-4 16",
  plus: "M12 5v14M5 12h14",
  pause: "M9 5v14M15 5v14",
  play: "M7 5l12 7-12 7z",
  person: "M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM4 21c1.5-4 4.5-6 8-6s6.5 2 8 6",
  check: "M5 13l4 4L19 7",
  x: "M6 6l12 12M18 6L6 18",
  external: "M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5",
  terminal: "M4 6l5 5-5 5M12 18h8",
  sun: "M12 4V2M12 22v-2M4 12H2M22 12h-2M5.6 5.6 4.2 4.2M19.8 19.8l-1.4-1.4M5.6 18.4l-1.4 1.4M19.8 4.2l-1.4 1.4M12 16a4 4 0 1 0 0-8 4 4 0 0 0 0 8z",
  moon: "M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z",

  auto: "M4 5h16v11H4zM9 20h6M12 16v4",
  hold: "M12 3l9 16H3zM12 10v4M12 17v.5",
  send: "M4 12l16-8-6 16-3-7z",
  steer: "M4 18c4-1 6-4 8-8s4-6 8-6M16 4h4v4",
  doc: "M7 3h7l5 5v13H7zM14 3v5h5",
  arrow: "M5 12h14M13 6l6 6-6 6",
  menu: "M4 6h16M4 12h16M4 18h16",
  users: "M9 11a4 4 0 1 0 0-8 4 4 0 0 0 0 8zM2.5 20.5C3.1 17.1 5.7 15 9 15s5.9 2.1 6.5 5.5M16 3.4a4 4 0 0 1 0 7.2M18.5 15.2c1.8.8 2.8 2.5 3 5.3",
  key: "M21 2l-2 2M11.4 11.6a5.5 5.5 0 1 1-7.8 7.8 5.5 5.5 0 0 1 7.8-7.8zM11.4 11.6 15.5 7.5M15.5 7.5l3 3L22 7l-3-3M15.5 7.5 19 4",
  chevron: "M6 9l6 6 6-6",
  projects: "M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z",
  repo: "M6 3v12M18 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM6 21a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM18 9a9 9 0 0 1-9 9",
  logout: "M10 4H5.5A1.5 1.5 0 0 0 4 5.5v13A1.5 1.5 0 0 0 5.5 20H10M15 8l4 4-4 4M19 12H9",
  settings: "M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6zM19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z",
  search: "M11 18a7 7 0 1 0 0-14 7 7 0 0 0 0 14zM20 20l-4-4",
  clock: "M12 21a9 9 0 1 0 0-18 9 9 0 0 0 0 18zM12 7v5l3.5 2",
  back: "M15 6l-6 6 6 6",
  next: "M9 6l6 6-6 6",
  side: "M4 5h16v14H4zM9.5 5v14",
  shield: "M12 3l7.5 3v5.5c0 4.4-3 8-7.5 9.5-4.5-1.5-7.5-5.1-7.5-9.5V6zM9 12l2.2 2.2L15.2 10",
  book: "M12 6.5C10.5 5 8 4.5 3 4.5v13c5 0 7.5.5 9 2 1.5-1.5 4-2 9-2v-13c-5 0-7.5.5-9 2zM12 6.5v13",
} as const;
export type IconName = keyof typeof ICONS;

export function Icon({ name, size = 18, label }: { name: IconName; size?: number; label?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth={1.5}
      strokeLinecap="round" strokeLinejoin="round" className="icon"
      {...(label ? { role: "img", "aria-label": label } : { "aria-hidden": true })}>
      <path d={ICONS[name]} />
    </svg>
  );
}

/** A ticket key: real identifiers are the one place in a row that uses the mono face. */
export function Plate({ k }: { k: string; tone?: "line" | "person" | "done" }) {
  return <span className="key">{k}</span>;
}

const reduced = () => typeof window !== "undefined" && window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;

/** The entrance plays once per browser session, on the first page the person opens. */
function firstVisit(): boolean {
  try {
    if (sessionStorage.getItem("entered")) return false;
    sessionStorage.setItem("entered", "1");
  } catch {
    /* private mode: play it */
  }
  return true;
}
export const ENTERING = firstVisit();

/** A figure that settles: it counts from its last value to the new one (from zero only on the entrance). */
export function Figure({ value, format, delay = 0 }: { value: number; format: (n: number) => string; delay?: number }) {
  const [shown, setShown] = useState(value);
  const from = useRef(shown);
  useEffect(() => {
    if (reduced()) {
      setShown(value);
      return;
    }
    const start = from.current;
    if (start === value) return;
    let raf = 0;
    const t0 = performance.now() + delay;
    const dur = 480;
    const step = (t: number) => {
      const p = Math.min(1, Math.max(0, (t - t0) / dur));
      const e = 1 - Math.pow(1 - p, 3);
      const v = start + (value - start) * e;
      from.current = v;
      setShown(v);
      if (p < 1) raf = requestAnimationFrame(step);
    };
    raf = requestAnimationFrame(step);
    return () => cancelAnimationFrame(raf);
  }, [value, delay]);
  return <span className="figure"><span className="sr">{format(value)}</span><span aria-hidden="true">{format(shown)}</span></span>;
}

/** Spend per day, drawn small: the open day (today) is marked hollow because it is still filling. */
export function Spark({ points, label, openLast }: { points: number[]; label: string; openLast?: boolean }) {
  if (points.length < 2) return null;
  const W = 120, H = 32, max = Math.max(...points, 1e-9);
  const xy = points.map((p, i) => [(i / (points.length - 1)) * (W - 4) + 2, H - 3 - (p / max) * (H - 8)] as const);
  const d = xy.map(([x, y], i) => `${i ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`).join(" ");
  const [lx, ly] = xy[xy.length - 1];
  return (
    <svg className="spark" width={W} height={H} viewBox={`0 0 ${W} ${H}`} role="img" aria-label={label}>
      <path d={d} className="spark-line" />
      <circle cx={lx} cy={ly} r={3} className={openLast ? "spark-open" : "spark-dot"} />
    </svg>
  );
}

export type Series = { label: string; value: number; note?: string; t?: number }[];

/** One main chart: spend per day as an area, the day still open drawn hollow, a readable figure on hover or focus. */
export function AreaChart({ data, format, height = 240, caption }: { data: Series; format: (n: number) => string; height?: number; caption: string }) {
  const id = useId().replace(/:/g, "");
  const box = useRef<HTMLDivElement>(null);
  const [w, setW] = useState(640);
  const [hover, setHover] = useState<number | null>(null);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setW(Math.max(280, Math.round(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  if (!data.length) return <p className="muted">No spend recorded yet.</p>;
  const L = 56, R = 16, T = 16, B = 32;
  const max = niceMax(Math.max(...data.map((d) => d.value)));
  const timed = data.every((d) => d.t !== undefined) && data.length > 1;
  const t0 = timed ? data[0].t! : 0, t1 = timed ? data[data.length - 1].t! : 1;
  const x = (i: number) => L + (data.length === 1 ? (w - L - R) / 2
    : timed ? ((data[i].t! - t0) / Math.max(1, t1 - t0)) * (w - L - R) : (i / (data.length - 1)) * (w - L - R));
  const y = (v: number) => T + (1 - v / max) * (height - T - B);
  const line = data.map((d, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(d.value).toFixed(1)}`).join(" ");
  const area = `${line} L${x(data.length - 1)} ${height - B} L${x(0)} ${height - B} Z`;
  const ticks = [0, 0.5, 1].map((t) => t * max);
  const every = Math.max(1, Math.ceil(data.length / Math.max(2, Math.floor((w - L - R) / 72))));
  const h = hover ?? data.length - 1;
  return (
    <figure className="chart" ref={box}>
      <svg width={w} height={height} viewBox={`0 0 ${w} ${height}`} role="img" aria-label={caption}
        onPointerLeave={() => setHover(null)}>
        <defs>
          <linearGradient id={`ag${id}`} x1="0" x2="0" y1="0" y2="1">
            <stop offset="0" stopColor="var(--ink)" stopOpacity="0.12" />
            <stop offset="1" stopColor="var(--ink)" stopOpacity="0" />
          </linearGradient>
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line x1={L} x2={w - R} y1={y(t)} y2={y(t)} className="grid" />
            <text x={L - 10} y={y(t) + 4} textAnchor="end" className="tick">{format(t)}</text>
          </g>
        ))}
        {data.map((d, i) => i % every === 0 || i === data.length - 1 ? (
          <text key={d.label} x={x(i)} y={height - 10} textAnchor="middle" className="tick">{d.label}</text>
        ) : null)}
        <path d={area} fill={`url(#ag${id})`} className="area" />
        <path d={line} className="series" />
        <line x1={x(h)} x2={x(h)} y1={T} y2={height - B} className="cursor" />
        {data.map((d, i) => (
          <g key={d.label} className="pt" tabIndex={0} role="img" aria-label={`${d.label}: ${format(d.value)}${d.note ? `, ${d.note}` : ""}`}
            onPointerEnter={() => setHover(i)} onFocus={() => setHover(i)} onBlur={() => setHover(null)}>
            {(() => { // the hover zone for this day, kept inside the plot
              const half = Math.max(10, (w - L - R) / Math.max(1, data.length - 1) / 2);
              const x0 = Math.max(L, x(i) - half), x1 = Math.min(w - R, x(i) + half);
              return <rect x={x0} y={T} width={Math.max(0, x1 - x0)} height={height - T - B} fill="transparent" />;
            })()}
            <circle cx={x(i)} cy={y(d.value)} r={i === h ? 4.5 : 3} className={i === data.length - 1 ? "open" : "dot"} />
          </g>
        ))}
      </svg>
      <div className="chart-read" aria-hidden="true">
        <b>{format(data[h].value)}</b> <span>{data[h].label}{data[h].note ? `, ${data[h].note}` : ""}</span>
      </div>
      <figcaption className="faint">{caption}</figcaption>
    </figure>
  );
}

function niceMax(v: number) {
  if (v <= 0) return 1;
  const p = Math.pow(10, Math.floor(Math.log10(v)));
  for (const m of [1, 2, 2.5, 5, 10]) if (v <= m * p) return m * p;
  return 10 * p;
}

/** Horizontal bars: name, rounded bar, figure. A tone is a meaning (person = time on people, fail = under the bar). */
export function Bars({ rows, max, fmt, tone, marks }: {
  rows: { name: ReactNode; key?: string; value: number; tone?: "person" | "fail"; hint?: string }[];
  max?: number; fmt: (v: number) => string; tone?: "person" | "fail"; marks?: { at: number; label: string }[];
}) {
  const top = max ?? Math.max(1e-9, ...rows.map((r) => r.value));
  if (!rows.length) return <p className="muted">Nothing recorded yet.</p>;
  return (
    <div className="bars" role="list">
      {rows.map((r, i) => {
        const pct = top > 0 ? (r.value / top) * 100 : 0;
        return (
          <div className="bar" role="listitem" key={r.key ?? String(r.name)} style={{ ["--i" as string]: i }} title={r.key ?? (typeof r.name === "string" ? r.name : undefined)}
            aria-label={`${typeof r.name === "string" ? r.name : r.key}: ${fmt(r.value)}${r.hint ? `, ${r.hint}` : ""}`}>
            <span className="name" title={typeof r.name === "string" ? r.name : undefined}>{r.name}</span>
            <span className="track">
              {r.value > 0 ? <span className={`fill ${r.tone ?? tone ?? ""}`} style={{ width: `${Math.max(2, pct)}%` }} /> : <span className="zero" />}
              {marks?.map((m) => <span key={m.label} className="mark" style={{ left: `${(m.at / top) * 100}%` }} title={m.label} />)}
            </span>
            <span className="v">{fmt(r.value)}</span>
          </div>
        );
      })}
    </div>
  );
}

/** Shaped like what is coming, so nothing jumps when it arrives. */
export function Skeleton({ lines = 3, h }: { lines?: number; h?: number }) {
  return (
    <div className="skeleton" aria-hidden="true" style={h ? { height: h } : undefined}>
      {Array.from({ length: lines }, (_, i) => <span key={i} style={{ width: `${88 - i * 14}%` }} />)}
    </div>
  );
}

/** The person icon beside every "waits on a person" so the state never rests on colour alone. */
export function Waits({ size = 13 }: { size?: number }) {
  return <Icon name="person" size={size} label="waits on a person" />;
}

export type LineShape = { layout: { nodes: { id: string; rank: number; lane: number }[]; globals: string[]; ranks: number }; states: Record<string, { human: boolean; terminal: boolean }> };

/** Where a ticket is on the line, as a hairline with one mark: the line's signature, carried into every row.
 *  Tickets in a "from any station" state sit off the line, drawn as a hollow mark after its end. */
export function MiniLine({ bp, state }: { bp: LineShape | null; state: string }) {
  if (!bp) return null;
  const n = bp.layout.nodes.find((x) => x.id === state);
  const off = bp.layout.globals.includes(state);
  const human = bp.states[state]?.human;
  if (off || !n) return null; // blocked, escalated…: the status word already says so
  const pos = (n.rank / Math.max(1, bp.layout.ranks - 1)) * 100;
  return (
    <span className={`mini${human ? " person" : ""}`} aria-hidden="true">
      <span className="done" style={{ transform: `scaleX(${pos / 100})` }} />
      <i style={{ left: `${pos}%` }} />
    </span>
  );
}

/** A small, safe Markdown view for the run's reports (headings, lists, tables, code, bold, inline code).
 *  Built as React elements, never as HTML, so nothing in a report can run in the console. */
export function Markdown({ text }: { text: string }) {
  const out: ReactNode[] = [];
  const lines = text.replace(/\r/g, "").split("\n");
  const inline = (s: string, k: string): ReactNode[] =>
    s.split(/(`[^`]+`|\*\*[^*]+\*\*|\b_[^_]+_\b|\*[^*]+\*)/g).map((part, i) =>
      part.startsWith("`") && part.endsWith("`") && part.length > 1 ? <code key={k + i}>{part.slice(1, -1)}</code>
        : part.startsWith("**") && part.endsWith("**") && part.length > 3 ? <b key={k + i}>{part.slice(2, -2)}</b>
        : (part.startsWith("_") && part.endsWith("_") || part.startsWith("*") && part.endsWith("*")) && part.length > 2 ? <em key={k + i}>{part.slice(1, -1)}</em>
        : part);
  let i = 0;
  while (i < lines.length) {
    const ln = lines[i];
    if (ln.startsWith("```")) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) body.push(lines[i++]);
      i++;
      out.push(<pre className="block code" key={`c${i}`}>{body.join("\n")}</pre>);
    } else if (/^#{1,6}\s/.test(ln)) {
      const level = ln.match(/^#+/)![0].length;
      const Tag = (level <= 2 ? "h3" : "h4") as "h3" | "h4";
      out.push(<Tag key={`h${i}`}>{inline(ln.replace(/^#+\s*/, ""), `h${i}`)}</Tag>);
      i++;
    } else if (ln.trim().startsWith("|")) {
      const rows: string[][] = [];
      while (i < lines.length && lines[i].trim().startsWith("|")) {
        const cells = lines[i].trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        if (!cells.every((c) => /^:?-{2,}:?$/.test(c))) rows.push(cells);
        i++;
      }
      const [head, ...body] = rows;
      out.push(
        <div className="table-wrap" key={`t${i}`}><table>
          <thead><tr>{head.map((c, j) => <th key={j}>{inline(c, `th${i}${j}`)}</th>)}</tr></thead>
          <tbody>{body.map((r, a) => <tr key={a}>{r.map((c, j) => <td key={j} className={/^[$\-+]?[\d.,]+%?$|^\d+\/\d+$/.test(c) ? "num" : undefined}>{inline(c, `td${i}${a}${j}`)}</td>)}</tr>)}</tbody>
        </table></div>);
    } else if (/^\s*([-*]|\d+\.)\s/.test(ln)) {
      const ordered = /^\s*\d+\./.test(ln);
      const items: string[] = [];
      while (i < lines.length && /^\s*([-*]|\d+\.)\s/.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+\.)\s/, ""));
      const L = ordered ? "ol" : "ul";
      out.push(<L key={`l${i}`}>{items.map((t, j) => <li key={j}>{inline(t, `l${i}${j}`)}</li>)}</L>);
    } else if (!ln.trim()) {
      i++;
    } else {
      const para: string[] = [];
      while (i < lines.length && lines[i].trim() && !/^(#|\||```|\s*([-*]|\d+\.)\s)/.test(lines[i])) para.push(lines[i++]);
      out.push(<p key={`p${i}`}>{inline(para.join(" "), `p${i}`)}</p>);
    }
  }
  return <div className="md">{out}</div>;
}

/** An on/off switch. A button with role=switch, so it works with the keyboard and reads right to a screen reader. */
export function Switch({ checked, onChange, disabled, label, describedBy }: { checked: boolean; onChange: (on: boolean) => void; disabled?: boolean; label: string; describedBy?: string }) {
  return (
    <button type="button" role="switch" aria-checked={checked} aria-label={label} aria-describedby={describedBy} disabled={disabled}
      className="switch" onClick={() => onChange(!checked)}>
      <span className="knob" />
    </button>
  );
}

/* ------------------------------------------------------------------ words for where a ticket is */

export function StateChip({ state, human, terminal, paused, held }: { state: string; human: boolean; terminal?: boolean; paused?: boolean; held?: boolean }) {
  const waits = (human || !!held) && !terminal;
  return (
    <span className={`status${waits ? " person" : terminal ? " over" : ""}`} title={`${state}: ${held ? "it kept failing here, so it stopped for a person" : waits ? "waits on a person" : terminal ? "finished" : "the factory is working on it"}`}>
      {waits ? <Icon name="person" size={14} label="waits on a person" /> : terminal ? <Icon name={state === "rejected" ? "x" : "check"} size={14} /> : <i aria-hidden="true" />}
      {held ? `${station(state)} stopped` : station(state)}
      {paused && <span className="status person"><Icon name="pause" size={13} />Paused</span>}
    </span>
  );
}

/** A check result: always a word with its icon, never colour alone. */
export function Result({ ok, children }: { ok: boolean; children: ReactNode }) {
  return <span className={`result ${ok ? "pass" : "fail"}`}><Icon name={ok ? "check" : "x"} size={14} />{children}</span>;
}

/* ------------------------------------------------------------------ page head, empty and error states */

export function PageHead({ title, sub, children }: { title: ReactNode; sub?: ReactNode; children?: ReactNode }) {
  return (
    <header className="phead">
      <div>
        <h1>{title}</h1>
        {sub && <p>{sub}</p>}
      </div>
      {children && <div className="phead-acts">{children}</div>}
    </header>
  );
}

/** `page` when it stands for the whole page, so the page still has its one h1. */
export function Empty({ title, children, action, alert, page }: { title: string; children?: ReactNode; action?: ReactNode; alert?: boolean; page?: boolean }) {
  return (
    <div className="empty" role={alert ? "alert" : undefined}>
      {page ? <h1>{title}</h1> : <h2>{title}</h2>}
      {children}
      {action && <div className="row">{action}</div>}
    </div>
  );
}

/** A browser's words for "nothing answered" mean little to people. */
export const plain = (error: string) => (/failed to fetch|networkerror|load failed/i.test(error) ? "The factory isn't answering. It may be stopped or restarting." : error);

/** The server said no: what failed, its own words, and a way to try again. */
export function Failed({ what, error, retry }: { what: string; error: string; retry?: () => void }) {
  return (
    <Empty alert title={`The console can't read ${what}`} action={retry && <button className="btn" onClick={retry}>Try again</button>}>
      <p>{plain(error)}</p>
    </Empty>
  );
}

/* ------------------------------------------------------------------ segmented control and tabs: the selection glides */

type Opt<T extends string> = { id: T; label: ReactNode; count?: number | string; name?: string };

export function Seg<T extends string>({ label, value, options, onChange }: { label: string; value: T; options: Opt<T>[]; onChange: (v: T) => void }) {
  const id = useId();
  return (
    <div className="segm" role="group" aria-label={label}>
      {options.map((o) => (
        <button key={o.id} type="button" aria-pressed={o.id === value} aria-label={o.name} title={o.name} onClick={() => onChange(o.id)}>
          {o.id === value && <motion.span layoutId={`seg${id}`} className="segm-pill" transition={GLIDE} />}
          <span className="lbl">{o.label}{o.count !== undefined && <small>{o.count}</small>}</span>
        </button>
      ))}
    </div>
  );
}

/** Tabs with arrow keys. The panel is the caller's: `<TabPanel id tab>`. */
export function Tabs<T extends string>({ id, label, value, options, onChange }: { id: string; label: string; value: T; options: Opt<T>[]; onChange: (v: T) => void }) {
  const move = (e: RKeyboardEvent<HTMLDivElement>) => {
    const d = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!d) return;
    e.preventDefault();
    const i = options.findIndex((o) => o.id === value);
    const n = options[(i + d + options.length) % options.length];
    onChange(n.id);
    document.getElementById(`${id}-${n.id}`)?.focus();
  };
  return (
    <div className="tabs" role="tablist" aria-label={label} onKeyDown={move}>
      {options.map((o) => (
        <button key={o.id} type="button" role="tab" id={`${id}-${o.id}`} aria-selected={o.id === value} aria-controls={`${id}-panel`} tabIndex={o.id === value ? 0 : -1} onClick={() => onChange(o.id)}>
          {o.label}{o.count !== undefined && <small>{o.count}</small>}
          {o.id === value && <motion.span layoutId={`tab-${id}`} className="tab-ink" transition={GLIDE} />}
        </button>
      ))}
    </div>
  );
}

export function TabPanel({ id, tab, children }: { id: string; tab: string; children: ReactNode }) {
  return (
    <motion.div key={tab} role="tabpanel" id={`${id}-panel`} aria-labelledby={`${id}-${tab}`} className="tabpanel"
      initial={{ opacity: 0 }} animate={{ opacity: 1 }} transition={{ duration: 0.16, ease: EASE }}>
      {children}
    </motion.div>
  );
}

/* ------------------------------------------------------------------ figures, disclosure */

export function Stat({ label, value, note }: { label: string; value: ReactNode; note?: string }) {
  return (
    <div className="fig-stat">
      <dt title={note}>{label}</dt>
      <dd>{value}</dd>
    </div>
  );
}

export function More({ label, children, open }: { label: ReactNode; children: ReactNode; open?: boolean }) {
  return <details className="more" open={open}><summary><Icon name="next" size={14} />{label}</summary><div className="more-in">{children}</div></details>;
}

/* ------------------------------------------------------------------ dialog and drawer: the native element (focus trap,
   Escape, inert page), opened and closed by CSS transitions so both can be turned round halfway */

export function Dialog({ open, onClose, title, lede, children, kind = "dialog", busy }: {
  open: boolean; onClose: () => void; title: ReactNode; lede?: ReactNode; children: ReactNode; kind?: "dialog" | "drawer"; busy?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [lingers, setLingers] = useState(open);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open) {
      setLingers(true);
      if (!d.open) d.showModal();
      d.querySelector<HTMLElement>("[data-autofocus]")?.focus(); // now, never a frame later: someone may already be typing
      return;
    }
    if (d.open) d.close();
    const t = window.setTimeout(() => setLingers(false), 320);
    return () => window.clearTimeout(t);
  }, [open]);
  return (
    <dialog ref={ref} className={kind} aria-labelledby={id}
      onCancel={(e) => { e.preventDefault(); if (!busy) onClose(); }}
      onClose={() => { if (open) onClose(); }}
      onMouseDown={(e) => { if (e.target === ref.current && !busy) onClose(); }}>
      {(open || lingers) && (
        <div className="dialog-in">
          <div className="dhead">
            <h2 id={id}>{title}</h2>
            <button type="button" className="iconbtn" aria-label="Close" disabled={busy} onClick={onClose}><Icon name="x" /></button>
            {lede && <p>{lede}</p>}
          </div>
          <div className="dbody">{children}</div>
        </div>
      )}
    </dialog>
  );
}

/** A small panel that grows out of the button that opened it. Escape or a click outside closes it. */
export function Popover({ button, label, children, className = "", place = "up" }: {
  button: (p: { "aria-expanded": boolean; "aria-haspopup": "dialog"; onClick: () => void }) => ReactNode; label: string; children: (close: () => void) => ReactNode; className?: string; place?: "up" | "down";
}) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: Event) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); setOpen(false); box.current?.querySelector<HTMLElement>("button")?.focus(); } };
    document.addEventListener("pointerdown", away);
    document.addEventListener("keydown", esc, true);
    return () => { document.removeEventListener("pointerdown", away); document.removeEventListener("keydown", esc, true); };
  }, [open]);
  return (
    <div className={`pop-box ${className}`} ref={box}>
      {button({ "aria-expanded": open, "aria-haspopup": "dialog", onClick: () => setOpen((o) => !o) })}
      <AnimatePresence>
        {open && (
          <motion.div className={`pop ${place}`} role="dialog" aria-label={label}
            initial={{ opacity: 0, scale: 0.96, y: place === "up" ? 6 : -6 }} animate={{ opacity: 1, scale: 1, y: 0 }} exit={{ opacity: 0, scale: 0.98, transition: { duration: 0.1 } }}
            transition={{ duration: 0.18, ease: EASE }}>
            {children(() => setOpen(false))}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}
