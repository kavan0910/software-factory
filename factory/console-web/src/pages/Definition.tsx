import { useEffect, useState } from "react";
import { get, useLive } from "../api";

type Def = {
  files: string[];
  summary: Record<string, number>;
  agents: { role: string; title: string; model: string; stages: string[]; skills: string[]; tools: string[] }[];
};

export function Definition() {
  const { data, error } = useLive<Def>("/api/definition", "static");
  const [path, setPath] = useState("factory.yaml");
  const [text, setText] = useState<string | null>(null);
  useEffect(() => {
    setText(null);
    get<{ text: string }>(`/api/definition/file?path=${encodeURIComponent(path)}`).then((r) => setText(r.text), (e) => setText(String(e)));
  }, [path]);
  if (error) return <p className="error">{error}</p>;
  if (!data) return <div className="empty">Loading the definition…</div>;
  const groups = new Map<string, string[]>();
  for (const f of data.files) {
    const g = f.includes("/") ? f.split("/").slice(0, f.startsWith("benchmarks") ? 2 : 1).join("/") : "factory";
    groups.set(g, [...(groups.get(g) ?? []), f]);
  }
  const s = data.summary;
  return (
    <>
      <section className="head">
        <div>
          <h1>Definition</h1>
          <p>The factory as code, read-only. Change it through a pull request; the improver does the same.</p>
        </div>
        <div className="right"><span className="chip quiet">{s.states} states · {s.transitions} transitions · {s.agents} agents · {s.scorers} scorers · {s.skills} skills</span></div>
      </section>
      <div className="grid">
        <div className="card span-4" style={{ maxHeight: 720, overflow: "auto" }}>
          {[...groups.entries()].map(([g, files]) => (
            <div key={g} style={{ marginBottom: 14 }}>
              <div className="faint" style={{ fontSize: 12.5, marginBottom: 4 }}>{g}</div>
              {files.map((f) => (
                <button key={f} className="btn small" style={{ display: "flex", width: "100%", justifyContent: "flex-start", marginBottom: 2, border: 0, background: f === path ? "var(--surface-3)" : "transparent" }}
                  aria-current={f === path ? "true" : undefined} onClick={() => setPath(f)}>
                  <span className="mono" style={{ overflow: "hidden", textOverflow: "ellipsis" }}>{f.endsWith("SKILL.md") ? f.split("/").slice(-2).join("/") : f.split("/").slice(-1)[0]}</span>
                </button>
              ))}
            </div>
          ))}
        </div>
        <div className="card span-8">
          <h2 className="mono" style={{ fontWeight: 500 }}>{path}</h2>
          {text === null ? <p className="muted">Loading…</p> : <pre className="block code" tabIndex={0} aria-label={`${path}, read-only`} style={{ maxHeight: 640 }}>{text}</pre>}
        </div>
        <div className="card span-12">
          <h2>The team</h2>
          <div className="table-wrap"><table>
            <thead><tr><th>Agent</th><th>Model</th><th>Stages</th><th>Skills</th><th>Tools</th></tr></thead>
            <tbody>{data.agents.map((a) => (
              <tr key={a.role}><td>{a.title}</td><td className="mono">{a.model}</td><td>{a.stages.join(", ")}</td><td className="faint">{a.skills.join(", ") || "–"}</td><td className="faint">{a.tools.join(", ") || "–"}</td></tr>
            ))}</tbody>
          </table></div>
        </div>
      </div>
    </>
  );
}
