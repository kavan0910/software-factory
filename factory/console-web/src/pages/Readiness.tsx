import { useState } from "react";
import { post, useLive } from "../api";
import { More, Result, Skeleton } from "../ui";

type Item = { id: string; ok: boolean; title: string; why: string; fix: string; blocks: boolean; ticket: string };
type Ready = {
  repo: string; at: number; error: string | null; level: "ready" | "gaps" | "blocked" | "unknown"; passed: number; total: number;
  items: Item[]; suggested_profile: string | null;
};
const LEVEL: Record<Ready["level"], { word: string; ok: boolean | null; says: string }> = {
  ready: { word: "Ready", ok: true, says: "Everything the factory looks for is in place." },
  gaps: { word: "Has gaps", ok: null, says: "Tickets run here, with a weaker safety net until these are fixed." },
  blocked: { word: "Not ready", ok: false, says: "Tickets on this repo would fail until these are fixed." },
  unknown: { word: "Can't read it", ok: false, says: "" },
};
const say = (e: unknown) => String(e).replace(/^Error: /, "");

/** Text with `names` in backticks, as code. */
const Ticks = ({ text }: { text: string }) => <>{text.split("`").map((x, i) => (i % 2 ? <code key={i}>{x}</code> : x))}</>;

/** What each repo still needs before tickets on it go well. A check reads the default branch; it never runs its code. */
export function Readiness({ project, mayAct, toast, version }: { project: { id: string; repos: string[] }; mayAct: boolean; toast: (m: string, bad?: boolean) => void; version?: string }) {
  const url = `/api/projects/${encodeURIComponent(project.id)}/readiness`;
  const { data, error, reload } = useLive<{ repo: string; result: Ready | null }[]>(url, version);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [filed, setFiled] = useState<Record<string, string>>({});
  const attempt = async (work: () => Promise<void>) => {
    setBusy(true);
    setProblem(null);
    try { await work(); } catch (e) { setProblem(say(e)); } finally { setBusy(false); }
  };
  const check = () => attempt(async () => { await post(url, {}); reload(); });
  const file = (repo: string, i: Item) => attempt(async () => {
    const t = await post<{ key: string }>("/api/tickets", { project: project.id, title: i.ticket, description: `${i.fix} ${i.why}\n\nFound by the readiness check on ${repo}.` });
    setFiled((f) => ({ ...f, [`${repo}:${i.id}`]: t.key }));
    toast(`${t.key} is on the line`);
  });
  const checked = !!data?.some((x) => x.result);
  const gaps = (repo: string, items: Item[]) => (
    <ul className="rows gaps">
      {items.map((i) => {
        const made = filed[`${repo}:${i.id}`];
        return (
          <li key={i.id} className="rowline">
            <span className="main"><b>{i.title}</b><span><Ticks text={i.fix} /></span><span><Ticks text={i.why} /></span></span>
            {/* a new ticket always starts on the project's first repo, so only its gaps can be filed */}
            {mayAct && i.ticket && repo === project.repos[0] && (made
              ? <a href={`#/runs/${made}`}>{made}</a>
              : <button className="btn small" disabled={busy} aria-label={`File a ticket: ${i.title}`} onClick={() => file(repo, i)}>File a ticket</button>)}
          </li>
        );
      })}
    </ul>
  );
  return (
    <section className="card readiness" aria-labelledby="ready-h">
      <div className="row spread">
        <h2 id="ready-h">Ready for the factory?</h2>
        {mayAct && <button className="btn small" disabled={busy} onClick={check}>{busy ? "Checking…" : checked ? "Check again" : "Check the repos"}</button>}
      </div>
      {(problem ?? (data ? null : error)) && <p role="alert" className="error">{problem ?? error}</p>}
      {!data && !error && <Skeleton lines={2} />}
      {data && !checked && <p className="muted">A check reads each repo's default branch and lists what is missing. It runs nothing in the repo.</p>}
      {checked && (
        <ul className="rows">
          {data!.map(({ repo, result: r }) => {
            if (!r) return <li key={repo} className="rowline"><span className="main"><b>{repo}</b></span><span className="faint">Not checked yet</span></li>;
            const missing = r.items.filter((i) => !i.ok), first = r.level === "blocked" ? missing.filter((i) => i.blocks) : missing, later = missing.filter((i) => !first.includes(i));
            const inPlace = r.items.filter((i) => i.ok), l = LEVEL[r.level];
            return (
              <li key={repo}>
                <More open={r.level === "blocked" || r.level === "unknown"} label={<><b>{repo}</b><span className="grow faint">{r.total > 0 ? `${r.passed} of ${r.total} in place` : ""}</span>{l.ok === null ? <span className="muted">{l.word}</span> : <Result ok={l.ok}>{l.word}</Result>}</>}>
                  <p className="muted">{r.error ?? l.says}</p>
                  {first.length > 0 && gaps(repo, first)}
                  {later.length > 0 && <More label={`${later.length} smaller ${later.length === 1 ? "gap" : "gaps"} to look at after that`}>{gaps(repo, later)}</More>}
                  {r.suggested_profile && (
                    <More label="A starting profile for this repo">
                      <div className="suggest">
                        <p className="muted">Save it as <code>.factory/profile.yaml</code>, run each command yourself once, then commit it.</p>
                        <pre className="block" tabIndex={0} aria-label="Suggested profile">{r.suggested_profile}</pre>
                        <button className="btn small" onClick={() => navigator.clipboard.writeText(r.suggested_profile!).then(() => toast("Copied"), () => toast("Your browser did not allow copying: select the text instead", true))}>Copy</button>
                      </div>
                    </More>
                  )}
                  {inPlace.length > 0 && <p className="faint">In place: {inPlace.map((i) => i.title.toLowerCase()).join(", ")}.</p>}
                </More>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
}
