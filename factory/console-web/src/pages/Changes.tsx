import { useState } from "react";
import { useLive } from "../api";
import { More, Result, Skeleton } from "../ui";

type Line = [sign: "+" | "-" | " ", old: number | null, now: number | null, text: string];
type File = {
  path: string; old_path: string | null; status: "added" | "deleted" | "renamed" | "changed"; binary: boolean;
  added: number; removed: number; hidden_lines: number; hunks: { heading: string; lines: Line[] }[];
};
type Data = { files: File[]; added: number; removed: number };
type PageShot = { path: string; n: number; before: boolean; after: boolean; changed: boolean };
export type Checked = {
  spec: { criteria: { given: string; when: string; then: string }[] } | null;
  verify?: {
    criteria?: { index: number; status: string; evidence: string }[];
    suites?: { name: string; ok: boolean }[];
    perf?: { ok: boolean } | null;
    sealed?: { status: string; passed?: number; total?: number };
    extra_checks?: { name: string; status: "pass" | "fail" | "advice" | "not checked"; line: string; data?: { pages?: PageShot[] } }[];
    security?: { findings: { severity: string; file: string; issue: string; fix: string }[]; unreviewed_chars?: number };
  };
};

const WORD = { added: "new", deleted: "deleted", renamed: "renamed", changed: "" };
const OPEN_UP_TO = 400; // lines: longer files start closed, so the page opens on something readable

/** The code change beside what it was checked against: a reviewer reads the spec, the results and the diff in one place. */
export function Changes({ ticketKey, version, checked, prUrl }: { ticketKey: string; version?: string; checked: Checked; prUrl?: string }) {
  const { data, error } = useLive<Data>(`/api/tickets/${encodeURIComponent(ticketKey)}/changes`, version);
  if (error && !data) return <p className="muted" role="alert">The change could not be read: {error}</p>;
  if (!data) return <Skeleton lines={8} />;
  if (!data.files.length) return <p className="muted">No code yet: the change shows here once the Dev has written it and the checks have started.</p>;
  const findings = checked.verify?.security?.findings ?? [];
  const placed = new Set(data.files.map((f) => f.path));
  return (
    <div className="changes">
      <Results checked={checked} loose={findings.filter((x) => !placed.has(x.file))} />
      <Pages ticketKey={ticketKey} version={version} shots={checked.verify?.extra_checks?.find((c) => c.data?.pages)?.data?.pages ?? []} />
      <p className="total">
        <span>{data.files.length} {data.files.length === 1 ? "file" : "files"}</span><Count added={data.added} removed={data.removed} />
        {prUrl && <a href={prUrl} target="_blank" rel="noreferrer">Review it on the pull request</a>}
      </p>
      {data.files.map((f) => <FileDiff key={f.path} f={f} findings={findings.filter((x) => x.file === f.path)} />)}
    </div>
  );
}

/** Pages that look different, main beside this change. Whether they look right is the reviewer's call. */
function Pages({ ticketKey, version, shots }: { ticketKey: string; version?: string; shots: PageShot[] }) {
  const changed = shots.filter((s) => s.changed);
  if (!changed.length) return null;
  const src = (side: string, n: number) => `/api/tickets/${encodeURIComponent(ticketKey)}/pages/${side}/${n}?v=${encodeURIComponent(version ?? "")}`;
  const shot = (s: PageShot, side: "before" | "after", word: string) => (
    <figure>
      <figcaption className="muted">{word}</figcaption>
      {s[side] ? <a href={src(side, s.n)} target="_blank" rel="noreferrer"><img src={src(side, s.n)} loading="lazy" alt={`${s.path}, ${word.toLowerCase()}`} /></a> : <p className="muted">The page did not open.</p>}
    </figure>
  );
  return (
    <More label={`Pages that look different, ${changed.length}`} open>
      {changed.map((s) => <div key={s.n} className="shots"><h3>{s.path}</h3>{shot(s, "before", "On main")}{shot(s, "after", "With this change")}</div>)}
    </More>
  );
}

const Count = ({ added, removed }: { added: number; removed: number }) => (
  <span className="lines-n"><span className="pass">+{added}</span><span className="sr"> lines added,</span> <span className="fail">−{removed}</span><span className="sr"> lines removed</span></span>
);

const Unknown = ({ children }: { children: string }) => <span className="faint">{children[0].toUpperCase() + children.slice(1)}</span>;

type Row = { key: string; ok: boolean | null; word: string; what: string; why?: string };

