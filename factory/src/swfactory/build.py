"""Phase 2 handlers: implement → verify (→ implement with failing evidence, at most 3 loops) → report → pr →
awaiting-review. Mixed into the Orchestrator; see orchestrator.py for the loop and the Phase 1 handlers.

The Dev gets the spec, its subtasks, the repo's patterns and the relevant files (picked from the agent-ready
index), never the whole repo, and on a rework loop only the failing evidence. Every command runs in the ticket's
sandbox through the Runner; git push and the PR use host credentials, after the agents have finished.
"""

from __future__ import annotations

import contextlib
import json
import posixpath
import re
import shlex
import shutil
from collections.abc import Iterable
from fnmatch import fnmatch
from pathlib import Path
from typing import NamedTuple

from swf_records.parts import Attacked, Job

from . import alerts, catchup, clarify, db, execution_part, extras, release_part, trust
from . import artifacts as A
from . import report as reports
from . import sealed as S
from . import verify as V
from .flags import with_flag_on
from .profile import RepoProfile, load_profile_at
from .schemas import Change, Plan, QAReport, ReportSummary, SealedScenarios, SecurityReport
from .workspace import SensitivePathError, Workspace, WorkspaceError, _git, branch_for

MAX_FILE_CHARS = 12_000
MAX_CONTEXT_CHARS = 60_000
MAX_FULL_FILE_CHARS = 100_000  # a file the Dev tried to rewrite without having seen all of it
MAX_PATTERN_CHARS = 4_000
MAX_DIFF_CHARS = 30_000  # per call; Security reads a longer diff in several parts
MAX_DIFF_PARTS = 8


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]{3,}", text.lower())}


class Context(NamedTuple):
    patterns: str
    files: dict[str, str]
    partial: dict[str, str]  # path -> what is missing from it. Nothing is ever cut without being listed here.


def _clip(text: str, limit: int) -> tuple[str, str]:
    """(the text, '') when it fits, else (its start up to the last whole line, what was cut)."""
    if len(text) <= limit:
        return text, ""
    shown = text[: text.rfind("\n", 0, limit) + 1] or text[:limit]
    return shown, f"cut: only the first {len(shown):,} of {len(text):,} characters are shown"


def context_files(
    worktree: Path, plan: Plan, text: str, max_topics: int = 3, first: Iterable[str] = (), full: Iterable[str] = ()
) -> Context:
    """Patterns + the files a Dev needs: `first` (what the branch already changed, on a rework), then the plan's, then
    the agent-ready topics that best match the ticket. Files in `full` are shown whole."""
    idx = worktree / ".factory" / "index"
    full = set(full)
    partial: dict[str, str] = {}
    patterns = ""
    if (idx / "patterns.toon").exists():
        patterns, cut = _clip((idx / "patterns.toon").read_text(), MAX_PATTERN_CHARS)
        if cut:
            partial[".factory/index/patterns.toon"] = cut
    wanted: list[str] = [*full, *first, *(f for s in plan.subtasks for f in s.files)]
    if (idx / "INDEX.toon").exists():
        words = _words(text)
        scored = []
        for line in (idx / "INDEX.toon").read_text().splitlines():
            parts = line.strip().split(",")
            if len(parts) >= 5 and not line.startswith(("#", "topics", "areas", "commands")) and ":" in parts[2]:
                score = len(words & _words(" ".join(parts[:4])))
                scored.append((score, parts[-1].split(";")))
        for score, files in sorted(scored, key=lambda x: -x[0])[:max_topics]:
            if score:
                wanted += files
    files: dict[str, str] = {}
    total = 0
    for rel in dict.fromkeys(wanted):
        p = worktree / rel
        if not p.is_file():
            continue
        body = p.read_text(errors="replace")
        if total >= MAX_CONTEXT_CHARS:
            partial[rel] = f"not shown: no room left ({len(body):,} characters)"
            continue
        files[rel], cut = _clip(body, MAX_FULL_FILE_CHARS if rel in full else MAX_FILE_CHARS)
        if cut:
            partial[rel] = cut
        total += len(files[rel])
    return Context(patterns, files, partial)


def unseen_rewrites(worktree: Path, edits, ctx: Context) -> list[str]:
    """Existing files the Dev would replace whole without having been shown all of them: the part it did not see would
    be deleted without anyone noticing."""
    seen = {rel.casefold() for rel in ctx.files if rel not in ctx.partial}
    out = []
    for e in edits:
        rel = Workspace.normalize(e.path)
        if e.action == "write" and (worktree / rel).is_file() and rel.casefold() not in seen:
            out.append(rel)
    return list(dict.fromkeys(out))


def split_diff(diff: str, limit: int = MAX_DIFF_CHARS) -> list[str]:
    """The diff in parts of at most `limit` characters, broken between files where possible. A file too big for one
    part is broken at a line, and its header is repeated so each part still names the file."""
    parts: list[str] = []
    cur = ""
    for section in re.split(r"(?m)^(?=diff --git )", diff):
        header = section.split("\n@@", 1)[0][:1000] if section.startswith("diff --git ") else ""
        while len(section) > limit:
            if cur:
                parts.append(cur)
                cur = ""
            cut = section.rfind("\n", len(header) + 20, limit) + 1 or limit
            parts.append(section[:cut])
            section = f"{header}\n(continued)\n{section[cut:]}" if header else section[cut:]
        if len(cur) + len(section) > limit:
            parts.append(cur)
            cur = ""
        cur += section
    return [*parts, cur] if cur or not parts else parts


def _in_scope(path: str, scope: str) -> bool:
    try:
        rel = Workspace.normalize(path).casefold()
    except WorkspaceError:
        return False
    return rel.startswith(scope.casefold() + "/")


def _reserved(t, profile) -> dict[str, str]:
    """Folders no agent may write: the factory's view of the repo, and wherever the sealed scenarios are staged."""
    out = {".factory": "the factory's repo profile and index"}
    for d in {(t.flags.get("sealed") or {}).get("dir"), profile.sealed.dir if profile.sealed else None} - {None}:
        out[posixpath.normpath(d)] = "sealed scenarios"
    return out


