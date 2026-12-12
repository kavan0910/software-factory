import { ago, tidy, useLive } from "../api";
import type { Go } from "../App";

type Data = {
  scorers: { name: string; title: string; kind: string; threshold: number; owner: string; desc: string; improves: string }[];
  scores: { ticket: string; scorer: string; score: number; threshold: number; passed: number; reason: string; at: number }[];
  improvements: { id: number; scorer: string; tickets_json: string; title: string; pr_url: string | null; status: string; at: number }[];
  lessons: { id: number; text: string; kind: string; creator: string | null; repo: string | null; status: string; helped: number; used: number; source_ticket: string | null }[];
};

export function Scorers({ version, go }: { version?: string; go: Go }) {
  const { data, error } = useLive<Data>("/api/scorers", version);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <div className="empty">Loading scorers…</div>;
  const tickets = [...new Set(data.scores.map((s) => s.ticket))].sort();
  const cell = (t: string, s: string) => data.scores.find((x) => x.ticket === t && x.scorer === s);

  return (
    <>
      <section className="head">
        <div>
          <h1>Scorers</h1>
          <p>Eight online evals grade every run: code checks first, then a Haiku judge for what code can't see. When the two disagree, the lower score counts.</p>
        </div>
      </section>
      <div className="grid">
        <div className="card span-12">
          <h2>Latest score per run<small>{tickets.length} runs scored</small></h2>
          {tickets.length === 0 ? <p className="muted">No run is scored yet: scoring starts when a PR opens.</p> : (
            <div className="table-wrap">
              <table>
                <thead><tr><th>Run</th>{data.scorers.map((s) => <th key={s.name} className="num" title={s.desc}>{s.title}</th>)}</tr></thead>
                <tbody>
                  {tickets.map((t) => (
                    <tr key={t} className="click" tabIndex={0} onClick={() => go("runs", t)} onKeyDown={(e) => e.key === "Enter" && go("runs", t)}>
                      <td className="mono">{t}</td>
                      {data.scorers.map((s) => {
                        const c = cell(t, s.name);
                        return (
                          <td key={s.name} className="num" title={c?.reason}>
                            {!c ? <span className="faint">n/a</span> : (
                              <span style={{ color: c.passed ? "var(--text)" : "var(--fail)" }}>
                                {c.passed ? "" : "✕ "}{c.score.toFixed(2)}
                              </span>
                            )}
                          </td>
                        );
                      })}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
        <div className="card span-6">
          <h2>The scorers<small>scorers/*.yaml</small></h2>
          <div className="table-wrap"><table>
            <thead><tr><th>Scorer</th><th>Kind</th><th className="num">Pass at</th><th>Owner</th></tr></thead>
            <tbody>{data.scorers.map((s) => (
              <tr key={s.name}><td><div>{s.title}</div><div className="faint" style={{ fontSize: 12.5 }}>{s.desc}</div></td><td>{s.kind}</td><td className="num">{s.threshold.toFixed(2)}</td><td>{s.owner}</td></tr>
            ))}</tbody>
          </table></div>
        </div>
        <div className="card span-6">
          <h2>Improver pull requests<small>learning loop 3</small></h2>
          {data.improvements.length === 0 ? <p className="muted">None yet: a failing score becomes one with `factory improve`.</p> : (
            <ul className="feed">
              {data.improvements.map((i) => (
                <li key={i.id}>
                  <span className="t">{i.scorer.replace(/_/g, " ")}</span>
                  <span>
                    {i.pr_url ? <a href={i.pr_url} target="_blank" rel="noreferrer">{i.title}</a> : i.title}{" "}
                    <span className={`chip ${i.status === "merged" ? "pass" : i.status === "open" ? "line" : "quiet"}`}>{i.status}</span>
                    <span className="why">from {JSON.parse(i.tickets_json).join(", ")} · {ago(i.at)}</span>
                  </span>
                </li>
              ))}
            </ul>
          )}
          <h2 style={{ marginTop: 22 }}>Lessons<small>learning loop 2</small></h2>
          {data.lessons.length === 0 ? <p className="muted">None yet: the Lead's retro writes them after a merge.</p> : (
            <ul className="feed">
              {data.lessons.slice(0, 8).map((l) => (
                <li key={l.id}>
                  <span className="t">L{l.id}</span>
                  <span>{tidy(l.text)} <span className={`chip ${l.status === "live" ? "pass" : l.status === "retired" ? "quiet" : "person"}`}>{l.status}</span>
                    <span className="why">{l.kind} · {l.creator ?? l.repo ?? "global"} · helped {l.helped}, served {l.used}</span></span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </>
  );
}
