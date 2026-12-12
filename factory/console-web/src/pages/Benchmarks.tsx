import { useEffect, useRef, useState } from "react";
import { useLive } from "../api";

type Run = {
  run_id: string; suite: string; stage: string; scripted: boolean; winner: string; figure: string;
  summary: Record<string, { quality: number; cost_per_case_usd: number; cases: number }>;
};
type Data = { runs: Run[]; cases: { key: string; title: string; oracle: string[]; base: string }[] };

export function Benchmarks({ version }: { version?: string }) {
  const { data, error } = useLive<Data>("/api/benchmarks", version);
  const [sel, setSel] = useState<string | null>(null);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <div className="empty">Loading benchmarks…</div>;
  const latest = new Map<string, Run>();
  for (const r of data.runs) if (!latest.has(r.suite)) latest.set(r.suite, r);
  const ORDER = ["clarify", "spec", "plan", "implement", "review"];
  const suites = [...latest.values()].sort((a, b) => ORDER.indexOf(a.stage) - ORDER.indexOf(b.stage));
  const scripted = suites.some((r) => r.scripted);
  const run = suites.find((r) => r.run_id === sel) ?? suites.find((r) => r.stage === "implement") ?? suites[0];

  return (
    <>
      <section className="head">
        <div>
          <h1>Benchmarks</h1>
          <p>Past tickets replayed against variants of the factory, from the commit before each merge, graded by the tests people accepted.</p>
        </div>
      </section>
      {suites.length === 0 ? <div className="empty">No benchmark has run yet: <code>factory bench run implement-models</code>.</div> : (
        <div className="grid">
          <div className="card span-8">
            <div className="tabs" role="tablist">
              {suites.map((r) => <button key={r.run_id} role="tab" aria-selected={r === run} onClick={() => setSel(r.run_id)}>{r.stage}</button>)}
            </div>
            {run && <Figure html={run.figure} />}
          </div>
          <div className="card span-4">
            <h2>Winner per stage<small>best quality, then cheapest</small></h2>
            <ul className="feed wide">
              {suites.map((r) => (
                <li key={r.run_id}>
                  <span className="t">{r.stage}</span>
                  <span>{r.winner}</span>
                </li>
              ))}
            </ul>
            {scripted && <p className="faint" style={{ fontSize: 12.5, margin: "10px 0 0" }}>Scripted model: these runs measure cost only, so <code>factory bench promote</code> refuses them. Real model calls give real winners.</p>}
            <h2 style={{ marginTop: 22 }}>Cases</h2>
            <ul className="feed wide">
              {data.cases.map((c) => (
                <li key={c.key}><span className="t">{c.key}</span><span>{c.title}<span className="why">base {c.base} · oracle {c.oracle.join(", ")}</span></span></li>
              ))}
            </ul>
          </div>
        </div>
      )}
    </>
  );
}

/** The scatter is rendered by the server (swfactory.benchviz) from our own run data, so it matches the reports. */
function Figure({ html }: { html: string }) {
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
      off.push(() => { g.removeEventListener("mouseenter", show); g.removeEventListener("mouseleave", hide); });
    });
    return () => off.forEach((f) => f());
  }, [html]);
  return <div className="fig" ref={ref} dangerouslySetInnerHTML={{ __html: html }} />;
}
