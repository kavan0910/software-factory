import { ago, label, tidy, useLive } from "../api";
import type { Go } from "../App";
import { Icon, Plate, Skeleton } from "../ui";

type Data = {
  scorers: { name: string; title: string; kind: string; threshold: number; owner: string; desc: string; improves: string }[];
  scores: { ticket: string; scorer: string; score: number; threshold: number; passed: number; reason: string; at: number }[];
  improvements: { id: number; scorer: string; tickets_json: string; title: string; pr_url: string | null; status: string; at: number }[];
  lessons: { id: number; text: string; kind: string; creator: string | null; repo: string | null; status: string; helped: number; used: number; source_ticket: string | null }[];
};

const nameOf = (key: string) => { const t = label(key.replace(/_/g, "-")); return t[0].toUpperCase() + t.slice(1); };

export function Scorers({ version, go }: { version?: string; go: Go }) {
  const { data, error } = useLive<Data>("/api/scorers", version);
  if (error) return <div className="empty" role="alert"><h2>The console can't read the scorers</h2><p>{error}</p></div>;
  if (!data) return <div className="stack"><div className="head"><div><p className="page">Scorers</p><h1 className="faint">Reading the scores…</h1></div></div><div className="card"><Skeleton lines={6} /></div></div>;
  const tickets = [...new Set(data.scores.map((s) => s.ticket))].sort();
  // The scorer that fails most leads the matrix, so the headline's claim is the first thing in view.
  const failsOf = (name: string) => data.scores.filter((x) => x.scorer === name && !x.passed).length;
  const ordered = [...data.scorers].sort((a, b) => failsOf(b.name) - failsOf(a.name));
  const cell = (t: string, s: string) => data.scores.find((x) => x.ticket === t && x.scorer === s);
  const fails = data.scores.filter((s) => !s.passed);
  const worst = data.scorers
    .map((s) => ({ s, n: fails.filter((f) => f.scorer === s.name).length }))
    .filter((x) => x.n)
    .sort((a, b) => b.n - a.n)[0];

  return (
    <>
      <section className="head">
        <div>
          <p className="page">Scorers</p>
          <h1>{tickets.length === 0 ? "No run is scored yet" : fails.length === 0 ? `Every score passes across ${tickets.length} runs` : `${fails.length} ${fails.length === 1 ? "score fails" : "scores fail"} across ${tickets.length} runs`}</h1>
          <p className="lede">
            {data.scorers.length} online evals grade every run: code checks first, then a Haiku judge for what code can't see. When the two disagree, the lower score counts.
            {worst ? ` ${nameOf(worst.s.name)} fails most often.` : ""}
          </p>
        </div>
      </section>
      <div className="grid">
        {tickets.length > 0 && <section className="card span-12">
          <h2>Latest score per run</h2>
          {(
            <div className="table-wrap matrix-wrap">
              <table className="matrix">
                <thead><tr><th>Run</th>{ordered.map((s) => <th key={s.name} className="num" title={s.desc}>{nameOf(s.name)}</th>)}</tr></thead>
                <tbody>
                  {tickets.map((t) => (
                    <tr key={t} className="click" tabIndex={0} aria-label={`Open ${t}`}
                      onClick={() => go("runs", t)} onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); go("runs", t); } }}>
                      <td><Plate k={t} tone="done" /></td>
                      {ordered.map((s) => {
                        const c = cell(t, s.name);
                        return (
                          <td key={s.name} className={`num${c && !c.passed ? " cell-fail" : ""}`} title={c ? `${nameOf(s.name)}: ${c.reason}` : `${nameOf(s.name)} did not run`}>
                            {!c ? <span className="faint">n/a</span> : <>{!c.passed && <Icon name="x" size={13} label="fails" />}{c.score.toFixed(2)}</>}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className="note">n/a means the scorer had nothing to judge on that run, such as Assumption accuracy when the spec made no assumptions.</p>
        </section>}
        {(data.improvements.length > 0 || data.lessons.length > 0) && <div className="span-12 grid" style={{ gap: "var(--gap)", alignItems: "start" }}>
          {data.improvements.length > 0 && <section className="card span-6">
            <h2>Improver pull requests</h2>
            {(
              <ul className="feed wide">
                {data.improvements.map((i) => (
                  <li key={i.id}>
                    <span className="t">{nameOf(i.scorer)}</span>
                    <span>
                      {i.pr_url ? <a href={i.pr_url} target="_blank" rel="noreferrer">{i.title}</a> : i.title}{" "}
                      <span className={`chip ${i.status === "merged" ? "pass" : i.status === "open" ? "line" : "quiet"}`}>{i.status === "merged" && <Icon name="check" size={13} />}{i.status}</span>
                      <span className="why">from {JSON.parse(i.tickets_json).join(", ")}, {ago(i.at)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </section>}
          {data.lessons.length > 0 && <section className="card span-6">
            <h2>Lessons</h2>
            {(
              <ul className="feed">
                {data.lessons.slice(0, 8).map((l) => (
                  <li key={l.id} style={{ gridTemplateColumns: "48px minmax(0, 1fr)" }}>
                    <span className="t">L{l.id}</span>
                    <span>{tidy(l.text)}{" "}
                      <span className={`chip ${l.status === "live" ? "pass" : l.status === "retired" ? "quiet" : "person"}`}>{l.status === "pending" && <Icon name="person" size={13} />}{l.status === "pending" ? "needs approval" : l.status}</span>
                      <span className="why">{l.kind} lesson for {l.creator ?? l.repo ?? "everyone"}; helped {l.helped} of {l.used} times served</span></span>
                  </li>
                ))}
              </ul>
            )}
          </section>}
        </div>}
        <section className="card span-12">
          <h2>The scorers</h2>
          <div className="table-wrap"><table className="stacked">
            <thead><tr><th>Scorer</th><th style={{ width: 96 }}>Kind</th><th className="num" style={{ width: 88 }}>Pass at</th><th style={{ width: 88 }}>Owner</th></tr></thead>
            <tbody>{data.scorers.map((s) => (
              <tr key={s.name}><td data-label="Scorer"><div><div style={{ fontWeight: 500 }}>{nameOf(s.name)}</div><div className="faint clamp1" style={{ fontSize: 12.5, marginTop: 2 }} title={s.desc}>{s.desc}</div></div></td><td data-label="Kind">{s.kind}</td><td className="num" data-label="Pass at">{s.threshold.toFixed(2)}</td><td data-label="Owner">{s.owner}</td></tr>
            ))}</tbody>
          </table></div>
        </section>
      </div>
    </>
  );
}
