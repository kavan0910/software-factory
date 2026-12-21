import { useState } from "react";
import "../changes.css";
import { useLive } from "../api";
import { Icon, Skeleton } from "../ui";

type Line = [sign: "+" | "-" | " ", old: number | null, now: number | null, text: string];
type File = {
  path: string; old_path: string | null; status: "added" | "deleted" | "renamed" | "changed"; binary: boolean;
  added: number; removed: number; hidden_lines: number; hunks: { heading: string; lines: Line[] }[];
};
type Data = { files: File[]; added: number; removed: number };
export type Checked = {
  spec: { criteria: { given: string; when: string; then: string }[] } | null;
  verify?: {
    criteria?: { index: number; status: string; evidence: string }[];
    suites?: { name: string; ok: boolean }[];
    perf?: { ok: boolean } | null;
    sealed?: { status: string; passed?: number; total?: number };
    security?: { findings: { severity: string; file: string; issue: string; fix: string }[]; unreviewed_chars?: number };
  };
};

const WORD = { added: "new", deleted: "deleted", renamed: "renamed", changed: "" };
const OPEN_UP_TO = 400; // lines: longer files start closed, so the page opens on something readable

/** The code change beside what it was checked against: a reviewer reads the spec, the results and the diff in one place. */
export function Changes({ ticketKey, version, checked, prUrl }: { ticketKey: string; version?: string; checked: Checked; prUrl?: string }) {
  const { data, error } = useLive<Data>(`/api/tickets/${encodeURIComponent(ticketKey)}/changes`, version);
  if (error) return <p className="muted" role="alert">The change could not be read: {error}</p>;
  if (!data) return <Skeleton lines={8} />;
  if (!data.files.length) return <p className="muted">No code yet: the change shows here once the Dev has written it and the checks have started.</p>;
  const findings = checked.verify?.security?.findings ?? [];
  const placed = new Set(data.files.map((f) => f.path));
  return (
    <div className="changes">
      <aside aria-label="What it was checked against"><Results checked={checked} loose={findings.filter((x) => !placed.has(x.file))} /></aside>
      <div className="diffs">
        <p className="total">
          {data.files.length} {data.files.length === 1 ? "file" : "files"} <Count added={data.added} removed={data.removed} />
          {prUrl && <a href={prUrl} target="_blank" rel="noreferrer">Review it on the pull request</a>}
        </p>
        {data.files.map((f) => <FileDiff key={f.path} f={f} findings={findings.filter((x) => x.file === f.path)} />)}
      </div>
    </div>
  );
}

const Count = ({ added, removed }: { added: number; removed: number }) => (
  <span className="count"><span className="add" aria-label={`${added} lines added`}>+{added}</span> <span className="del" aria-label={`${removed} lines removed`}>−{removed}</span></span>
);

function Mark({ ok, word }: { ok: boolean | null; word: string }) {
  return <span className={`chip ${ok === null ? "quiet" : ok ? "pass" : "fail"}`}>{ok !== null && <Icon name={ok ? "check" : "x"} size={13} />}{word}</span>;
}

function Results({ checked, loose }: { checked: Checked; loose: Finding[] }) {
  const v = checked.verify;
  const criteria = checked.spec?.criteria ?? [];
  const sealed = v?.sealed;
  return (
    <>
      <h3>Acceptance criteria</h3>
      <ol className="crit">
        {criteria.map((c, i) => {
          const r = v?.criteria?.find((x) => x.index === i + 1);
          return (
            <li key={i}>
              <Mark ok={r?.status === "pass" ? true : r?.status === "fail" ? false : null} word={r?.status ?? "not checked"} />
              <span>Given {c.given}, when {c.when}, then {c.then}.</span>
            </li>
          );
        })}
        {!criteria.length && <li className="muted">No spec on this ticket.</li>}
      </ol>
      {v && (
        <>
          <h3>Checks</h3>
          <ul className="suites">
            {(v.suites ?? []).map((s) => <li key={s.name}>{checkName(s.name)}<Mark ok={s.ok} word={s.ok ? "pass" : "fail"} /></li>)}
            {v.perf && <li>Speed against main<Mark ok={v.perf.ok} word={v.perf.ok ? "pass" : "fail"} /></li>}
            {sealed && <li>Hidden tests{sealed.status === "ran" ? <Mark ok={sealed.passed === sealed.total} word={`${sealed.passed} of ${sealed.total}`} /> : <Mark ok={null} word="not run" />}</li>}
          </ul>
          {!!v.security?.unreviewed_chars && <p className="muted">The change is very long: security did not read its last {v.security.unreviewed_chars.toLocaleString()} characters.</p>}
        </>
      )}
      {loose.length > 0 && <><h3>Security notes</h3>{loose.map((x, i) => <Note key={i} x={x} />)}</>}
    </>
  );
}

/** "test:backend" and "e2e" as a person would say them. */
const checkName = (n: string) => n === "e2e" ? "Browser tests" : n.startsWith("test:") ? `Tests: ${n.slice(5)}` : n[0].toUpperCase() + n.slice(1);

type Finding = { severity: string; file: string; issue: string; fix: string };
const Note = ({ x }: { x: Finding }) => (
  <p className="finding"><span className={`chip ${x.severity === "low" || x.severity === "medium" ? "quiet" : "fail"}`}>{x.severity}</span> {x.issue}{x.fix && <span className="muted"> Fix: {x.fix}</span>}</p>
);

function FileDiff({ f, findings }: { f: File; findings: Finding[] }) {
  const size = f.added + f.removed;
  const [open, setOpen] = useState(size <= OPEN_UP_TO && f.status !== "deleted");
  return (
    <details className="file" open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
      <summary>
        <code>{f.old_path ? `${f.old_path} → ${f.path}` : f.path}</code>
        {WORD[f.status] && <span className="chip quiet">{WORD[f.status]}</span>}
        {findings.length > 0 && <span className="chip quiet">{findings.length === 1 ? "1 security note" : `${findings.length} security notes`}</span>}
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
