import { useEffect, useRef, useState } from "react";
import { useLive, usd } from "../api";
import { Icon, Plate, Skeleton } from "../ui";

type Run = {
  run_id: string; suite: string; stage: string; scripted: boolean; winner: string; figure: string;
  summary: Record<string, { quality: number; cost_per_case_usd: number; cases: number }>;
};
type Data = { runs: Run[]; cases: { key: string; title: string; oracle: string[]; base: string }[] };

export function Benchmarks({ version }: { version?: string }) {
  const { data, error } = useLive<Data>("/api/benchmarks", version);
  const [sel, setSel] = useState<string | null>(null);
  if (error) return <div className="empty" role="alert"><h2>The console can't read the benchmarks</h2><p>{error}</p></div>;
  if (!data) return <div className="card"><Skeleton lines={6} /></div>;
  const latest = new Map<string, Run>();
  for (const r of data.runs) if (!latest.has(r.suite)) latest.set(r.suite, r);
  const ORDER = ["clarify", "spec", "plan", "implement", "review"];
  const suites = [...latest.values()].sort((a, b) => ORDER.indexOf(a.stage) - ORDER.indexOf(b.stage));
  const scripted = suites.some((r) => r.scripted);
  const run = suites.find((r) => r.run_id === sel) ?? suites.find((r) => r.stage === "implement") ?? suites[0];
  const variants = run ? Object.entries(run.summary).sort((a, b) => b[1].quality - a[1].quality || a[1].cost_per_case_usd - b[1].cost_per_case_usd) : [];

  return (
    <>
      <section className="head">
        <div>
          <p className="page">Benchmarks</p>
          <h1>{suites.length === 0 ? "No benchmark has run yet" : `${suites.length} ${suites.length === 1 ? "stage" : "stages"} benchmarked against ${data.cases.length} past ${data.cases.length === 1 ? "ticket" : "tickets"}`}</h1>
          <p className="lede">Past tickets replayed against variants of the factory, from the commit before each merge, graded by the tests people accepted.</p>
        </div>
      </section>
      {suites.length === 0 ? (
        <div className="grid">
          <div className="empty span-8">
            <h2>Run the first suite</h2>
            <p>A suite replays the cases on the right against each variant (a model, a skill switched off) and plots quality against cost per case.</p>
            <pre className="block code" style={{ width: "100%" }}>factory bench run implement-models</pre>
          </div>
          <Cases data={data} />
        </div>
      ) : (
        <div className="grid">
          <section className="card span-8">
            <div className="tabs" role="tablist" aria-label="Stage">
              {suites.map((r) => <button key={r.run_id} role="tab" aria-selected={r === run} onClick={() => setSel(r.run_id)}>{r.stage}</button>)}
            </div>
            {run && (
              <>
                <h2>{run.suite}<small>best quality first, then cheapest</small></h2>
                <div className="table-wrap" style={{ marginBottom: 16 }}>
                  <table>
                    <thead><tr><th>Variant</th><th className="num">Quality</th><th className="num">Cost per case</th><th className="num">Cases</th></tr></thead>
                    <tbody>{variants.map(([v, s]) => (
                      <tr key={v}>
                        <td>{v}{v === run.winner && <span className="chip pass" style={{ marginLeft: 8 }}><Icon name="check" size={13} />winner</span>}</td>
                        <td className="num">{s.quality.toFixed(2)}</td><td className="num">{usd(s.cost_per_case_usd, 3)}</td><td className="num">{s.cases}</td>
                      </tr>
                    ))}</tbody>
                  </table>
                </div>
                {run.scripted ? (
                  <details className="more">
                    <summary>Show the quality and cost plot</summary>
                    <Figure html={run.figure} />
                  </details>
                ) : <Figure html={run.figure} />}
              </>
            )}
          </section>
          <div className="span-4 stack" style={{ alignContent: "start" }}>
            <section className="card">
              <h2>Winner per stage</h2>
              <ul className="feed wide">
                {suites.map((r) => <li key={r.run_id}><span className="t">{r.stage}</span><span>{r.winner}</span></li>)}
              </ul>
              {scripted && <p className="note">Scripted model: these runs measure cost only, so <code>factory bench promote</code> refuses them. Real model calls give real winners.</p>}
            </section>
            <Cases data={data} card />
          </div>
        </div>
      )}
    </>
  );
}

function Cases({ data, card }: { data: Data; card?: boolean }) {
  return (
    <section className={`card ${card ? "" : "span-4"}`}>
      <h2>Cases<small>past tickets with accepted tests</small></h2>
      {data.cases.length === 0 ? <p className="muted" style={{ margin: 0 }}>None yet. A merged ticket becomes a case with <code>factory bench case KEY</code>.</p> : (
        <ul className="feed wide">
          {data.cases.map((c) => (
            <li key={c.key}><span><Plate k={c.key} tone="done" /></span><span>{c.title}<span className="why">from commit <span className="mono">{c.base}</span>; graded by {c.oracle.join(", ")}</span></span></li>
          ))}
        </ul>
      )}
    </section>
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
