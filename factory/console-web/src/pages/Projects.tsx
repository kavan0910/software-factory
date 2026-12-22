import { useState } from "react";
import { del, patch, post, put, useLive } from "../api";
import { Avatar, PROJECT_ROLES, projectRoleName, useAuth, type ProjectRole } from "../auth";
import { ConfirmDialog, type Ask } from "../confirm";
import { Readiness } from "./Readiness";
import { Dialog, Empty, Failed, Icon, More, PageHead, Skeleton, TabPanel, Tabs } from "../ui";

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
  const [making, setMaking] = useState(false);
  const [adding, setAdding] = useState(false);
  if (error && !data) return <><PageHead title="Projects" /><Failed what="the projects" error={error} retry={reload} /></>;
  if (!data) return <><PageHead title="Projects" /><div className="card" aria-busy="true"><Skeleton lines={4} /></div></>;
  const list = data.length === 0 ? (
    <Empty title={can.admin ? "No projects yet" : "You are not in a project yet"}>
      <p>{can.admin ? "Make one, connect its repos, then add the people who work on it." : "An admin adds you to a project, and its tickets then show up here."}</p>
    </Empty>
  ) : (
    <section className="card" aria-label="Projects">
      <ul className="rows">
        {data.map((p) => (
          <li key={p.id}>
            <a className="rowline" href={`#/projects/${encodeURIComponent(p.id)}`} title={p.description}>
              <span className="main"><b>{p.name}</b><span>{plural(p.tickets, "ticket")}, {plural(p.repos.length, "repo")}, {plural(p.member_count, "person", "people")}</span></span>
              {!can.admin && p.role && <span className="faint">{projectRoleName(p.role)}</span>}
              <span className="key">{p.tracker_keys.join(" ")}</span>
              <Icon name="next" size={17} />
            </a>
          </li>
        ))}
      </ul>
    </section>
  );
  return (
    <>
      <PageHead title="Projects">
        {can.admin && <button className="btn primary lead" onClick={() => (tab === "repos" ? setAdding(true) : setMaking(true))}><Icon name="plus" size={17} />{tab === "repos" ? "Add a repository" : "New project"}</button>}
      </PageHead>
      {can.admin ? (
        <>
          <Tabs id="pj" label="Projects section" value={tab} onChange={setTab} options={[{ id: "projects", label: "Projects", count: data.length }, { id: "repos", label: "Repositories" }]} />
          <TabPanel id="pj" tab={tab}>{tab === "repos" ? <Repos toast={toast} version={version} adding={adding} setAdding={setAdding} /> : list}</TabPanel>
        </>
      ) : list}
      <NewProject open={making} onClose={() => setMaking(false)} onMade={(p) => { toast(`${p.name} is ready`); reload(); go("projects", p.id); }} />
    </>
  );
}

// ---------------------------------------------------------------------------------------------------- one project

