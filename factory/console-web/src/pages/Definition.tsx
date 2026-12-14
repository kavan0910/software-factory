import { useEffect, useState } from "react";
import { get, useLive } from "../api";
import { Icon, Skeleton } from "../ui";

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
  if (error) return <div className="empty" role="alert"><h2>The console can't read the definition</h2><p>{error}</p></div>;
  if (!data) return <div className="card"><Skeleton lines={8} /></div>;
  const groups = new Map<string, string[]>();
  for (const f of data.files) {
    const g = f.includes("/") ? f.split("/").slice(0, f.startsWith("benchmarks") ? 2 : 1).join("/") : "factory";
    groups.set(g, [...(groups.get(g) ?? []), f]);
  }
  const s = data.summary;
  const lines = text?.split("\n").length ?? 0;
  return (
    <>
      <section className="head">
        <div>
          <p className="page">Definition</p>
          <h1>The factory, as code</h1>
          <p className="lede">Read-only here. Change it through a pull request; the improver does the same.</p>
        </div>
        <div className="right counts" aria-label="What the definition declares">
          {(["states", "transitions", "agents", "scorers", "skills"] as const).map((k) => (
            <div key={k}><b>{s[k] ?? 0}</b><span>{k}</span></div>
          ))}
        </div>
      </section>
      <div className="grid">
        <nav className="card span-4" aria-label="Definition files">
          <div className="files">
            {[...groups.entries()].map(([g, files]) => (
              <div key={g}>
                <h2>{g}</h2>
                {files.map((f) => (
                  <button key={f} type="button" aria-current={f === path ? "true" : undefined} onClick={() => setPath(f)} title={f}>
                    <Icon name="doc" size={14} />
                    <span>{f.endsWith("SKILL.md") ? f.split("/").slice(-2).join("/") : f.split("/").slice(-1)[0]}</span>
                  </button>
                ))}
              </div>
            ))}
          </div>
        </nav>
        <section className="card span-8" aria-label={path} style={{ alignSelf: "start" }}>
          <h2><span className="mono" style={{ fontWeight: 500 }}>{path}</span>{text !== null && <small>{lines} lines, read-only</small>}</h2>
          {text === null ? <Skeleton lines={10} /> : <pre className="block code" tabIndex={0} aria-label={`${path}, read-only`} style={{ maxHeight: 680 }}>{text}</pre>}
        </section>
        <section className="card span-12">
          <h2>The team<small>{data.agents.length} agents, each with its model, stages, skills and tools</small></h2>
          <div className="table-wrap"><table className="stacked">
            <thead><tr><th>Agent</th><th>Model</th><th>Stages</th><th>Skills</th><th>Tools</th></tr></thead>
            <tbody>{data.agents.map((a) => (
              <tr key={a.role}><td style={{ fontWeight: 500 }} data-label="Agent">{a.title}</td><td className="mono faint" data-label="Model">{a.model.replace("claude-", "")}</td><td data-label="Stages">{a.stages.join(", ")}</td><td className="faint" data-label="Skills">{a.skills.join(", ") || "–"}</td><td className="faint" data-label="Tools">{a.tools.join(", ") || "–"}</td></tr>
            ))}</tbody>
          </table></div>
        </section>
      </div>
    </>
  );
}
