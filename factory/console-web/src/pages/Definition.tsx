import { useEffect, useState } from "react";
import { get, useLive } from "../api";
import { Failed, More, PageHead, Skeleton, TabPanel, Tabs } from "../ui";

type Def = {
  files: string[];
  summary: Record<string, number>;
  agents: { role: string; title: string; model: string; stages: string[]; skills: string[]; tools: string[] }[];
};

/** The factory's own files, to read. Changing them is a pull request's job. */
export function Definition() {
  const { data, error, reload } = useLive<Def>("/api/definition", "static");
  const [path, setPath] = useState("factory.yaml");
  const [tab, setTab] = useState<"files" | "team">("files");
  const [text, setText] = useState<string | null>(null);
  useEffect(() => {
    setText(null);
    get<{ text: string }>(`/api/definition/file?path=${encodeURIComponent(path)}`).then((r) => setText(r.text), (e) => setText(String(e)));
  }, [path]);
  if (error && !data) return <><PageHead title="Definition" /><Failed what="the definition" error={error} retry={reload} /></>;
  if (!data) return <><PageHead title="Definition" /><div className="card" aria-busy="true"><Skeleton lines={8} /></div></>;
  const groups = new Map<string, string[]>();
  for (const f of data.files) {
    const g = f.includes("/") ? f.split("/").slice(0, f.startsWith("benchmarks") ? 2 : 1).join("/") : "factory";
    groups.set(g, [...(groups.get(g) ?? []), f]);
  }
  const group = [...groups.entries()].find(([, fs]) => fs.includes(path))?.[0];
  const short = (f: string) => (f.endsWith("SKILL.md") ? f.split("/").slice(-2)[0] : f.split("/").slice(-1)[0].replace(/\.yaml$/, ""));
  const s = data.summary;
  const picker = [...groups.entries()].map(([g, files]) => files.length === 1 ? (
    <button key={g} type="button" className="fileb top" aria-current={files[0] === path ? "true" : undefined} onClick={() => setPath(files[0])} title={files[0]}>{g[0].toUpperCase() + g.slice(1)}</button>
  ) : (
    <More key={g} open={g === group} label={<>{g[0].toUpperCase() + g.slice(1)}<small className="faint">{files.length}</small></>}>
      {files.map((f) => <button key={f} type="button" className="fileb" aria-current={f === path ? "true" : undefined} onClick={() => setPath(f)} title={f}>{short(f)}</button>)}
    </More>
  ));
  return (
    <>
      <PageHead title="Definition" sub="The factory as code. Change it with a pull request." />
      <Tabs id="def" label="Definition sections" value={tab} onChange={setTab} options={[{ id: "files", label: "Files", count: data.files.length }, { id: "team", label: "Team", count: data.agents.length }]} />
      <TabPanel id="def" tab={tab}>
        {tab === "files" ? (
          <div className="defs">
            <nav aria-label="Definition files">{picker}</nav>
            <select aria-label="File" value={path} onChange={(e) => setPath(e.target.value)}>
              {[...groups.entries()].map(([g, files]) => <optgroup key={g} label={g}>{files.map((f) => <option key={f} value={f}>{f}</option>)}</optgroup>)}
            </select>
            <section className="card" aria-label={path}>
              <h2><code>{path}</code>{text !== null && <small>{text.split("\n").length} lines</small>}</h2>
              {text === null ? <Skeleton lines={10} /> : <pre className="block" tabIndex={0} aria-label={`${path}, read-only`}>{text}</pre>}
            </section>
          </div>
        ) : (
          <section className="card">
            <p className="faint intro">{(["states", "transitions", "agents", "scorers", "skills"] as const).map((k) => `${s[k] ?? 0} ${k}`).join(", ")} declared.</p>
            <ul className="rows">
              {data.agents.map((a) => (
                <li key={a.role}><More label={<><b>{a.title}</b><span className="faint">{a.model.replace("claude-", "")}</span></>}>
                  <dl className="kv"><dt>Stages</dt><dd>{a.stages.join(", ") || "None"}</dd><dt>Skills</dt><dd>{a.skills.join(", ") || "None"}</dd><dt>Tools</dt><dd>{a.tools.join(", ") || "None"}</dd></dl>
                </More></li>
              ))}
            </ul>
          </section>
        )}
      </TabPanel>
    </>
  );
}