function ProjectPage({ id, go, toast, version }: { id: string; go: (page: "projects", sub?: string) => void; toast: (m: string) => void; version?: string }) {
  const { can, user } = useAuth();
  const { data, error, reload } = useLive<Detail>(`/api/projects/${encodeURIComponent(id)}`, version);
  const repos = useLive<Repo[]>(can.admin ? "/api/repos" : null, version);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [editing, setEditing] = useState(false);
  const [choosing, setChoosing] = useState(false);

  const crumb = <nav className="crumb" aria-label="Projects"><a href="#/projects"><Icon name="back" size={17} />Projects</a></nav>;
  if (error && !data) return <>{crumb}<Empty alert page title="That project is not here" action={<button className="btn" onClick={() => go("projects")}>Back to projects</button>}><p>It may have been deleted, or you are not in it.</p></Empty></>;
  if (!data) return <>{crumb}<div className="card" aria-busy="true"><Skeleton lines={5} /></div></>;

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
    <>
      {crumb}
      <PageHead title={data.name} sub={data.description || undefined}>
        <span className="key">{data.tracker_keys.join(" ")}</span>
        {data.role && !can.admin && <span className="faint">You are {projectRoleName(data.role).toLowerCase()}</span>}
        {manage && <button className="btn" onClick={() => setEditing(true)}>Edit</button>}
      </PageHead>
      {problem && <p role="alert" className="error problem">{problem}</p>}
      <div className="stack">
        <section className="card" aria-labelledby="people-h">
          <h2 id="people-h">People<small>{data.members.length || ""}</small></h2>
          {data.members.length === 0 && <p className="muted">Nobody is in this project yet.</p>}
          <ul className="rows">
            {data.members.map((m) => {
              const self = m.user_id === user?.id;
              return (
                <li key={m.user_id} className={`rowline person-row${m.disabled ? " off" : ""}`}>
                  <Avatar name={m.name} email={m.email} size={36} you={self} />
                  <span className="main"><b>{m.name}{self ? " (you)" : ""}{m.disabled ? <span className="fail"> Disabled</span> : null}</b>{m.email && <span>{m.email}</span>}</span>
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
                  ) : <span className="faint">{projectRoleName(m.role)}</span>}
                </li>
              );
            })}
          </ul>
          {manage && <AddPerson onAsk={(email, role) => setAsk({
            title: "Add this person?",
            body: <><b>{email}</b> joins <b>{data.name}</b> as {projectRoleName(role).toLowerCase()}: {PROJECT_ROLES.find((r) => r.id === role)?.help.toLowerCase()}.</>,
            confirm: "Add to project",
            run: () => run(() => post(`/api/projects/${id}/members`, { email, role }), `${email} joined ${data.name}`),
          })} />}
        </section>

        {data.repos.length > 0 && <Readiness project={data} mayAct={can.admin || data.role === "manager" || data.role === "operator"} toast={toast} version={version} />}

        <section className="card" aria-labelledby="repos-h">
          <div className="row spread"><h2 id="repos-h">Repositories</h2>{can.admin && <button className="btn small" onClick={() => setChoosing(true)}>Choose repos</button>}</div>
          {data.repos.length === 0 ? <p className="muted">No repos connected yet.{can.admin ? " Choose which ones this project works on." : ""}</p> : (
            <ul className="rows">
              {data.repos.map((name, i) => {
                const r = repoInfo(name);
                return (
                  <li key={name} className="rowline">
                    <span className="main"><b>{name}</b>{r && <span>{shortUrl(r.url)}, {r.default_branch}</span>}</span>
                    {i === 0 && data.repos.length > 1 && <span className="faint" title="New tickets start on the first repo">New tickets start here</span>}
                  </li>
                );
              })}
            </ul>
          )}
        </section>
        {can.admin && (
          <More label="Delete this project">
            <div className="row">
              <p className="muted grow">{data.tickets ? `It still has ${plural(data.tickets, "ticket")}, so it cannot be deleted yet.` : "The project and its list of people go. Its repos stay."}</p>
              <button className="btn quiet-danger" onClick={() => setAsk({
                title: "Delete this project?",
                body: <><b>{data.name}</b> and its list of people go. {data.tickets ? `It still has ${plural(data.tickets, "ticket")}, so it cannot be deleted yet.` : "Its repos stay."}</>,
                confirm: "Delete project",
                danger: true,
                run: async () => { if (await run(() => del(`/api/projects/${id}`), `${data.name} was deleted`)) go("projects"); },
              })}>Delete project</button>
            </div>
          </More>
        )}
      </div>

      <ConfirmDialog ask={ask} onClose={() => setAsk(null)} />
      <EditProject open={editing} onClose={() => setEditing(false)} project={data} admin={can.admin} onSaved={() => { toast("Saved"); reload(); }} />
      {can.admin && <ChooseRepos open={choosing} onClose={() => setChoosing(false)} project={data} all={repos.data ?? []} onSaved={() => { toast("Repositories updated"); reload(); }} />}
    </>
  );
}

function AddPerson({ onAsk }: { onAsk: (email: string, role: ProjectRole) => void }) {
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<ProjectRole>("operator");
  return (
    <form className="inline add-person" onSubmit={(e) => { e.preventDefault(); if (email.trim()) { onAsk(email.trim().toLowerCase(), role); setEmail(""); } }}>
      <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="Add someone by their account email" aria-label="Email of the person to add" autoComplete="off" spellCheck={false} required />
      <select aria-label="Role in this project" value={role} onChange={(e) => setRole(e.target.value as ProjectRole)}>
        {PROJECT_ROLES.map((r) => <option key={r.id} value={r.id}>{r.name}</option>)}
      </select>
      <button className="btn" disabled={!email.trim()}>Add</button>
    </form>
  );
}

