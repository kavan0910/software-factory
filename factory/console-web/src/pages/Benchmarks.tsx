import { useEffect, useRef, useState } from "react";
import { useLive, usd } from "../api";
import { Failed, More, PageHead, Plate, Result, Seg, Skeleton } from "../ui";

type Run = {
  run_id: string; suite: string; stage: string; scripted: boolean; winner: string; figure: string;
  summary: Record<string, { quality: number; cost_per_case_usd: number; cases: number }>;
};
type Data = { runs: Run[]; cases: { key: string; title: string; oracle: string[]; base: string }[] };

export function Benchmarks({ version }: { version?: string }) {
  const { data, error, reload } = useLive<Data>("/api/benchmarks", version);
  const [sel, setSel] = useState<string | null>(null);
  if (error && !data) return <><PageHead title="Benchmarks" /><Failed what="the benchmarks" error={error} retry={reload} /></>;
  if (!data) return <><PageHead title="Benchmarks" /><div className="card" aria-busy="true"><Skeleton lines={6} /></div></>;
  const latest = new Map<string, Run>();
  for (const r of data.runs) if (!latest.has(r.suite)) latest.set(r.suite, r);
  const ORDER = ["clarify", "spec", "plan", "implement", "review"];
  const suites = [...latest.values()].sort((a, b) => ORDER.indexOf(a.stage) - ORDER.indexOf(b.stage));
  const run = suites.find((r) => r.run_id === sel) ?? suites.find((r) => r.stage === "implement") ?? suites[0];
  const variants = run ? Object.entries(run.summary).sort((a, b) => b[1].quality - a[1].quality || a[1].cost_per_case_usd - b[1].cost_per_case_usd) : [];
  return (
    <>
      <PageHead title="Benchmarks" sub="Past tickets, replayed against variants of the factory" />
      <div className="stack">
        {!run ? (
          <section className="empty">
            <h2>Run the first suite</h2>
            <p>It replays {data.cases.length || "your"} past {data.cases.length === 1 ? "ticket" : "tickets"} against each variant (another model, a skill switched off) and compares quality with cost per case.</p>
            <pre className="block" tabIndex={0} aria-label="Command">factory bench run implement-models</pre>
          </section>
        ) : (
          <section className="card">
            {suites.length > 1 && <Seg label="Stage" value={run.run_id} onChange={setSel} options={suites.map((r) => ({ id: r.run_id, label: r.stage[0].toUpperCase() + r.stage.slice(1), name: `${r.stage}: ${r.winner} wins` }))} />}
            <h2 className="bench-h">{run.winner} wins</h2>
            <p className="faint">{run.suite}</p>
            <div className="table-wrap">
              <table>
                <thead><tr><th>Variant</th><th className="num">Quality</th><th className="num">Cost per case</th><th className="num">Cases</th></tr></thead>
                <tbody>{variants.map(([v, s]) => (
                  <tr key={v}>
                    <td><span className="row">{v}{v === run.winner && <Result ok>Winner</Result>}</span></td>
                    <td className="num">{s.quality.toFixed(2)}</td><td className="num">{usd(s.cost_per_case_usd, 3)}</td><td className="num">{s.cases}</td>
                  </tr>
                ))}</tbody>
              </table>
            </div>
            {run.scripted && <p className="muted">These runs used the scripted model, so they compare cost only and <code>factory bench promote</code> refuses them.</p>}
            <More label="Quality against cost, plotted" open={!run.scripted}><Figure html={run.figure} /></More>
          </section>
        )}
        <section className="card">
          <More label={`Cases, ${data.cases.length}`} open={!run}>
            {data.cases.length === 0 ? <p className="muted">None yet. A merged ticket becomes a case with <code>factory bench case KEY</code>.</p> : (
              <ul className="rows">
                {data.cases.map((c) => (
                  <li key={c.key} className="rowline" title={`Replayed from commit ${c.base}, graded by ${c.oracle.join(", ")}`}><Plate k={c.key} /><span className="main"><b>{c.title}</b><span>Graded by <code>{c.oracle.join(", ")}</code>, from <code>{c.base}</code></span></span></li>
                ))}
              </ul>
            )}
          </More>
        </section>
      </div>
    </>
  );
}

/** The scatter is rendered by the server (swfactory.benchviz) from our own run data, so it matches the reports.
 *  It draws at its own 640px width so its 12px labels stay 12px; while the model is scripted it stays short. */
function Figure({ html, short }: { html: string; short?: boolean }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const root = ref.current;
    if (!root) return;
    const tip = root.querySelector<HTMLElement>(".tip");
    const box = root.querySelector<HTMLElement>(".viz-root");
    const off: (() => void)[] = [];
    root.querySelectorAll<SVGGElement>(".pt").forEach((g) => {
      const show = () => {
        if (!tip || !box) return;
        const r = box.getBoundingClientRect();
        const b = g.getBoundingClientRect();
        tip.textContent = g.dataset.tip ?? "";
        tip.style.display = "block";
        tip.style.left = `${b.left - r.left + b.width / 2 + 12}px`;
        tip.style.top = `${b.top - r.top - 8}px`;
      };
      const hide = () => tip && (tip.style.display = "none");
      g.addEventListener("mouseenter", show); g.addEventListener("focus", show);
      g.addEventListener("mouseleave", hide); g.addEventListener("blur", hide);
      off.push(() => { g.removeEventListener("mouseenter", show); g.removeEventListener("focus", show); g.removeEventListener("mouseleave", hide); g.removeEventListener("blur", hide); });
    });
    return () => off.forEach((f) => f());
  }, [html]);
  return <div className={`fig${short ? " short" : ""}`} ref={ref} dangerouslySetInnerHTML={{ __html: html }} />;
}