class BuildHandlers:
    """Requires: self.f, self.con, self.clock, self.tracker, self.workspace, self.runner, self.githost, self.post,
    self.transition, self.agent, self.set_flags, self.ticket, self.ticket_input (from Orchestrator)."""

    # ------------------------------------------------------------------ helpers

    def repo_spec(self, t):
        return self.f.spec.repos[t.repo]

    def sensitive_globs(self, t) -> list[str]:
        """The repo profile's sensitive paths as main has them (for the Lead, before any worktree exists)."""
        import yaml

        repo = self.repo_spec(t)
        try:
            clone = self.workspace.fetched_clone(repo.url, repo.default_branch)
            data = yaml.safe_load(_git(clone, "show", f"origin/{repo.default_branch}:{repo.profile}")) or {}
            return [str(g) for g in data.get("sensitive_paths") or []]
        except Exception:  # no profile yet: nothing is sensitive, and verify still runs every check
            return []

    def ensure_workspace(self, t) -> tuple[Path, RepoProfile]:
        repo = self.repo_spec(t)
        path = self.workspace.checkout(t.key, repo.url, repo.default_branch)
        self.runner.prepare(t.key, path)
        # The profile comes from the commit the branch started from (reviewed code on the base branch), pinned for the
        # life of the ticket, never from the worktree the sandbox can write (SEC-2).
        base = t.flags.get("profile_base") or Workspace.shas(path, repo.default_branch)["base_sha"]
        profile, digest = load_profile_at(path, base, repo.profile, sandbox=self.f.spec.runner.kind == "docker")
        if t.flags.get("profile_base") != base or t.flags.get("profile_sha") != digest:
            self.set_flags(t, profile_base=base, profile_sha=digest)
            t = self.ticket(t.key)
        if profile.sealed:  # staged sealed scenarios never reach a diff, a commit or the PR
            Workspace.exclude(path, [profile.sealed.dir.rstrip("/") + "/"])
        if not t.flags.get("installed"):
            runs = V.install(self.runner, t.key, profile, self.f.spec.runner.timeout_s)
            failed = [r for r in runs if not r.result.ok]
            db.event(
                self.con,
                t.key,
                "install",
                self.clock(),
                ok=not failed,
                steps={r.name: r.result.exit_code for r in runs},
            )
            if failed:
                raise RuntimeError(f"install failed: {failed[0].name}: {failed[0].result.tail(20)}")
            self.set_flags(t, installed=True)
        return path, profile

    def run_dir(self, t) -> Path:
        d = self.f.path(self.f.spec.paths.runs) / t.key
        d.mkdir(parents=True, exist_ok=True)
        return d

    def base_files(self, t, path: Path, rels: list[str], base: str | None = None) -> dict[str, str]:
        """Files as the ticket's base commit has them (reviewed code, not what an agent has since edited)."""
        base = base or self.ticket(t.key).flags["profile_base"]  # re-read: ensure_workspace pins it after `t` loads
        out = {}
        for rel in rels:
            try:
                text, cut = _clip(_git(path, "show", f"{base}:{rel}"), MAX_FILE_CHARS)
                out[rel] = f"{text}\n({cut})" if cut else text
            except Exception:  # a profile that names a file the branch does not have: QA goes without it
                db.event(self.con, t.key, "fixture_missing", self.clock(), file=rel)
        return out

    def format_changed(self, t, path: Path, changed: list[str]) -> None:
        """Run the repo's formatters on the files this turn changed, so layout never costs a rework loop. Only those
        files are passed: a repo-wide format would rewrite paths the sensitive-path gate and edit hooks never saw.
        A formatter that fails is recorded and left to lint."""
        for pattern, cmd in self.repo_spec(t).format.items():
            files = [f for f in changed if fnmatch(f, pattern) and (path / f).is_file()]
            if not files:
                continue
            run = self.runner.run(t.key, cmd.replace("{files}", shlex.join(files)), self.f.spec.runner.timeout_s)
            db.event(self.con, t.key, "format", self.clock(), ok=run.ok, pattern=pattern, files=len(files))

    def rework(self, t, evidence: list[dict], why: str) -> None:
        """A failed loop: back to implement with only the failing evidence, or a draft PR after the limit."""
        loops = t.flags.get("rework", 0) + 1
        failed = t.flags.get("failed_checks", []) + [e["check"] for e in evidence]
        self.set_flags(t, rework=loops, evidence=evidence, failed_checks=failed)
        t = self.ticket(t.key)
        if loops >= self.bp.policies.rework["max_loops"]:
            self.set_flags(t, draft=True)
            return self.transition(self.ticket(t.key), "report", "rework_exhausted", why=f"{why}; {loops} loops")
        return self.transition(t, "implement", "verify_failed", why=f"{why} (loop {loops})")

    # ------------------------------------------------------------------ sealed scenarios (Phase 8, R6.4)

    def sealed_store(self, t) -> Path:
        return self.run_dir(t) / "sealed"

    def seal_scenarios(self, t, path: Path, profile: RepoProfile, plan: Plan, spec: dict) -> None:
        """QA writes acceptance scenarios from the approved spec and they are hashed, before the Dev's first call."""
        now = self.clock()
        if (t.flags.get("sealed") or {}).get("status") == "sealed":  # a re-spec: the old scenarios judged old criteria
            S.set_aside(self.sealed_store(t), "respec", now)
        if not profile.sealed:
            self.set_flags(t, sealed={"status": "not-configured", "spec_sha": S.spec_sha(t.spec_json), "at": now})
            db.event(self.con, t.key, "sealed", now, status="not-configured")
            return
        ctx = context_files(path, plan, f"{t.title} {t.description} {json.dumps(spec)}")
        inputs = {
            "ticket": self.ticket_input(t),
            "spec": spec,
            "patterns": ctx.patterns,
            "files": ctx.files,
            "fixtures": self.base_files(t, path, profile.fixtures()),
            "sealed_dir": profile.sealed.dir,
            "run_with": profile.sealed.command,
        }
        if ctx.partial:
            inputs["partial_files"] = ctx.partial
        untouched = not Workspace.changed_from(path, self.ticket(t.key).flags["profile_base"])
        kept, setup = self.qa_scenarios(t, profile, inputs, len(spec["criteria"]), path if untouched else None)
        if not kept or setup == "failed":
            status = "unusable" if setup == "failed" else "none"
            self.set_flags(t, sealed={"status": status, "spec_sha": S.spec_sha(t.spec_json), "at": now})
            db.event(self.con, t.key, "sealed", now, status=status)
            return
        run = {"dir": profile.sealed.dir, "command": profile.sealed.command}
        manifest = S.seal(self.sealed_store(t), kept, now, run)
        covered = sorted({f["criterion"] for f in manifest["files"]})
        self.set_flags(
            t,
            sealed={
                "status": "sealed",
                "setup": setup,
                "digest": manifest["digest"],
                "count": len(manifest["files"]),
                "criteria": covered,
                "dir": manifest["run"]["dir"],
                "spec_sha": S.spec_sha(t.spec_json),
                "at": now,
            },
        )
        db.event(
            self.con,
            t.key,
            "sealed",
            now,
            status="sealed",
            setup=setup,
            digest=manifest["digest"],
            count=len(manifest["files"]),
            criteria=covered,
        )

    def qa_scenarios(self, t, profile: RepoProfile, inputs: dict, n: int, clean: Path | None) -> tuple[list, str]:
        """QA's scenarios for criteria 1..n, and whether their setup works on the code as it is today: "ok",
        "not-checked" (QA sent no check) or "failed". A scenario that can't sign in or calls a route that does not
        exist fails whatever the Dev builds, so a broken setup goes back to QA once, with the output, and never
        becomes the Dev's problem. `clean` is a prepared checkout with no changes; None checks on a fresh main."""

        def ask(extra: dict) -> tuple[SealedScenarios, list]:
            qa: SealedScenarios = self.agent(t, "qa", "seal", {**inputs, **extra})
            return qa, [s for s in qa.scenarios if 1 <= s.criterion <= n]

        qa, kept = ask({})
        if not kept:
            return [], "none"
        if qa.setup_check is None:
            return kept, "not-checked"
        problem = self.setup_problem(t, profile, qa.setup_check, 1, clean)
        if not problem:
            return kept, "ok"
        qa, kept = ask({"setup_failure": {"output_tail": problem, "you_wrote": qa.model_dump()}})
        if not kept:
            return [], "failed"
        if qa.setup_check is None:
            problem = "QA sent no setup check with its second try."
        else:
            problem = self.setup_problem(t, profile, qa.setup_check, 2, clean)
        return kept, "failed" if problem else "ok"

    def setup_problem(self, t, profile: RepoProfile, check, attempt: int, clean: Path | None) -> str:
        """Run QA's setup check once. '' when it passes, else the end of its output (never shown to the Dev)."""
        timeout = self.f.spec.runner.timeout_s
        store = self.run_dir(t) / f"sealed-setup-{attempt}"
        shutil.rmtree(store, ignore_errors=True)  # a retried step writes it again
        run = {"dir": profile.sealed.dir, "command": profile.sealed.command}
        manifest = S.seal(store, [S.Scenario(check.name, check.content)], self.clock(), run)
        key, where = t.key, clean
        if where is None:
            repo = self.repo_spec(t)
            key = f"{t.key}-main"
            where = self.workspace.base_checkout(repo.url, repo.default_branch, name=key)
            self.runner.prepare(key, where)
        try:
            if clean is None:
                bad = [r for r in V.install(self.runner, key, profile, timeout) if not r.result.ok]
                if bad:  # the environment, not the check: retried like any other failed install
                    raise RuntimeError(f"install failed on main: {bad[0].name}: {bad[0].result.tail(20)}")
            rel = manifest["run"]["dir"]
            cmd = S.command_for(manifest["run"]["command"], rel, check.name)
            with S.Staged(where, rel, store, manifest):
                r = self.runner.run(key, cmd, timeout)
        finally:
            if clean is None:
                self.runner.release(key)
        (store / "result.json").write_text(json.dumps({"exit_code": r.exit_code, "tail": r.tail(60)}, indent=2))
        db.event(self.con, t.key, "sealed_setup", self.clock(), attempt=attempt, ok=r.ok)
        return "" if r.ok else (r.tail(60) or f"exit code {r.exit_code}, no output")

    def run_sealed(self, t, path: Path, profile: RepoProfile, loop: int) -> dict:
        """Run the sealed scenarios on the branch. Returns pass/fail per scenario and criterion, never content."""
        info = t.flags.get("sealed") or {}
        if info.get("status") != "sealed":
            return {"status": info.get("status", "not-run"), "results": []}
        store = self.sealed_store(t)
        manifest, problem = S.check(store, info["digest"])
        if manifest is None:
            db.event(self.con, t.key, "sealed_tampered", self.clock(), problem=problem)
            return {"status": "tampered", "problem": problem, "results": []}
        # Run from the snapshot taken at seal time (hashed into the digest), never from the worktree's profile.
        cmd, rel_dir = with_flag_on(t, profile, manifest["run"]["command"]), manifest["run"]["dir"]
        Workspace.exclude(path, [rel_dir + "/"])
        timeout = self.f.spec.runner.timeout_s
        results, private = [], []
        with S.Staged(path, rel_dir, store, manifest):
            if "{path}" in cmd or "{name}" in cmd:
                for f in manifest["files"]:
                    r = self.runner.run(t.key, S.command_for(cmd, rel_dir, f["name"]), timeout)
                    results.append({"name": f["name"], "criterion": f["criterion"], "ok": r.ok})
                    private.append({"name": f["name"], "exit_code": r.exit_code, "tail": r.tail(40)})
            else:
                r = self.runner.run(t.key, cmd.replace("{dir}", rel_dir), timeout)
                results = [{"name": f["name"], "criterion": f["criterion"], "ok": r.ok} for f in manifest["files"]]
                private.append({"name": "*", "exit_code": r.exit_code, "tail": r.tail(40)})
        (store / f"results-{loop + 1}.json").write_text(json.dumps(private, indent=2))  # for people only
        passed = sum(r["ok"] for r in results)
        db.event(self.con, t.key, "sealed_run", self.clock(), loop=loop + 1, passed=passed, total=len(results))
        return {"status": "ran", "passed": passed, "total": len(results), "results": results}

    @staticmethod
    def sealed_evidence(sealed: dict, spec: dict) -> list[dict]:
        """What the Dev may learn from a failed sealed scenario: which criterion, and the criterion's own words."""
        out = []
        for n in sorted({r["criterion"] for r in sealed.get("results", []) if not r["ok"]}):
            if not 1 <= n <= len(spec["criteria"]):
                out.append({"check": "sealed scenario", "output_tail": "A sealed acceptance scenario failed."})
                continue
            c = spec["criteria"][n - 1]
            out.append(
                {
                    "check": f"sealed scenario (criterion {n})",
                    "output_tail": f"A sealed acceptance scenario for criterion {n} failed. The scenario stays hidden; "
                    f"re-read the criterion and cover the cases it implies: given {c['given']}, when {c['when']}, "
                    f"then {c['then']}.",
                }
            )
        return out

    # ------------------------------------------------------------------ handlers

    def needs_sensitive(self, t, e: SensitivePathError) -> None:
        """Not a mistake of whoever builds: the plan missed a sensitive file. Back to the Lead with it, then a person
        approves."""
        db.event(self.con, t.key, "edit_rejected", self.clock(), error=str(e), sensitive=e.paths)
        self.set_flags(
            t,
            plan_feedback=f"The Dev needs to edit {', '.join(e.paths)}, which the repo profile marks sensitive. "
            "List them in the subtasks' files and set touches_sensitive.",
            needs_sensitive=e.paths,
        )
        self.transition(self.ticket(t.key), "plan", "needs_sensitive", why=str(e))

    def h_implement(self, t) -> None:
        path, profile = self.ensure_workspace(t)
        plan = Plan.model_validate_json(t.plan_json)
        spec = json.loads(t.spec_json)
        seal = t.flags.get("sealed") or {}
        if seal.get("spec_sha") != S.spec_sha(t.spec_json):  # before the Dev starts; again only if the spec changed
            self.seal_scenarios(t, path, profile, plan, spec)
            t = self.ticket(t.key)
        base = self.ticket(t.key).flags["profile_base"]
        mine = Workspace.changed_from(path, base)  # what this ticket has changed so far: empty on the first try
        ctx = context_files(
            path,
            plan,
            f"{t.title} {t.description} {json.dumps(spec)}",
            first=mine,
            full=t.flags.get("show_full") or [],
        )
        recipe = self.f.recipes.get(t.flags.get("chore") or "")
        if recipe and not recipe.agent and not t.flags.get("evidence") and not t.flags.get("recipe_applied"):
            # The chore lane: the recipe's own commands make the change (deterministic), not the Dev.
            changed = self.recipe_change(t, path, recipe)
            self.set_flags(
                t,
                recipe_applied=True,
                change_summary=f"{recipe.title} (recipe {recipe.name})",
                tests_added=[],
                changed=sorted(set(t.flags.get("changed", [])) | set(changed)),
            )
            return self.transition(self.ticket(t.key), "verify", why=f"recipe {recipe.name}: {len(changed)} files")
        builder = self.building
        reserved = _reserved(t, profile)
        if builder is None:
            blocked = execution_part.unapproved(path, base, plan, profile)
            if blocked:
                return self.needs_sensitive(t, SensitivePathError(blocked))
            return execution_part.hand_over(self, t)
        look = execution_part.Reading(path, [d for d in reserved if d != ".factory"])
        so_far, cut = _clip(Workspace.diff_from(path, base, staged=True), MAX_DIFF_CHARS) if mine else ("", "")
        chore = None
        if recipe and recipe.agent:
            chore = {k: getattr(recipe, k) for k in ("name", "title", "prompt", "paths")}
        job = Job(
            ticket=self.ticket_input(t),
            plan=self.planned(t).model_copy(update={"status": "approved"}),
            look=look,
            patterns=ctx.patterns,
            files=ctx.files,
            partial=ctx.partial,
            loop=t.flags.get("rework", 0),
            sensitive=profile.sensitive_paths,
            evidence=t.flags.get("evidence") or [],
            so_far=so_far,
            so_far_cut=cut,
            chore=chore,
        )
        change = Change.model_validate(builder.build(self.asks(t), job).model_dump())
        try:
            # Every rule (path shape, reserved folders, sensitive globs) is checked before any hook or write (SEC-2).
            Workspace.check(path, change.edits, profile.sensitive_paths, plan.touches_sensitive, reserved)
            unseen = [f for f in unseen_rewrites(path, change.edits, ctx) if f.casefold() not in look.seen]
            if unseen:
                self.set_flags(t, show_full=sorted(set(t.flags.get("show_full") or []) | set(unseen)))
                t = self.ticket(t.key)
                raise WorkspaceError(
                    f"{', '.join(unseen)}: you were not shown the whole file, so writing it whole would delete the "
                    "part you did not see. It is in `files` now: change it with `replace` or `append`, or write it "
                    "again from the full text."
                )
            self.edit_hooks(t, path, change.edits, "dev")
            changed = Workspace.apply(
                path, change.edits, profile.sensitive_paths, allow_sensitive=plan.touches_sensitive, reserved=reserved
            )
            self.format_changed(t, path, changed)
            catchup.refuse_leftovers(t, path)
        except SensitivePathError as e:
            return self.needs_sensitive(t, e)
        except WorkspaceError as e:
            db.event(self.con, t.key, "edit_rejected", self.clock(), error=str(e))
            loops = t.flags.get("rework", 0) + 1
            self.set_flags(t, rework=loops, evidence=[{"check": "apply edits", "output_tail": str(e)}])
            if loops >= self.bp.policies.rework["max_loops"]:
                self.post(
                    t,
                    f"escalated:apply:{loops}",
                    f"Escalated: the Dev's edits could not be applied {loops} times ({e}).",
                    mention=False,
                )
                self.transition(self.ticket(t.key), "escalated", why=str(e))
            return None
        self.set_flags(
            t,
            change_summary=change.summary,
            tests_added=change.tests_added,
            changed=sorted(set(t.flags.get("changed", [])) | set(changed)),
            evidence=None,
            show_full=None,
        )
        self.transition(self.ticket(t.key), "verify", why=f"{len(changed)} files changed")

    def h_verify(self, t) -> None:
        path, profile = self.ensure_workspace(t)
        timeout = self.f.spec.runner.timeout_s
        spec = json.loads(t.spec_json)
        base = self.ticket(t.key).flags["profile_base"]
        diff, changed, since_base = Workspace.snapshot(path, base)
        if t.flags.get("catch_up"):  # main was merged in and is not committed yet: judge the ticket's whole change
            diff, changed = since_base, Workspace.changed_from(path, base)
        (self.run_dir(t) / "diff.patch").write_text(diff)  # what the scorers read (Redundant Tests, Scope Creep)
        (self.run_dir(t) / "changes.patch").write_text(since_base)  # what people read
        out = V.VerifyOutcome()

        if self.f.spec.verify.e2e and profile.commands.e2e:
            e2e: Change = self.agent(
                t, "e2e", "verify", {"ticket": self.ticket_input(t), "spec": spec, "diff": diff[:MAX_DIFF_CHARS]}
            )
            e2e_edits = [e for e in e2e.edits if _in_scope(e.path, "e2e")]  # judged on the normalised path (SEC-2)
            if e2e_edits:
                try:
                    self.edit_hooks(t, path, e2e_edits, "e2e")
                    Workspace.apply(
                        path,
                        e2e_edits,
                        profile.sensitive_paths,
                        allow_sensitive=False,
                        reserved=_reserved(t, profile),
                        scope="e2e",
                    )
                except WorkspaceError as e:  # the E2E specs are extra evidence; a rejected edit drops them
                    db.event(self.con, t.key, "edit_rejected", self.clock(), agent="e2e", error=str(e))
        out.suites = V.run_suites(self.runner, t.key, profile, timeout)
        if self.f.spec.verify.e2e and profile.commands.e2e:
            out.e2e = self.runner.run(t.key, with_flag_on(t, profile, profile.commands.e2e), timeout)
        if self.f.spec.verify.perf and profile.commands.perf:
            out.perf = self.perf_vs_main(t, path, profile)
        loop = t.flags.get("rework", 0)
        sealed = self.run_sealed(t, path, profile, loop)

        suites = [
            {"name": s.name, "ok": s.result.ok, "seconds": s.result.duration_s, "tail": s.result.tail(15)}
            for s in out.suites
        ]
        if out.e2e is not None:
            suites.append({"name": "e2e", "ok": out.e2e.ok, "seconds": out.e2e.duration_s, "tail": out.e2e.tail(15)})
        qa: QAReport = self.agent(
            t, "qa", "verify", {"criteria": spec["criteria"], "suites": suites, "changed_files": changed}
        )
        sec, unreviewed = self.security_review(t, diff, changed)
        attacked = self.security_check(t, path, loop, changed)
        more = extras.checks(self, t, extras.VerifyContext(path, profile, changed, diff, loop))
        summary = {
            "suites": [{k: s[k] for k in ("name", "ok", "seconds")} for s in suites],
            "criteria": [c.model_dump() for c in qa.criteria],
            "missing_tests": qa.missing_tests,
            "perf": out.perf.__dict__ if out.perf else None,
            "security": {**sec.model_dump(), **({"unreviewed_chars": unreviewed} if unreviewed else {})},
            "changed_files": changed,
            **({"security_checks": attacked.summary} if attacked.summary else {}),
            "sealed": {k: sealed[k] for k in ("status", "passed", "total", "results", "problem") if k in sealed},
            **({"extra_checks": [c.summary() for c in more]} if more else {}),
        }
        (self.run_dir(t) / f"verify-{loop + 1}.json").write_text(json.dumps(summary, indent=2, default=str))
        self.set_flags(t, verify=summary)

        if out.perf is not None and out.perf.infra:
            # Not the Dev's fault: escalate now instead of spending rework loops on it.
            db.event(self.con, t.key, "infra_error", self.clock(), check="perf", note=out.perf.note[-500:])
            self.post(
                t,
                f"escalated:infra:{loop + 1}",
                "Escalated: the perf check could not run in the sandbox "
                "(an environment problem, not the change). An operator can fix it and resume.",
                mention=False,
            )
            return self.transition(self.ticket(t.key), "escalated", why="perf infrastructure error")
        if sealed["status"] == "tampered":
            # Keep the evidence, then clear the seal: after a person resumes, QA seals afresh before the Dev.
            S.set_aside(self.sealed_store(t), "tampered", self.clock())
            self.set_flags(t, sealed=None)
            self.post(
                t,
                f"escalated:sealed:{loop + 1}",
                f"Escalated: the sealed acceptance scenarios failed their integrity check ({sealed['problem']}). "
                "A person needs to look before this ticket goes on.",
                mention=False,
            )
            return self.transition(self.ticket(t.key), "escalated", why="sealed scenarios tampered")
        evidence = out.failing_evidence()
        evidence += attacked.evidence
        if attacked.unsure and not evidence and changed:
            # The change is otherwise fine and nobody can say whether the flaw is gone: a person decides, not a guess.
            self.post(
                t,
                f"escalated:security:{loop + 1}",
                "Escalated: the stored security checks could not run on this change (an environment problem, or main "
                "does not support them either). An operator can fix it and resume.",
                mention=False,
            )
            return self.transition(self.ticket(t.key), "escalated", why="security checks could not run")
        evidence += self.sealed_evidence(sealed, spec)
        evidence += [
            {"check": f"criterion {c.index}", "output_tail": c.evidence} for c in qa.criteria if c.status == "fail"
        ]
        evidence += [
            {"check": f"security ({f.severity})", "output_tail": f"{f.file}: {f.issue}. Fix: {f.fix}"}
            for f in sec.findings
            if f.severity in ("critical", "high")
        ]
        evidence += [e for c in more for e in c.evidence]
        if not changed:
            evidence.append({"check": "diff", "output_tail": "No files changed on the branch."})
        if evidence:
            return self.rework(self.ticket(t.key), evidence, why=f"{len(evidence)} failing checks")
        holds = [c for c in more if c.hold and c.hold not in t.flags.get("accepted_holds", [])]
        if holds:  # everything the Dev can fix is fixed; what is left is a person's decision
            for c in holds:
                self.post(t, f"escalated:check:{c.name}:{loop + 1}", f"Escalated: {c.hold}", mention=False)
            self.set_flags(self.ticket(t.key), check_holds=[c.hold for c in holds])
            return self.transition(self.ticket(t.key), "escalated", why=f"{holds[0].name}: a person must decide")
        self.transition(self.ticket(t.key), "report", "verify_passed", why="all checks passed")

    # ------------------------------------------------------------------ the security part (security_part.py)

    def security_tick(self) -> None:
        p = self.security
        if p is None:
            return
        try:
            p.tick()
        except Exception as e:  # noqa: BLE001 - upkeep only: the tickets go on, and the event says so
            db.event(self.con, None, "security_error", self.clock(), error=f"{type(e).__name__}: {e}"[:500])

    def security_check(self, t, path: Path, loop: int, changed: list[str]) -> Attacked:
        """Attack the change. No part, or one that breaks, is said in the report and is never a pass."""
        if self.security is None:
            return Attacked(summary={"error": "this factory has no security part"})
        out = self.run_dir(t) / "security" / f"verify-{loop + 1}"
        try:
            return self.security.check(t.key, t.repo, path, out, changed)
        except Exception as e:  # noqa: BLE001 - somebody else's code may be behind it
            db.event(self.con, t.key, "security_error", self.clock(), error=f"{type(e).__name__}: {e}"[:500])
            return Attacked(summary={"error": "the security part failed"}, unsure=True)

    def security_close(self, t) -> bool:
        """After the merge: is the flaw this ticket was filed for gone from main? True when nothing holds the ticket
        open. One that can't be tried leaves it open, and it is tried again later."""
        if self.security is None:
            return True  # a person accepted the change without a proof (security_part.nobody_looked)
        try:
            outcome = self.security.close(t.key, t.repo)
        except Exception as e:  # noqa: BLE001 - recorded; monitor tries again
            db.event(self.con, t.key, "security_close_error", self.clock(), error=f"{type(e).__name__}: {e}"[:500])
            return False
        if outcome == "reproduced":
            self.post(t, "security:still-open", "The flaw this ticket reports still works on main after the merge.")
        return outcome in ("none", "fixed")

    def security_merged(self, t) -> None:
        checks = (t.flags.get("verify") or {}).get("security_checks") or {}
        routes = checks.get("changed_routes", 0) + checks.get("changed_not_tried", 0)
        try:
            if self.security is not None:
                self.security.merged(t.key, t.repo, (t.flags.get("verify") or {}).get("changed_files", []), routes)
        except Exception as e:  # noqa: BLE001 - it only decides whether to scan sooner
            db.event(self.con, t.key, "security_error", self.clock(), error=f"{type(e).__name__}: {e}"[:500])

    def security_review(self, t, diff: str, changed: list[str]) -> tuple[SecurityReport, int]:
        """Security reads the whole diff, in parts when it is long, and the findings are put together. Returns the
        report and how many characters nobody read (over MAX_DIFF_PARTS parts), which the PR report states."""
        parts = split_diff(diff)
        read = parts[:MAX_DIFF_PARTS]
        abuse = json.loads(t.spec_json or "{}").get("abuse_cases")
        reports_ = []
        for i, part in enumerate(read, 1):
            inputs = {"diff": part, "changed_files": changed}
            if abuse:
                inputs["abuse_cases"] = abuse
            if len(parts) > 1:
                inputs["part"] = f"{i} of {len(parts)}"
            reports_.append(self.agent(t, "security", "verify", inputs))
        unreviewed = sum(len(p) for p in parts[MAX_DIFF_PARTS:])
        if unreviewed:
            db.event(self.con, t.key, "diff_not_fully_reviewed", self.clock(), chars=unreviewed)
        verdict = "fail" if any(r.verdict == "fail" for r in reports_) else "pass"
        findings = [f for r in reports_ for f in r.findings]  # all of them: the schema's limit is per model reply
        return SecurityReport.model_construct(verdict=verdict, findings=findings), unreviewed

    def perf_vs_main(self, t, path: Path, profile: RepoProfile) -> V.PerfResult:
        """Serialised across workers (SCL-1): two perf runs at once on one machine would each look slower and fail
        the 10% limit for no reason."""
        import time as _time

        me = f"{getattr(self, 'owner', 'runner')}:{t.key}"
        while db.acquire_lease(self.con, "perf", me, self.clock(), ttl=self.f.spec.runner.timeout_s * 4):
            _time.sleep(2)
            if hasattr(self, "alive"):
                self.alive()
        try:
            return self._perf_vs_main(t, path, profile)
        finally:
            db.release_lease(self.con, "perf", me)

    def _perf_vs_main(self, t, path: Path, profile: RepoProfile) -> V.PerfResult:
        """p95 on the branch vs main. A run that looks worse is measured once more on both sides and the best of each
        is kept (a short Locust run on a shared machine is noisy); it fails only if the branch is still worse."""
        repo = self.repo_spec(t)
        timeout = self.f.spec.runner.timeout_s

        def measure(key: str, where: Path):
            run = self.runner.run(key, profile.commands.perf, timeout)
            res = where / profile.perf_results
            return (V.p95_from_locust(res.read_text()) if run.ok and res.exists() else None), run

        branch, branch_run = measure(t.key, path)
        main_key = f"{t.key}-main"
        main_path = self.workspace.base_checkout(repo.url, repo.default_branch, name=main_key)
        self.runner.prepare(main_key, main_path)
        try:
            for step in V.install(self.runner, main_key, profile, timeout):
                if not step.result.ok:
                    return V.PerfResult(
                        branch, None, ok=False, infra=True, note=f"main install failed: {step.result.tail(10)}"
                    )
            main, main_run = measure(main_key, main_path)
            res = V.compare_perf(branch, main)
            if not res.ok and branch is not None and main is not None:
                b2, _ = measure(t.key, path)
                m2, _ = measure(main_key, main_path)
                branch = min(x for x in (branch, b2) if x is not None)
                main = min(x for x in (main, m2) if x is not None)
                res = V.compare_perf(branch, main)
                res.note += " (best of 2 runs each)"
        finally:
            self.runner.release(main_key)
        if main is None:
            res.infra = True
            res.note = f"perf could not be measured on main, so the environment is at fault: {main_run.tail(10)}"
        elif branch is None and not branch_run.ok:
            res.note = f"perf run failed on the branch: {branch_run.tail(10)}"
        return res

    def h_report(self, t) -> None:
        spec, plan = json.loads(t.spec_json), json.loads(t.plan_json)
        verify = t.flags.get("verify", {})
        lead: ReportSummary = self.agent(
            t,
            "lead",
            "report",
            {
                "ticket": self.ticket_input(t),
                "spec": spec,
                "plan": plan,
                "verify": verify,
                "change_summary": t.flags.get("change_summary", ""),
                "rework_loops": t.flags.get("rework", 0),
            },
        )
        md, data = reports.build(
            self.con,
            {"key": t.key, "title": t.title},
            spec,
            plan,
            verify,
            lead.model_dump(),
            pr_draft=bool(t.flags.get("draft")),
            rework_loops=t.flags.get("rework", 0),
        )
        d = self.run_dir(t)
        (d / "report.md").write_text(md)
        A.save(self.con, t.key, "report", md, self.clock())
        (d / "report.json").write_text(json.dumps(data, indent=2))
        self.set_flags(t, report_summary=lead.summary)
        self.transition(self.ticket(t.key), "pr", why="report written")

    def h_pr(self, t) -> None:
        path, _ = self.ensure_workspace(t)
        repo = self.repo_spec(t)
        draft = bool(t.flags.get("draft"))
        try:
            catchup.refuse_leftovers(t, path)
        except WorkspaceError as e:  # the Dev gave up on a conflict: the pull request stays as the reviewer saw it
            self.post(t, f"escalated:conflict:{t.flags.get('catch_ups', 0)}", f"Escalated: {e}", mention=False)
            return self.transition(self.ticket(t.key), "escalated", why="unresolved merge conflict")
        sha = Workspace.commit(
            path,
            f"[{t.key}] {t.title}\n\n{t.flags.get('change_summary', '')}{catchup.commit_note(t)}"
            "\n\nBuilt by the Software Factory.",
        )
        if t.flags.get("catch_up"):
            self.set_flags(t, catch_up=None)
            t = self.ticket(t.key)
        if sha is None and not t.flags.get("pr"):
            self.post(t, "escalated:empty", "Escalated: there is nothing to commit for this ticket.", mention=False)
            return self.transition(t, "escalated", why="empty change at PR time")
        branch = Workspace.push(path, t.key)
        body = (self.run_dir(t) / "report.md").read_text()
        closing_line = getattr(self.tracker, "closing_line", None)  # GitHub Issues: the merge closes the issue
        closing = closing_line(t.key) if closing_line else ""
        if closing:
            body = f"{body.rstrip()}\n\n{closing}\n"
        pr = self.githost.open_pr(repo.url, branch, repo.default_branch, f"[{t.key}] {t.title}", body, draft)
        self.set_flags(
            t,
            pr={
                "number": pr.number,
                "url": pr.url,
                "branch": branch_for(t.key),
                **Workspace.shas(path, repo.default_branch),
            },
        )
        lines = "\n".join(t.flags.get("report_summary", []))
        self.post(
            self.ticket(t.key),
            f"pr:{pr.number}:{sha or 'same'}",
            f"{'Draft pull request' if draft else 'Pull request'}: {pr.url}\n{lines}",
        )
        self.runner.release(t.key)
        req = t.flags.get("fix_request")
        if req and not req.get("replied") and sha:
            self.githost.comment(
                repo.url,
                pr.number,
                f"Fixed in {sha[:8]}: {t.flags.get('change_summary', '')}"
                f"\n\n(Requested with /factory fix this; verified before pushing.)",
            )
            self.set_flags(self.ticket(t.key), fix_request={**req, "replied": sha})
        self.transition(self.ticket(t.key), "awaiting-review", why=f"PR #{pr.number}{' (draft)' if draft else ''}")
        self.score_safely(self.ticket(t.key))  # online evals on the finished build (Fig 7)
        if self.notify and not draft:
            self.notify(f"Factory: {t.key} PR ready", f"{t.title} · {pr.url}", kind=alerts.PR, ticket=t.key)
        if draft:
            self.transition(self.ticket(t.key), "escalated", why="verification failed after the rework limit")

    FIX_TRIGGER = re.compile(r"^\s*/factory\s+fix\s+this\b[:.,]?\s*", re.I)

    def fix_requests(self, t, number: int):
        """R6.9: `/factory fix this` in the PR's thread (or on a review line) sends the comment back through
        implement -> verify, and the fix is pushed to the same PR. (Not `@factory`: that is a real GitHub account.)"""
        seen = set(t.flags.get("fix_seen", []))
        try:
            thread = self.githost.thread(self.repo_spec(t).url, number)
        except Exception as e:  # the thread is extra; reading it must not hold the review
            db.event(self.con, t.key, "thread_error", self.clock(), error=str(e)[:300])
            return None
        asks = [c for c in thread if str(c["id"]) not in seen and self.FIX_TRIGGER.match(c.get("body") or "")]
        new, ignored = [], []
        for c in asks:  # the comment becomes the Dev's instructions: only the creator or a writer may ask
            who = c.get("author") or ""
            as_creator = self.f.spec.identities.get(who) == t.creator  # matched only through this map
            ok = as_creator or (who and self.githost.can_write(self.repo_spec(t).url, who))
            (new if ok else ignored).append(c)
        if ignored:
            db.event(
                self.con,
                t.key,
                "fix_request_ignored",
                self.clock(),
                authors=sorted({c.get("author") or "?" for c in ignored}),
            )
            self.set_flags(t, fix_seen=sorted(seen | {str(c["id"]) for c in ignored}))
            t = self.ticket(t.key)
            seen = set(t.flags.get("fix_seen", []))
        if not new:
            return None
        ev = []
        for c in new:
            where = f" at {c['path']}:{c.get('line') or '?'}" if c.get("path") else ""
            ask = self.FIX_TRIGGER.sub("", c["body"]).strip() or "Fix what this comment points at."
            ev.append(
                {
                    "check": f"/factory fix this{where} (by {c.get('author', '?')})",
                    "output_tail": ask + (f"\n\nCode:\n{c['diff_hunk'][-1500:]}" if c.get("diff_hunk") else ""),
                }
            )
        self.set_flags(
            t,
            fix_seen=sorted(seen | {str(c["id"]) for c in new}),
            evidence=ev,
            fix_request={"ids": [str(c["id"]) for c in new], "at": self.clock()},
            review_rounds=t.flags.get("review_rounds", 0) + 1,
            recipe_applied=True,
        )
        db.event(self.con, t.key, "fix_requested", self.clock(), comments=len(new))
        return self.transition(self.ticket(t.key), "implement", "changes_requested", why="/factory fix this")

    def h_awaiting_review(self, t) -> None:
        pr = t.flags.get("pr")
        if not pr:
            return None
        st = self.githost.status(self.repo_spec(t).url, pr["number"])
        if (st.review_decision in ("APPROVED", "CHANGES_REQUESTED") or st.state == "MERGED") and not t.flags.get(
            "first_review_at"
        ):
            self.set_flags(t, first_review_at=self.clock())
            t = self.ticket(t.key)
        fix = self.fix_requests(t, pr["number"])
        if fix and st.state == "OPEN":
            return fix
        if st.state == "CLOSED" and not t.flags.get("pr_closed"):  # closed without merging: a person said no
            self.set_flags(t, pr_closed=self.clock())
            db.event(self.con, t.key, "pr_closed", self.clock(), pr=pr["number"])
            return None
        if st.state == "MERGED":
            try:  # the exact commit the person merged: the release lane deploys this, not whatever main is later
                merge_sha = (self.githost.pr_shas(self.repo_spec(t).url, pr["number"]) or {}).get("merge_sha")
            except Exception:  # noqa: BLE001 - a host that can't say falls back to main at deploy time
                merge_sha = None
            self.set_flags(t, merged_at=self.clock(), merge_sha=merge_sha)
            return self.transition(self.ticket(t.key), "merged", "merged", why=f"PR #{pr['number']} merged")
        if st.review_decision == "CHANGES_REQUESTED":
            seen = t.flags.get("review_seen", 0)
            if len(st.review_comments) > seen or not st.review_comments:
                ev = [{"check": "review", "output_tail": c} for c in st.review_comments[seen:]] or [
                    {"check": "review", "output_tail": "The reviewer requested changes."}
                ]
                self.set_flags(
                    t,
                    review_seen=len(st.review_comments),
                    evidence=ev,
                    review_rounds=t.flags.get("review_rounds", 0) + 1,
                    review_comments=t.flags.get("review_comments", []) + st.review_comments[seen:],
                )
                # Review rework traced to a wrong assumption steps the clarification profile down (R5.3).
                self.note_corrections(
                    self.ticket(t.key),
                    "\n".join(st.review_comments[seen:]),
                    "review rework traced to an assumption",
                    flag="assumptions_review_traced",
                )
                if t.flags.get("plan_trusted") and not t.flags.get("trust_demoted_for_review"):
                    # The plan skipped a person on earned trust and the reviewer still asked for rework (LRN-3).
                    trust.demote(
                        self.con,
                        t.creator,
                        t.repo,
                        f"review asked for rework on a plan approved by {t.flags['plan_trusted']}",
                        self.clock(),
                        self.f.spec.trust,
                    )
                    self.set_flags(self.ticket(t.key), trust_demoted_for_review=True)
                return self.transition(self.ticket(t.key), "implement", "changes_requested", why="review changes")
        if st.state == "OPEN":
            return catchup.keep_current(self, self.ticket(t.key), approved=st.review_decision == "APPROVED")
        return None

    # ------------------------------------------------------------------ after the merge (Phase 3)

    def h_merged(self, t) -> None:
        """Score the finished run (now with the human feedback), run the Lead's retro, then watch for reverts."""
        if not t.flags.get("scored_merged"):
            self.score_safely(t)
            self.set_flags(t, scored_merged=True)
        if not t.flags.get("security_closed"):
            self.set_flags(t, security_closed=self.security_close(t))
            self.security_merged(t)
            t = self.ticket(t.key)
        if not t.flags.get("retro_done"):
            try:
                self.retro(self.ticket(t.key))
            except Exception as e:  # a failed retro is recorded; it must not hold the ticket
                db.event(self.con, t.key, "retro_error", self.clock(), error=f"{type(e).__name__}: {e}")
            self.set_flags(self.ticket(t.key), retro_done=True)
        with contextlib.suppress(Exception):  # cleanup only; a stuck worktree must not hold the ticket
            self.workspace.remove(t.key, self.repo_spec(t).url)
        if release_part.on(self.f):
            return self.transition(self.ticket(t.key), "deploy", "release_lane", why="to staging through the canary")
        self.transition(
            self.ticket(t.key), "monitor", "no_release_lane", why="the release lane is off: watching for reverts"
        )

    def h_monitor(self, t) -> None:
        """14 days after merge: a revert or a linked bug ticket is recorded, feeds the revert rate and the retro."""
        spec = self.f.spec.monitor
        fl = t.flags
        now = self.clock()
        since = fl.get("merged_at") or t.state_since
        if now - fl.get("monitor_checked_at", 0) >= spec.check_every_h * 3600:
            self.set_flags(t, monitor_checked_at=now)
            pr = fl.get("pr") or {}
            rev = self.githost.find_revert(self.repo_spec(t).url, pr.get("number"), f"[{t.key}]") if pr else None
            if rev:
                return self.reverted(self.ticket(t.key), rev)
            finder = getattr(self.tracker, "linked_bugs", None)
            bugs = finder(t.key, since) if finder else []
            known = set(fl.get("linked_bugs", []))
            new = [b.key for b in bugs if b.key not in known]
            if new:
                self.set_flags(self.ticket(t.key), linked_bugs=sorted(known | set(new)))
                db.event(self.con, t.key, "linked_bug", now, bugs=new)
            if not self.ticket(t.key).flags.get("security_closed", True):
                self.set_flags(self.ticket(t.key), security_closed=self.security_close(self.ticket(t.key)))
        if now - since >= spec.days * 86400:
            if not self.ticket(t.key).flags.get("security_closed", True):
                self.post(
                    self.ticket(t.key),
                    "security:held-open",
                    "Held open: the flaw this ticket reports has not been shown to be gone from main.",
                )
                return None
            return self.transition(
                self.ticket(t.key), "done", "window_passed", why=f"{spec.days:g} days after merge, no revert"
            )
        return None

    def reverted(self, t, rev: dict) -> None:
        what = f"{rev.get('title', 'a revert')} ({rev.get('url', '')})"
        self.set_flags(t, reverted=what)
        now = self.clock()
        db.event(self.con, t.key, "reverted", now, revert=rev)
        trust.demote(self.con, t.creator, t.repo, f"{t.key} reverted within 14 days", now, self.f.spec.trust)
        if t.work_type:
            clarify.step_down(
                self.con, t.creator, t.repo, t.work_type, f"{t.key} reverted", now, self.f.spec.clarification
            )
        note = f"Reverted after merge: {rev.get('url', '')}. Recorded for the retro."
        self.post(self.ticket(t.key), "reverted", note)
        self.score_safely(self.ticket(t.key), only=["human_feedback"])
        try:
            self.retro(self.ticket(t.key), reverted=what)
        except Exception as e:
            db.event(self.con, t.key, "retro_error", now, error=f"{type(e).__name__}: {e}")
        self.transition(self.ticket(t.key), "done", "reverted", why=what)