// ---------------------------------------------------------------------------------------------------- repositories (admin)

function Repos({ toast, version, adding, setAdding }: { toast: (m: string) => void; version?: string; adding: boolean; setAdding: (on: boolean) => void }) {
  const { data, error, reload } = useLive<Repo[]>("/api/repos", version);
  const [ask, setAsk] = useState<Ask | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  if (error && !data) return <Failed what="the repositories" error={error} retry={reload} />;
  if (!data) return <div className="card"><Skeleton lines={4} /></div>;
  return (
    <>
      {problem && <p role="alert" className="error problem">{problem}</p>}
      {data.length === 0 ? <Empty title="No repositories yet"><p>Add the first one, then connect it to a project.</p></Empty> : (
        <section className="card" aria-label="Repositories">
          <ul className="rows">
            {data.map((r) => (
              <li key={r.name} className="rowline">
                <span className="main"><b>{r.name}</b><span>{shortUrl(r.url)}, {r.default_branch}</span></span>
                <span className="faint used">{r.projects.length ? `Used by ${r.projects.map((p) => p.name).join(", ")}` : "Not used"}</span>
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
                ) : <span className="faint" title="Declared in factory.yaml, where its hooks live">In factory.yaml</span>}
              </li>
            ))}
          </ul>
        </section>
      )}
      <ConfirmDialog ask={ask} onClose={() => setAsk(null)} />
      <AddRepo open={adding} onClose={() => setAdding(false)} onAdded={(n) => { toast(`${n} added`); reload(); }} />
    </>
  );
}

// ---------------------------------------------------------------------------------------------------- dialogs

type DialogProps = { open: boolean; onClose: () => void };

const Submit = ({ busy, label }: { busy: boolean; label: string }) => <div className="row end"><button type="submit" className="btn primary" disabled={busy}>{busy ? "Saving…" : label}</button></div>;

/** What was typed stays when the server says no. */
function useForm(onClose: () => void, work: (fd: FormData) => Promise<void>) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  return {
    busy, error,
    close: () => { setError(null); onClose(); },
    submit: async (e: React.FormEvent<HTMLFormElement>) => {
      e.preventDefault();
      const fd = new FormData(e.currentTarget);
      setBusy(true);
      setError(null);
      try { await work(fd); onClose(); } catch (err) { setError(say(err)); } finally { setBusy(false); }
    },
  };
}

function NewProject({ open, onClose, onMade }: DialogProps & { onMade: (p: Proj) => void }) {
  const repos = useLive<Repo[]>("/api/repos", undefined);
  const form = useForm(onClose, async (fd) => {
    const made = await post<Proj>("/api/projects", {
      name: String(fd.get("name")).trim(),
      tracker_keys: String(fd.get("key")).trim(),
      description: String(fd.get("description") ?? "").trim(),
      repos: fd.getAll("repo").map(String),
    });
    onMade(made);
  });
  return (
    <Dialog open={open} onClose={form.close} busy={form.busy} title="New project" lede="Name it, pick the key its tickets start with, and connect repos.">
      <form className="form" onSubmit={form.submit}>
        <label className="field"><span>Name</span><input name="name" required maxLength={60} data-autofocus autoComplete="off" placeholder="Payments" /></label>
        <label className="field"><span>Ticket key</span>
          <input name="key" required maxLength={10} autoComplete="off" spellCheck={false} placeholder="PAY" className="mono" style={{ textTransform: "uppercase" }} />
          <small>Its tickets are named PAY-1, PAY-2 and so on. One key belongs to one project.</small>
        </label>
        <label className="field"><span>Description <small>(optional)</small></span><input name="description" maxLength={400} autoComplete="off" placeholder="What this project is for" /></label>
        <fieldset className="pick">
          <legend>Repositories</legend>
          {(repos.data ?? []).map((r) => (
            <label key={r.name} className="check"><input type="checkbox" name="repo" value={r.name} /><span>{r.name}<small>{shortUrl(r.url)}</small></span></label>
          ))}
          {repos.data && repos.data.length === 0 && <p className="faint">No repos yet: add one under Repositories first, or connect repos later.</p>}
        </fieldset>
        {form.error && <p className="error" role="alert">{form.error}</p>}
        <Submit busy={form.busy} label="Create project" />
      </form>
    </Dialog>
  );
}

