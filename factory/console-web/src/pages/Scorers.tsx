import { useMemo, useState } from "react";
import { ago, tidy, useLive } from "../api";
import type { Go } from "../App";
import { nameOf } from "../stations";
import { Empty, Failed, Icon, More, PageHead, Plate, Result, Skeleton, TabPanel, Tabs } from "../ui";

type Data = {
  scorers: { name: string; title: string; kind: string; threshold: number; owner: string; desc: string; improves: string }[];
  scores: { ticket: string; scorer: string; score: number; threshold: number; passed: number; reason: string; at: number }[];
  improvements: { id: number; scorer: string; tickets_json: string; title: string; pr_url: string | null; status: string; at: number }[];
  lessons: { id: number; text: string; kind: string; creator: string | null; repo: string | null; status: string; helped: number; used: number; source_ticket: string | null }[];
};

type Tab = "results" | "scorers" | "learned";

export function Scorers({ version, go }: { version?: string; go: Go }) {
  const { data, error, reload } = useLive<Data>("/api/scorers", version);
  const [tab, setTab] = useState<Tab>("results");
  if (error && !data) return <><PageHead title="Scorers" /><Failed what="the scorers" error={error} retry={reload} /></>;
  if (!data) return <><PageHead title="Scorers" /><div className="card" aria-busy="true"><Skeleton lines={6} /></div></>;
  const runs = [...new Set(data.scores.map((s) => s.ticket))].sort((a, b) => b.localeCompare(a, undefined, { numeric: true }));
  const fails = data.scores.filter((s) => !s.passed);
  const learned = data.improvements.length + data.lessons.length;
  return (
    <>
      <PageHead title={runs.length === 0 ? "Scorers" : fails.length === 0 ? "Every score passes" : `${fails.length} ${fails.length === 1 ? "score fails" : "scores fail"}`}
        sub={runs.length ? `Across ${runs.length} ${runs.length === 1 ? "run" : "runs"}` : undefined} />
      <Tabs id="sc" label="Scorers sections" value={tab} onChange={setTab} options={[
        { id: "results", label: "Results", count: runs.length || undefined }, { id: "scorers", label: "Scorers", count: data.scorers.length }, { id: "learned", label: "Learned", count: learned || undefined }]} />
      <TabPanel id="sc" tab={tab}>
        {tab === "results" && <Results data={data} runs={runs} go={go} />}
        {tab === "scorers" && (
          <div className="card">
            <p className="muted intro">Code checks grade first, then a Haiku judge for what code can't see. When the two disagree, the lower score counts.</p>
            <ul className="rows">
              {data.scorers.map((s) => (
                <li key={s.name}><More label={<><b>{nameOf(s.name)}</b><span className="faint">Passes at {s.threshold.toFixed(2)}</span></>}>
                  <p>{s.desc}</p>
                  <p className="faint">{nameOf(s.kind)} scorer, owned by {s.owner}. Improves <code>{s.improves}</code></p>
                </More></li>
              ))}
            </ul>
          </div>
        )}
        {tab === "learned" && <Learned data={data} />}
      </TabPanel>
    </>
  );
}

const SHOWN = 30;
/** Failures lead: each run says what failed and why. Everything that passed is one click away. */
function Results({ data, runs, go }: { data: Data; runs: string[]; go: Go }) {
  const [all, setAll] = useState(false);
  // Grouped once per fetch, not once per comparison: the poll renders this page every second. (`runs` comes from `data`.)
  const { of, sorted } = useMemo(() => {
    const of = new Map<string, Data["scores"]>(runs.map((t) => [t, []]));
    for (const s of data.scores) of.get(s.ticket)!.push(s);
    for (const list of of.values()) list.sort((a, b) => a.passed - b.passed || a.score - b.score);
    const failed = new Map([...of].map(([t, list]) => [t, list.filter((s) => !s.passed).length]));
    return { of, sorted: [...runs].sort((a, b) => failed.get(b)! - failed.get(a)!) };
  }, [data]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!runs.length) return <Empty title="No run is scored yet"><p>The scorers grade a ticket when its pull request opens, and again at merge.</p></Empty>;
  return (
    <div className="card">
      <ul className="rows">
        {sorted.slice(0, all ? undefined : SHOWN).map((t) => {
          const scores = of.get(t)!, bad = scores.filter((s) => !s.passed);
          return (
            <li key={t}><More label={<><Plate k={t} /><b className="grow cut">{bad.length ? bad.map((s) => nameOf(s.scorer)).join(", ") : "All passed"}</b>
              <Result ok={!bad.length}>{scores.length - bad.length} of {scores.length}</Result></>}>
              <ul className="scores">
                {scores.map((s) => <li key={s.scorer}><Result ok={!!s.passed}>{s.score.toFixed(2)}</Result><span><b>{nameOf(s.scorer)}</b><small>{s.reason}</small></span></li>)}
              </ul>
              {data.scorers.length > scores.length && <p className="faint">{data.scorers.filter((x) => !scores.some((s) => s.scorer === x.name)).map((x) => nameOf(x.name)).join(", ")} had nothing to judge on this run.</p>}
              <button type="button" className="btn small" onClick={() => go("runs", t)}>Open {t}</button>
            </More></li>
          );
        })}
      </ul>
      {!all && sorted.length > SHOWN && <button type="button" className="btn ghost" onClick={() => setAll(true)}>Show all {sorted.length} runs</button>}
    </div>
  );
}

function Learned({ data }: { data: Data }) {
  if (!data.improvements.length && !data.lessons.length) return <Empty title="Nothing learned yet"><p>When a scorer keeps failing, the improver opens a pull request against the agent that caused it. Lessons from reviews land here too.</p></Empty>;
  return (
    <div className="stack">
      {data.improvements.length > 0 && (
        <section className="card">
          <h2>Improver pull requests</h2>
          <ul className="rows">
            {data.improvements.map((i) => (
              <li key={i.id} className="rowline">
                <span className="main"><b>{i.pr_url ? <a href={i.pr_url} target="_blank" rel="noreferrer">{i.title}</a> : i.title}</b><span>{nameOf(i.scorer)}, from {JSON.parse(i.tickets_json).join(", ")}, {ago(i.at)}</span></span>
                {i.status === "merged" ? <Result ok>Merged</Result> : <span className="faint">{nameOf(i.status)}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}
      {data.lessons.length > 0 && (
        <section className="card">
          <h2>Lessons</h2>
          <ul className="rows">
            {data.lessons.slice(0, 8).map((l) => (
              <li key={l.id} className="rowline" title={`L${l.id}`}>
                <span className="main"><b>{tidy(l.text)}</b><span>{nameOf(l.kind)} lesson for {l.creator ?? l.repo ?? "everyone"}, helped {l.helped} of {l.used} times</span></span>
                {l.status === "pending" ? <span className="status person"><Icon name="person" size={14} />Needs approval</span> : l.status === "live" ? <Result ok>Live</Result> : <span className="faint">{nameOf(l.status)}</span>}
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