/** What it was checked against. What failed is on show; what passed is one line until someone asks. */
function Results({ checked, loose }: { checked: Checked; loose: Finding[] }) {
  const v = checked.verify;
  const criteria: Row[] = (checked.spec?.criteria ?? []).map((c, i) => {
    const r = v?.criteria?.find((x) => x.index === i + 1);
    return { key: `c${i}`, ok: r?.status === "pass" ? true : r?.status === "fail" ? false : null, word: r?.status ?? "not checked", what: `Given ${c.given}, when ${c.when}, then ${c.then}.`, why: r?.evidence };
  });
  const word = (ok: boolean) => (ok ? "pass" : "fail");
  const checks: Row[] = v ? [
    ...(v.suites ?? []).map((s) => ({ key: s.name, ok: s.ok, word: word(s.ok), what: checkName(s.name) })),
    ...(v.perf ? [{ key: "perf", ok: v.perf.ok, word: word(v.perf.ok), what: "Speed against main" }] : []),
    ...(v.sealed ? [{ key: "sealed", ok: v.sealed.status === "ran" ? v.sealed.passed === v.sealed.total : null, word: v.sealed.status === "ran" ? `${v.sealed.passed} of ${v.sealed.total}` : "not run", what: "Hidden tests" }] : []),
    ...(v.extra_checks ?? []).map((c) => ({ key: `x-${c.name}`, ok: c.status === "pass" ? true : c.status === "fail" ? false : null, word: c.status, what: c.name[0].toUpperCase() + c.name.slice(1), why: c.line })),
  ] : [];
  const n = (rows: Row[], ok: boolean) => rows.filter((r) => r.ok === ok).length;
  const failing = [...criteria, ...checks].filter((r) => r.ok === false);
  const list = (rows: Row[]) => (
    <ul className="rows results">
      {rows.map((r) => <li key={r.key} className="rowline">{r.ok === null ? <Unknown>{r.word}</Unknown> : <Result ok={r.ok}>{r.word[0].toUpperCase() + r.word.slice(1)}</Result>}<span className="main"><span className="ink">{r.what}</span>{r.why && <span>{r.why}</span>}</span></li>)}
    </ul>
  );
  const parts = [
    criteria.length ? (v?.criteria?.length ? `${n(criteria, true)} of ${criteria.length} criteria pass` : `${criteria.length} criteria, not checked yet`) : "No spec on this ticket",
    ...(checks.length ? [`${n(checks, true)} of ${checks.length} checks pass`] : []),
  ];
  return (
    <section className="checked" aria-label="What it was checked against">
      {failing.length > 0 && list(failing)}
      {loose.map((x, i) => <Note key={i} x={x} />)}
      {!!v?.security?.unreviewed_chars && <p className="muted">The change is very long: security did not read its last {v.security.unreviewed_chars.toLocaleString()} characters.</p>}
      {criteria.length + checks.length > 0 ? <More label={parts.join(", ")}>{list([...criteria, ...checks])}</More> : <p className="muted">{parts[0]}.</p>}
    </section>
  );
}

/** "test:backend" and "e2e" as a person would say them. */
const checkName = (n: string) => n === "e2e" ? "Browser tests" : n.startsWith("test:") ? `Tests: ${n.slice(5)}` : n[0].toUpperCase() + n.slice(1);

type Finding = { severity: string; file: string; issue: string; fix: string };
const Note = ({ x }: { x: Finding }) => (
  <p className="finding"><b className={x.severity === "low" || x.severity === "medium" ? undefined : "fail"}>Security, {x.severity}:</b> {x.issue}{x.fix && <span className="muted"> Fix: {x.fix}</span>}</p>
);

function FileDiff({ f, findings }: { f: File; findings: Finding[] }) {
  const size = f.added + f.removed;
  const [open, setOpen] = useState(size <= OPEN_UP_TO && f.status !== "deleted");
  return (
    <details className="file" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <code>{f.old_path ? `${f.old_path} to ${f.path}` : f.path}</code>
        {WORD[f.status] && <span className="tag">{WORD[f.status]}</span>}
        {findings.length > 0 && <span className="tag">{findings.length === 1 ? "1 security note" : `${findings.length} security notes`}</span>}
        <Count added={f.added} removed={f.removed} />
      </summary>
      {open && (
        <>
          {findings.map((x, i) => <Note key={i} x={x} />)}
          {f.binary ? <p className="muted pad">A binary file: there is nothing to read here.</p> : (
            <div className="diff" tabIndex={0} role="region" aria-label={`Changes in ${f.path}`}>
              <table>
                <tbody>
                  {f.hunks.map((h, i) => [
                    <tr key={`h${i}`} className="hunk"><td colSpan={2} /><td>{h.heading || (i ? "…" : "")}</td></tr>,
                    ...h.lines.map((l, j) => (
                      <tr key={`${i}.${j}`} className={l[0] === "+" ? "add" : l[0] === "-" ? "del" : undefined}>
                        <td className="ln">{l[1]}</td><td className="ln">{l[2]}</td>
                        <td><span className="sign">{l[0]}</span>{l[3] || " "}</td>
                      </tr>
                    )),
                  ])}
                </tbody>
              </table>
            </div>
          )}
          {f.hidden_lines > 0 && <p className="muted pad">{f.hidden_lines.toLocaleString()} more lines are not shown here. The whole file is on the pull request.</p>}
        </>
      )}
    </details>
  );
}