function EditProject({ open, onClose, project, admin, onSaved }: DialogProps & { project: Detail; admin: boolean; onSaved: () => void }) {
  const form = useForm(onClose, async (fd) => {
    await patch(`/api/projects/${project.id}`, {
      name: String(fd.get("name")).trim(),
      description: String(fd.get("description") ?? "").trim(),
      ...(admin ? { tracker_keys: String(fd.get("key")).trim() } : {}),
    });
    onSaved();
  });
  return (
    <Dialog open={open} onClose={form.close} busy={form.busy} title="Edit project">
      <form className="form" onSubmit={form.submit} key={project.name + project.description + project.tracker_keys.join()}>
        <label className="field"><span>Name</span><input name="name" required maxLength={60} defaultValue={project.name} autoComplete="off" /></label>
        <label className="field"><span>Description</span><input name="description" maxLength={400} defaultValue={project.description} autoComplete="off" /></label>
        {admin && (
          <label className="field"><span>Ticket key</span>
            <input name="key" required maxLength={32} defaultValue={project.tracker_keys.join(", ")} autoComplete="off" spellCheck={false} className="mono" />
            <small>Several keys are separated by commas. A key with tickets cannot be taken away.</small>
          </label>
        )}
        {form.error && <p className="error" role="alert">{form.error}</p>}
        <Submit busy={form.busy} label="Save" />
      </form>
    </Dialog>
  );
}

function ChooseRepos({ open, onClose, project, all, onSaved }: DialogProps & { project: Detail; all: Repo[]; onSaved: () => void }) {
  const form = useForm(onClose, async (fd) => {
    await put(`/api/projects/${project.id}/repos`, { repos: fd.getAll("repo").map(String) });
    onSaved();
  });
  return (
    <Dialog open={open} onClose={form.close} busy={form.busy} title="Choose repositories" lede="New tickets start on the first one you tick. A repo that an unfinished ticket is working on cannot be taken away.">
      <form className="form" onSubmit={form.submit} key={project.repos.join()}>
        <fieldset className="pick">
          <legend className="sr">Repositories</legend>
          {all.map((r) => (
            <label key={r.name} className="check"><input type="checkbox" name="repo" value={r.name} defaultChecked={project.repos.includes(r.name)} /><span>{r.name}<small>{shortUrl(r.url)}</small></span></label>
          ))}
        </fieldset>
        {form.error && <p className="error" role="alert">{form.error}</p>}
        <Submit busy={form.busy} label="Save" />
      </form>
    </Dialog>
  );
}

function AddRepo({ open, onClose, onAdded }: DialogProps & { onAdded: (name: string) => void }) {
  const form = useForm(onClose, async (fd) => {
    const name = String(fd.get("name")).trim();
    await post("/api/repos", { name, url: String(fd.get("url")).trim(), default_branch: String(fd.get("branch")).trim() || "main" });
    onAdded(name);
  });
  return (
    <Dialog open={open} onClose={form.close} busy={form.busy} title="Add a repository" lede="Hooks and formatters for a repo live in factory.yaml; this adds the repo itself.">
      <form className="form" onSubmit={form.submit}>
        <label className="field"><span>Name</span><input name="name" required maxLength={60} data-autofocus autoComplete="off" placeholder="payments-api" /></label>
        <label className="field"><span>Address</span><input name="url" type="url" required autoComplete="off" spellCheck={false} placeholder="https://github.com/acme/payments-api" />
          <small>An https address. Access comes from the git host settings, never from the address.</small>
        </label>
        <label className="field"><span>Default branch</span><input name="branch" maxLength={100} defaultValue="main" autoComplete="off" spellCheck={false} /></label>
        {form.error && <p className="error" role="alert">{form.error}</p>}
        <Submit busy={form.busy} label="Add repository" />
      </form>
    </Dialog>
  );
}
