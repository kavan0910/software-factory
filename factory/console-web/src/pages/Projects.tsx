import { useRef, useState } from "react";
import "../projects.css";
import { del, patch, post, put, useLive } from "../api";
import { Avatar, PROJECT_ROLES, projectRoleName, useAuth, type ProjectRole } from "../auth";
import { ConfirmDialog, type Ask } from "../confirm";
import { Icon, Skeleton } from "../ui";

type Proj = { id: string; name: string; description: string; tracker_keys: string[]; repos: string[]; tickets: number; member_count: number; role: ProjectRole | null };
type Member = { user_id: string; name: string; email?: string; role: ProjectRole; disabled: boolean | number };
type Detail = Proj & { members: Member[] };
type Repo = { name: string; url: string; default_branch: string; source: "console" | "factory.yaml"; projects: { id: string; name: string }[]; tickets: number };

const say = (e: unknown) => String(e).replace(/^Error: /, "");
const plural = (n: number, one: string, many = one + "s") => `${n} ${n === 1 ? one : many}`;
const shortUrl = (u: string) => u.replace(/^https?:\/\//, "").replace(/\.git$/, "");

export function Projects({ id, go, toast, version }: { id?: string; go: (page: "projects", sub?: string) => void; toast: (m: string) => void; version?: string }) {
  return id ? <ProjectPage id={id} go={go} toast={toast} version={version} /> : <ProjectList go={go} toast={toast} version={version} />;
}

// ---------------------------------------------------------------------------------------------------- the list

function ProjectList({ go, toast, version }: { go: (page: "projects", sub?: string) => void; toast: (m: string) => void; version?: string }) {
  const { can } = useAuth();
  const { data, error, reload } = useLive<Proj[]>("/api/projects", version);
  const [tab, setTab] = useState<"projects" | "repos">("projects");
  const newRef = useRef<HTMLDialogElement>(null);
  if (error) return <div className="empty" role="alert"><h2>The console can't read the projects</h2><p>{error}</p></div>;
  if (!data) return <div className="card"><Skeleton lines={4} /></div>;
  return (
    <div className="stack projects">
      <section className="head">
        <div>
          <p className="page">Projects</p>
          <h1>{tab === "repos" ? "Repositories" : plural(data.length, "project")}</h1>
          <p className="lede">
            {tab === "repos"
              ? "Every repo the factory can change, and the projects that use it."
              : "A project is a set of repos and the people who work on them. Every ticket belongs to one."}
          </p>
        </div>
        {can.admin && (
          <div className="right">
            <button className="btn primary" onClick={() => (tab === "repos" ? document.getElementById("repo-add")?.click() : newRef.current?.showModal())}>
              <Icon name="plus" size={16} />{tab === "repos" ? "Add a repository" : "New project"}
            </button>
          </div>
        )}
      </section>

      {can.admin && (
        <div className="tabs" role="tablist" aria-label="Projects section">
          <button type="button" role="tab" aria-selected={tab === "projects"} onClick={() => setTab("projects")}>Projects</button>
          <button type="button" role="tab" aria-selected={tab === "repos"} onClick={() => setTab("repos")}>Repositories</button>
        </div>
      )}

      {tab === "repos" && can.admin ? (
        <Repos toast={toast} version={version} />
      ) : data.length === 0 ? (
        <div className="empty">
          <h2>{can.admin ? "No projects yet" : "You are not in a project yet"}</h2>
          <p>{can.admin ? "Make one, connect its repos, then add the people who work on it." : "An admin adds you to a project, and its tickets then show up here."}</p>
          {can.admin && <button className="btn primary" onClick={() => newRef.current?.showModal()}><Icon name="plus" size={16} />New project</button>}
        </div>
      ) : (
        <ul className="proj-list">
          {data.map((p) => (
            <li key={p.id}>
              <button type="button" className="proj-row" onClick={() => go("projects", p.id)}>
                <span className="proj-icon"><Icon name="projects" size={18} /></span>
                <span className="proj-main">
                  <b>{p.name}</b>
                  <span className="muted-line">{plural(p.repos.length, "repo")} · {plural(p.member_count, "person", "people")} · {plural(p.tickets, "ticket")}</span>
                </span>
                {!can.admin && p.role && <span className="chip role" data-role={p.role === "manager" ? "manager" : "operator"}>{projectRoleName(p.role)}</span>}
                <code className="proj-key">{p.tracker_keys.join(" ")}</code>
                <Icon name="chevron" size={16} />
              </button>
            </li>
          ))}
        </ul>
      )}

      <NewProject dialog={newRef} onMade={(p) => { toast(`${p.name} is ready`); reload(); go("projects", p.id); }} />
    </div>
  );
}

// ---------------------------------------------------------------------------------------------------- one project

function ProjectPage({ id, go, toast, version }: { id: string; go: (page: "projects", sub?: string) => void; toast: (m: string) => void; version?: string }) {
  const { can, user } = useAuth();
  const { data, error, reload } = useLive<Detail>(`/api/projects/${encodeURIComponent(id)}`, version);
  const repos = useLive<Repo[]>(can.admin ? "/api/repos" : null, version);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const editRef = useRef<HTMLDialogElement>(null);
  const reposRef = useRef<HTMLDialogElement>(null);

  if (error) {
    return (
      <div className="empty" role="alert">
        <h2>That project is not here</h2>
        <p>It may have been deleted, or you are not in it.</p>
        <button className="btn" onClick={() => go("projects")}>Back to projects</button>
      </div>
    );
  }
  if (!data) return <div className="card"><Skeleton lines={5} /></div>;

  const manage = can.admin || data.role === "manager";
  const repoInfo = (name: string) => repos.data?.find((r) => r.name === name);

  async function run(work: () => Promise<unknown>, done: string) {
    setProblem(null);
    try {
      await work();
      toast(done);
      reload();
      return true;
    } catch (e) {
      setProblem(say(e));
      return false;
    }
  }

  return (
    <div className="stack projects">
      <button type="button" className="back-link" onClick={() => go("projects")}><Icon name="chevron" size={14} />Projects</button>

      <section className="head">
        <div>
          <p className="page">{data.tracker_keys.map((k) => <code key={k}>{k}</code>)}{data.role && !can.admin && <span className="chip quiet">You are {projectRoleName(data.role).toLowerCase()}</span>}</p>
          <h1>{data.name}</h1>
          <p className="lede">{data.description || "No description yet."}</p>
        </div>
        {manage && (
          <div className="right">
            <button className="btn" onClick={() => editRef.current?.showModal()}>Edit</button>
            {can.admin && (
              <button className="btn quiet-danger" onClick={() => setAsk({
                title: "Delete this project?",
                body: <><b>{data.name}</b> and its list of people go. {data.tickets ? `It still has ${plural(data.tickets, "ticket")}, so it cannot be deleted yet.` : "Its repos stay."}</>,
                confirm: "Delete project",
                danger: true,
                run: async () => { if (await run(() => del(`/api/projects/${id}`), `${data.name} was deleted`)) go("projects"); },
              })}>Delete</button>
            )}
          </div>
        )}
      </section>
      {problem && <p role="alert" className="error" style={{ margin: 0 }}>{problem}</p>}

      <section className="card flush" aria-labelledby="repos-h">
        <h2 id="repos-h" className="ph">Repositories
          {can.admin && <button className="btn small" style={{ marginLeft: "auto" }} onClick={() => reposRef.current?.showModal()}>Choose repos</button>}
        </h2>
        {data.repos.length === 0 ? (
          <p className="quiet-note">No repos connected yet.{can.admin ? " Choose which ones this project works on." : ""}</p>
        ) : (
          <ul className="plist">
            {data.repos.map((name, i) => {
              const r = repoInfo(name);
              return (
                <li key={name}>
                  <Icon name="repo" size={16} />
                  <span className="grow"><b>{name}</b>{r && <span className="faint">{shortUrl(r.url)}</span>}</span>
                  {i === 0 && data.repos.length > 1 && <span className="chip quiet" title="New tickets start on the first repo">starts here</span>}
                  {r && <span className="chip quiet">{r.default_branch}</span>}
                </li>
              );
            })}
          </ul>
        )}
      </section>

      {data.repos.length > 0 && <Readiness project={data} mayAct={can.admin || data.role === "manager" || data.role === "operator"} toast={toast} version={version} />}

      <section className="card flush" aria-labelledby="people-h">
        <h2 id="people-h" className="ph">People<small>{plural(data.members.length, "person", "people")}</small></h2>
        {data.members.length === 0 ? (
          <p className="quiet-note">Nobody is in this project yet.</p>
        ) : (
          <ul className="plist people-lines">
            {data.members.map((m) => {
              const self = m.user_id === user?.id;
              return (
                <li key={m.user_id} className={m.disabled ? "off" : undefined}>
                  <Avatar name={m.name} email={m.email} size={32} you={self} />
                  <span className="grow"><b>{m.name}{self && <span className="chip quiet">you</span>}{!!m.disabled && <span className="chip fail">Disabled</span>}</b>{m.email && <span className="faint wrap-any">{m.email}</span>}</span>
                  {manage ? (
                    <>
                      <select aria-label={`Role of ${m.name} in ${data.name}`} value={m.role}
                        onChange={(e) => {
                          const next = e.target.value as ProjectRole;
                          setAsk({
                            title: "Change this role?",
                            body: <><b>{m.name}</b> goes from {projectRoleName(m.role)} to {projectRoleName(next)} in <b>{data.name}</b>.</>,
                            confirm: `Make ${projectRoleName(next)}`,
                            run: () => run(() => patch(`/api/projects/${id}/members/${m.user_id}`, { role: next }), `${m.name} is now ${projectRoleName(next).toLowerCase()} in ${data.name}`),
                          });
                        }}>
                        {PROJECT_ROLES.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
                      </select>
                      <button className="btn small quiet-danger" aria-label={`Remove ${m.name} from ${data.name}`}
                        onClick={() => setAsk({
                          title: "Take them out of this project?",
                          body: <><b>{m.name}</b> stops seeing <b>{data.name}</b> and its tickets at once. Their account stays.</>,
                          confirm: "Remove from project",
                          danger: true,
                          run: () => run(() => del(`/api/projects/${id}/members/${m.user_id}`), `${m.name} left ${data.name}`),
                        })}>Remove</button>
                    </>
                  ) : (
                    <span className="chip role" data-role={m.role === "manager" ? "manager" : "operator"}>{projectRoleName(m.role)}</span>
                  )}
                </li>
              );
            })}
          </ul>
        )}
        {manage && <AddPerson onAsk={(email, role) => setAsk({
          title: "Add this person?",
          body: <><b>{email}</b> joins <b>{data.name}</b> as {projectRoleName(role).toLowerCase()}: {PROJECT_ROLES.find((r) => r.id === role)?.help.toLowerCase()}.</>,
          confirm: "Add to project",
          run: () => run(() => post(`/api/projects/${id}/members`, { email, role }), `${email} joined ${data.name}`),
        })} />}
      </section>

      <ConfirmDialog ask={ask} onClose={() => setAsk(null)} />
      <EditProject dialog={editRef} project={data} admin={can.admin} onSaved={() => { toast("Saved"); reload(); }} />
      {can.admin && <ChooseRepos dialog={reposRef} project={data} all={repos.data ?? []} onSaved={() => { toast("Repositories updated"); reload(); }} />}
    </div>
  );
}

type Ready = {
  repo: string; at: number; error: string | null; level: "ready" | "gaps" | "blocked" | "unknown"; passed: number; total: number;
  items: { id: string; ok: boolean; title: string; why: string; fix: string; blocks: boolean; ticket: string }[];
  suggested_profile: string | null;
};
const LEVEL: Record<Ready["level"], { word: string; chip: string; says: string }> = {
  ready: { word: "Ready", chip: "pass", says: "Everything the factory looks for is in place." },
  gaps: { word: "Has gaps", chip: "quiet", says: "Tickets run here, with a weaker safety net until these are fixed." },
  blocked: { word: "Not ready", chip: "fail", says: "Tickets on this repo would fail until the first items are fixed." },
  unknown: { word: "Can't read it", chip: "fail", says: "" },
};

/** Text with `names` in backticks, as code. */
const Ticks = ({ text }: { text: string }) => <>{text.split("`").map((x, i) => (i % 2 ? <code key={i}>{x}</code> : x))}</>;

/** What each repo still needs before tickets on it go well. A check reads the default branch; it never runs its code. */
function Readiness({ project, mayAct, toast, version }: { project: Detail; mayAct: boolean; toast: (m: string) => void; version?: string }) {
  const url = `/api/projects/${encodeURIComponent(project.id)}/readiness`;
  const { data, reload } = useLive<{ repo: string; result: Ready | null }[]>(url, version);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [filed, setFiled] = useState<Record<string, string>>({});
  const attempt = async (work: () => Promise<void>) => {
    setBusy(true);
    setProblem(null);
    try { await work(); } catch (e) { setProblem(say(e)); } finally { setBusy(false); }
  };
  const check = () => attempt(async () => { await post(url, {}); reload(); });
  const file = (repo: string, i: Ready["items"][number]) => attempt(async () => {
    const t = await post<{ key: string }>("/api/tickets", { project: project.id, title: i.ticket, description: `${i.fix} ${i.why}\n\nFound by the readiness check on ${repo}.` });
    setFiled((f) => ({ ...f, [`${repo}:${i.id}`]: t.key }));
    toast(`${t.key} is on the line`);
  });
  const later = (r: Ready) => r.items.filter((i) => !i.ok && !i.blocks).length;
  const gaps = (repo: string, items: Ready["items"]) => (
    <ul>
      {items.map((i) => {
        const made = filed[`${repo}:${i.id}`];
        return (
          <li key={i.id}>
            <Icon name="x" size={14} />
            <span><b>{i.title}{i.blocks && <span className="chip fail">needed</span>}</b><span className="muted"><Ticks text={`${i.why} ${i.fix}`} /></span></span>
            {/* a new ticket always starts on the project's first repo, so only its gaps can be filed */}
            {mayAct && i.ticket && repo === project.repos[0] && (made
              ? <a href={`#/runs/${made}`}>{made}</a>
              : <button className="btn small" disabled={busy} onClick={() => file(repo, i)}>File a ticket</button>)}
          </li>
        );
      })}
    </ul>
  );
  return (
    <section className="card flush" aria-labelledby="ready-h">
      <h2 id="ready-h" className="ph">Ready for the factory?
        {mayAct && <button className="btn small" style={{ marginLeft: "auto" }} disabled={busy} onClick={check}>{busy ? "Checking…" : data?.some((x) => x.result) ? "Check again" : "Check the repos"}</button>}
      </h2>
      {problem && <p role="alert" className="error" style={{ margin: 0, padding: "12px 20px" }}>{problem}</p>}
      {data && !data.some((x) => x.result) && <p className="quiet-note">Not checked yet. A check reads each repo's default branch and lists what is missing. It runs nothing in the repo.</p>}
      <ul className="plist ready">
        {data?.some((x) => x.result) && data.map(({ repo, result: r }) => !r ? (
          <li key={repo}><span className="grow"><b>{repo}</b></span><span className="chip quiet">Not checked yet</span></li>
        ) : (
          <li key={repo}>
            <details open={r.level !== "ready"}>
              <summary><b>{repo}</b><span className={`chip ${LEVEL[r.level].chip}`}>{LEVEL[r.level].word}</span>{r.total > 0 && <span className="faint">{r.passed} of {r.total}</span>}</summary>
              <p className="muted">{r.error ?? LEVEL[r.level].says}</p>
              {gaps(repo, r.items.filter((i) => !i.ok && (r.level !== "blocked" || i.blocks)))}
              {r.suggested_profile && (
                <div className="suggest">
                  <p><b>A starting profile</b> <span className="muted">Save it as .factory/profile.yaml, run each command yourself once, then commit it.</span></p>
                  <pre className="block" tabIndex={0} aria-label="Suggested profile">{r.suggested_profile}</pre>
                  <button className="btn small" onClick={() => navigator.clipboard.writeText(r.suggested_profile!).then(() => toast("Copied"), () => toast("Your browser did not allow copying: select the text instead"))}>Copy</button>
                </div>
              )}
              {r.level === "blocked" && later(r) > 0 && (
                <details className="later"><summary>{plural(later(r), "smaller gap")} to look at after that</summary>{gaps(repo, r.items.filter((i) => !i.ok && !i.blocks))}</details>
              )}
              {r.items.some((i) => i.ok) && <p className="faint">In place: {r.items.filter((i) => i.ok).map((i) => i.title.toLowerCase()).join(", ")}.</p>}
            </details>
          </li>
        ))}
      </ul>
    </section>
  );
}

function AddPerson({ onAsk }: { onAsk: (email: string, role: ProjectRole) => void }) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<ProjectRole>("operator");
  return (
    <form className="add-person" onSubmit={(e) => { e.preventDefault(); if (email.trim()) { onAsk(email.trim().toLowerCase(), role); setEmail(""); } }}>
      <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="Add someone by their account email" aria-label="Email of the person to add" autoComplete="off" spellCheck={false} required />
      <select aria-label="Role in this project" value={role} onChange={(e) => setRole(e.target.value as ProjectRole)}>
        {PROJECT_ROLES.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
      </select>
      <button className="btn" disabled={!email.trim()}>Add</button>
    </form>
  );
}

// ---------------------------------------------------------------------------------------------------- repositories (admin)

function Repos({ toast, version }: { toast: (m: string) => void; version?: string }) {
  const { data, error, reload } = useLive<Repo[]>("/api/repos", version);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const addRef = useRef<HTMLDialogElement>(null);
  if (error) return <div className="empty" role="alert"><h2>The console can't read the repositories</h2><p>{error}</p></div>;
  if (!data) return <div className="card"><Skeleton lines={4} /></div>;
  return (
    <>
      {problem && <p role="alert" className="error" style={{ margin: 0 }}>{problem}</p>}
      <section className="card flush" aria-label="Repositories">
        <ul className="plist repo-lines">
          {data.map((r) => (
            <li key={r.name}>
              <Icon name="repo" size={16} />
              <span className="grow"><b>{r.name}</b><span className="faint">{shortUrl(r.url)} · {r.default_branch}</span></span>
              <span className="used">
                {r.projects.length ? r.projects.map((p) => <span key={p.id} className="chip quiet">{p.name}</span>) : <span className="faint">Not used</span>}
              </span>
              {r.source === "console" ? (
                <button className="btn small quiet-danger" aria-label={`Remove ${r.name}`} onClick={() => setAsk({
                  title: "Remove this repository?",
                  body: <><b>{r.name}</b> leaves the factory's list. The repo itself is untouched.</>,
                  confirm: "Remove",
                  danger: true,
                  run: async () => {
                    setProblem(null);
                    try { await del(`/api/repos/${encodeURIComponent(r.name)}`); toast(`${r.name} removed`); reload(); } catch (e) { setProblem(say(e)); }
                  },
                })}>Remove</button>
              ) : <span className="faint src" title="Declared in factory.yaml, where its hooks live">yaml</span>}
            </li>
          ))}
        </ul>
      </section>
      <button id="repo-add" type="button" hidden onClick={() => addRef.current?.showModal()} />
      <ConfirmDialog ask={ask} onClose={() => setAsk(null)} />
      <AddRepo dialog={addRef} onAdded={(n) => { toast(`${n} added`); reload(); }} />
    </>
  );
}

// ---------------------------------------------------------------------------------------------------- dialogs

type DialogProps = { dialog: React.RefObject<HTMLDialogElement> };

function Shell({ dialog, id, title, lede, onClose, children }: DialogProps & { id: string; title: string; lede?: string; onClose?: () => void; children: React.ReactNode }) {
  return (
    <dialog ref={dialog} aria-labelledby={id} onClick={(e) => { if (e.target === dialog.current) dialog.current?.close(); }} onClose={onClose}>
      <div className="dhead"><h2 id={id}>{title}</h2>{lede && <p>{lede}</p>}</div>
      <div className="dbody">{children}</div>
    </dialog>
  );
}

function Buttons({ dialog, busy, label }: DialogProps & { busy: boolean; label: string }) {
  return (
    <div className="row" style={{ justifyContent: "flex-end" }}>
      <button type="button" className="btn ghost" onClick={() => dialog.current?.close()}>Cancel</button>
      <button type="submit" className="btn primary" disabled={busy}>{busy ? "Saving…" : label}</button>
    </div>
  );
}

function useForm(dialog: React.RefObject<HTMLDialogElement>, work: (fd: FormData) => Promise<void>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return {
    busy,
    error,
    reset: () => setError(null),
    submit: async (e: React.FormEvent<HTMLFormElement>) => {
      e.preventDefault();
      const form = e.currentTarget;
      setBusy(true);
      setError(null);
      try {
        await work(new FormData(form));
        dialog.current?.close();
        form.reset();
      } catch (err) {
        setError(say(err));
      } finally {
        setBusy(false);
      }
    },
  };
}

function NewProject({ dialog, onMade }: DialogProps & { onMade: (p: Proj) => void }) {
  const repos = useLive<Repo[]>("/api/repos", undefined);
  const form = useForm(dialog, async (fd) => {
    const made = await post<Proj>("/api/projects", {
      name: String(fd.get("name")).trim(),
      tracker_keys: String(fd.get("key")).trim(),
      description: String(fd.get("description") ?? "").trim(),
      repos: fd.getAll("repo").map(String),
    });
    onMade(made);
  });
  return (
    <Shell dialog={dialog} id="np-title" title="New project" lede="Name it, pick the key its tickets start with, and connect repos." onClose={form.reset}>
      <form className="dform" onSubmit={form.submit}>
        <label>Name<input name="name" required maxLength={60} autoFocus autoComplete="off" placeholder="Payments" /></label>
        <label>Ticket key
          <input name="key" required maxLength={10} autoComplete="off" spellCheck={false} placeholder="PAY" style={{ textTransform: "uppercase", fontFamily: "var(--mono)" }} />
          <small>Its tickets are named PAY-1, PAY-2 and so on. One key belongs to one project.</small>
        </label>
        <label>Description <small>(optional)</small><input name="description" maxLength={400} autoComplete="off" placeholder="What this project is for" /></label>
        <fieldset className="pick">
          <legend>Repositories</legend>
          {(repos.data ?? []).map((r) => (
            <label key={r.name} className="check"><input type="checkbox" name="repo" value={r.name} /><span>{r.name}<small>{shortUrl(r.url)}</small></span></label>
          ))}
          {repos.data && repos.data.length === 0 && <p className="faint" style={{ margin: 0 }}>No repos yet: add one under Repositories first, or connect repos later.</p>}
        </fieldset>
        {form.error && <p className="error" role="alert" style={{ margin: 0 }}>{form.error}</p>}
        <Buttons dialog={dialog} busy={form.busy} label="Create project" />
      </form>
    </Shell>
  );
}

function EditProject({ dialog, project, admin, onSaved }: DialogProps & { project: Detail; admin: boolean; onSaved: () => void }) {
  const form = useForm(dialog, async (fd) => {
    await patch(`/api/projects/${project.id}`, {
      name: String(fd.get("name")).trim(),
      description: String(fd.get("description") ?? "").trim(),
      ...(admin ? { tracker_keys: String(fd.get("key")).trim() } : {}),
    });
    onSaved();
  });
  return (
    <Shell dialog={dialog} id="ep-title" title="Edit project" onClose={form.reset}>
      <form className="dform" onSubmit={form.submit} key={project.name + project.description + project.tracker_keys.join()}>
        <label>Name<input name="name" required maxLength={60} defaultValue={project.name} autoComplete="off" /></label>
        <label>Description<input name="description" maxLength={400} defaultValue={project.description} autoComplete="off" /></label>
        {admin && (
          <label>Ticket key
            <input name="key" required maxLength={32} defaultValue={project.tracker_keys.join(", ")} autoComplete="off" spellCheck={false} style={{ fontFamily: "var(--mono)" }} />
            <small>Several keys are separated by commas. A key with tickets cannot be taken away.</small>
          </label>
        )}
        {form.error && <p className="error" role="alert" style={{ margin: 0 }}>{form.error}</p>}
        <Buttons dialog={dialog} busy={form.busy} label="Save" />
      </form>
    </Shell>
  );
}

function ChooseRepos({ dialog, project, all, onSaved }: DialogProps & { project: Detail; all: Repo[]; onSaved: () => void }) {
  const form = useForm(dialog, async (fd) => {
    await put(`/api/projects/${project.id}/repos`, { repos: fd.getAll("repo").map(String) });
    onSaved();
  });
  return (
    <Shell dialog={dialog} id="cr-title" title="Choose repositories" lede="New tickets start on the first one you tick. A repo that an unfinished ticket is working on cannot be taken away." onClose={form.reset}>
      <form className="dform" onSubmit={form.submit} key={project.repos.join()}>
        <fieldset className="pick">
          <legend className="sr">Repositories</legend>
          {all.map((r) => (
            <label key={r.name} className="check"><input type="checkbox" name="repo" value={r.name} defaultChecked={project.repos.includes(r.name)} /><span>{r.name}<small>{shortUrl(r.url)}</small></span></label>
          ))}
        </fieldset>
        {form.error && <p className="error" role="alert" style={{ margin: 0 }}>{form.error}</p>}
        <Buttons dialog={dialog} busy={form.busy} label="Save" />
      </form>
    </Shell>
  );
}

function AddRepo({ dialog, onAdded }: DialogProps & { onAdded: (name: string) => void }) {
  const form = useForm(dialog, async (fd) => {
    const name = String(fd.get("name")).trim();
    await post("/api/repos", { name, url: String(fd.get("url")).trim(), default_branch: String(fd.get("branch")).trim() || "main" });
    onAdded(name);
  });
  return (
    <Shell dialog={dialog} id="ar-title" title="Add a repository" lede="Hooks and formatters for a repo live in factory.yaml; this adds the repo itself." onClose={form.reset}>
      <form className="dform" onSubmit={form.submit}>
        <label>Name<input name="name" required maxLength={60} autoFocus autoComplete="off" placeholder="payments-api" /></label>
        <label>Address<input name="url" type="url" required autoComplete="off" spellCheck={false} placeholder="https://github.com/acme/payments-api" />
          <small>An https address. Access comes from the git host settings, never from the address.</small>
        </label>
        <label>Default branch<input name="branch" maxLength={100} defaultValue="main" autoComplete="off" spellCheck={false} /></label>
        {form.error && <p className="error" role="alert" style={{ margin: 0 }}>{form.error}</p>}
        <Buttons dialog={dialog} busy={form.busy} label="Add repository" />
      </form>
    </Shell>
  );
}
