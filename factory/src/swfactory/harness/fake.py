"""FakeHarness: a scripted, deterministic stand-in for a model. No network, no spend. It derives plausible outputs
from the ticket text so the whole pipeline runs end to end, and reports usage priced at the real model rates from
token estimates (about 4 characters per token), so budgets, telemetry and reports behave as they will live.

Tests (and demo seeds) can override any call with a script: {(role, stage): [output_dict, ...]} consumed in order,
or a callable (call) -> output_dict. A scripts folder (factory.yaml harness.fake_scripts) holds YAML files named
after a ticket's title slug ({role: {stage: [output, ...]}}), so a known demo ticket gets real code edits; the
fake model can't write code on its own, so by default Dev returns no edits and verification shows it.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

import yaml

from ..config import AgentSpec, ModelSpec
from .base import AgentCall, RawResult, Usage, price

Script = dict[tuple[str, str], list[dict] | Callable[[AgentCall], dict]]


def _tok(text: str) -> int:
    return max(1, len(text) // 4)


def _has(text: str, *words: str) -> bool:
    return any(re.search(rf"\b{re.escape(w)}", text, re.I) for w in words)


class FakeHarness:
    name = "fake"

    def __init__(self, script: Script | None = None, scripts_dir: str | Path | None = None):
        self.script = dict(script or {})
        self.scripts_dir = Path(scripts_dir) if scripts_dir else None
        self.calls: list[AgentCall] = []
        self._used: dict[tuple[str, str, str], int] = {}

    @staticmethod
    def slug(title: str) -> str:
        return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:60]

    def _from_dir(self, call: AgentCall) -> dict | None:
        if not self.scripts_dir:
            return None
        slug = self.slug(call.inputs.get("ticket", {}).get("title", ""))
        path = self.scripts_dir / f"{slug}.yaml"
        if not slug or not path.exists():
            return None
        outputs = (yaml.safe_load(path.read_text()) or {}).get(call.role, {}).get(call.stage) or []
        key = (slug, call.role, call.stage)
        i = self._used.get(key, 0)
        if i >= len(outputs):
            return None
        self._used[key] = i + 1
        return outputs[i]

    def run(self, call: AgentCall, agent: AgentSpec, model: ModelSpec, system_prompt: str) -> RawResult:
        self.calls.append(call)
        scripted = self.script.get((call.role, call.stage))
        if callable(scripted):
            output = scripted(call)
        elif scripted:
            output = scripted.pop(0)
        else:
            output = self._from_dir(call)
            if output is None:
                output = getattr(self, f"_{call.role}_{call.stage}".replace("-", "_"))(call.inputs)
        prompt_in = json.dumps(call.inputs, default=str)
        out_text = json.dumps(output)
        cached = _tok(system_prompt) if call.attempt > 1 else 0
        usage = Usage(
            model=model.id,
            tokens_in=_tok(system_prompt) + _tok(prompt_in) - cached,
            tokens_out=_tok(out_text) + 60,
            tokens_cached=cached,
            duration_s=round(0.4 + len(out_text) / 4000, 2),
        )
        usage.cost_usd = price(model, usage.tokens_in, usage.tokens_out, usage.tokens_cached)
        transcript = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt_in},
            {"role": "assistant", "content": out_text},
        ]
        return RawResult(output=output, usage=usage, transcript=transcript)

    # ---------------- default behaviour, derived from the ticket ----------------

    @staticmethod
    def _text(inputs: dict) -> str:
        t = inputs.get("ticket", {})
        return f"{t.get('title', '')}\n{t.get('description', '')}"

    def _pm_clarify(self, inputs: dict) -> dict:
        text = self._text(inputs)
        pending = inputs.get("unanswered")  # follow-up round: re-ask only what is still open
        if pending:
            return {"questions": pending, "notes": "follow-up on unanswered questions"}
        qs = []
        if not _has(text, "given", "acceptance", "should show", "expected"):
            qs.append(
                {
                    "text": "What should the user see when this works as intended?",
                    "predicted": "the updated list with the change applied",
                    "confidence": 0.55,
                }
            )
        if _has(text, "filter", "search", "sort"):
            qs.append(
                {
                    "text": "Which fields should be available to filter or sort by?",
                    "predicted": "status and priority",
                    "confidence": 0.6,
                }
            )
        if _has(text, "export", "csv", "download"):
            qs.append(
                {
                    "text": "Which columns should the export include, and in what order?",
                    "predicted": "title, status, priority, due date",
                    "confidence": 0.5,
                }
            )
        if _has(text, "remind", "notify", "email", "notification"):
            qs.append(
                {
                    "text": "Who should receive the notification, and when?",
                    "predicted": "the assignee, the day before the due date",
                    "confidence": 0.5,
                }
            )
        if _has(text, "delete", "remove", "archive"):
            qs.append(
                {
                    "text": "Should removed items be recoverable, and for how long?",
                    "predicted": "no, deletion is permanent",
                    "confidence": 0.4,
                }
            )
        qs.append(
            {
                "text": "Which users should be able to use this?",
                "predicted": "members of the project",
                "confidence": 0.7,
            }
        )
        return {"questions": qs[:4], "notes": ""}

    def _tpm_clarify(self, inputs: dict) -> dict:
        text = self._text(inputs)
        if _has(text, "migrat", "schema", "column", "database"):
            work = "data/migration"
        elif _has(text, "bug", "fix", "error", "broken", "crash", "wrong"):
            work = "bug fix"
        elif _has(text, "refactor", "clean up", "restructure"):
            work = "refactor"
        elif _has(text, "endpoint", "api", "webhook"):
            work = "API change"
        elif _has(text, "button", "page", "screen", "layout", "ui", "style"):
            work = "UI change"
        elif _has(text, "deploy", "ci", "docker", "pipeline"):
            work = "infra"
        else:
            work = "small feature"
        big = _has(text, "rewrite", "entire", "whole app", "all pages", "redesign everything", "new service")
        size = "XL" if big else ("M" if len(text) > 400 or work in ("data/migration", "API change") else "S")
        questions = []
        if work == "data/migration":
            questions.append(
                {
                    "text": "Should existing rows be backfilled, and with which value?",
                    "predicted": "yes, with a sensible default",
                    "confidence": 0.45,
                }
            )
        return {
            "questions": questions,
            "work_type": work,
            "size": size,
            "oversized": size == "XL",
            "reason": "touches most of the app; split it into smaller tickets" if size == "XL" else "",
            "sensitive": _has(text, "auth", "login", "password", "permission", "payment", "delete"),
        }

    def _pm_spec(self, inputs: dict) -> dict:
        t = inputs.get("ticket", {})
        answers = inputs.get("answers", [])
        criteria = [
            {
                "given": "a signed-in project member",
                "when": f"they use: {t.get('title', 'the feature')}",
                "then": "the change works as described in the ticket",
            }
        ]
        for a in answers:
            if a.get("answer"):
                criteria.append(
                    {
                        "given": "the feature is available",
                        "when": f"it comes to: {a['question'].rstrip('?').lower()}",
                        "then": a["answer"],
                    }
                )
        assumptions = [
            f"{a['question'].rstrip('?')}: {a['predicted']}" + (f" (from {a['source']})" if a.get("source") else "")
            for a in inputs.get("unanswered_assumed", [])
        ]
        feedback = inputs.get("feedback")
        if feedback:
            criteria.append({"given": "the creator's feedback", "when": "the spec is revised", "then": feedback[:150]})
        return {
            "summary": t.get("title", "")[:200],
            "criteria": criteria[:6],
            "assumptions": assumptions[:5],
            "out_of_scope": [],
        }

    def _lead_plan(self, inputs: dict) -> dict:
        spec = inputs.get("spec", {})
        n = len(spec.get("criteria", [])) or 1
        text = self._text(inputs)
        subtasks = [
            {
                "id": "S1",
                "title": "Write failing tests for the acceptance criteria",
                "owner": "dev",
                "files": [],
                "criteria": list(range(1, n + 1)),
            },
            {
                "id": "S2",
                "title": "Implement the change following the repo patterns",
                "owner": "dev",
                "files": [],
                "criteria": list(range(1, n + 1)),
            },
            {
                "id": "S3",
                "title": "Verify each criterion and add missing tests",
                "owner": "qa",
                "files": [],
                "criteria": list(range(1, n + 1)),
            },
            {
                "id": "S4",
                "title": "Playwright spec for the main flow, with video",
                "owner": "e2e",
                "files": [],
                "criteria": [1],
            },
        ]
        feedback = inputs.get("feedback")
        if feedback:
            subtasks.append(
                {
                    "id": "S5",
                    "title": f"Address plan feedback: {feedback[:100]}",
                    "owner": "dev",
                    "files": [],
                    "criteria": [],
                }
            )
        return {
            "subtasks": subtasks,
            "size": inputs.get("size") or "S",
            "touches_sensitive": _has(text, "auth", "login", "password", "permission", "payment"),
            "touches_schema": _has(text, "migrat", "schema", "column"),
            "pattern_breaks": [],
            "risks": [],
        }

    # ---------------- Phase 2 roles ----------------

    def _dev_implement(self, inputs: dict) -> dict:
        return {
            "edits": [],
            "tests_added": [],
            "summary": "The scripted model has no edits for this ticket (no fake_scripts entry).",
            "self_review": "",
        }

    def _e2e_verify(self, inputs: dict) -> dict:
        return {"edits": [], "tests_added": [], "summary": "Existing specs cover the change.", "self_review": ""}

    def _qa_seal(self, inputs: dict) -> dict:
        # The fake model can't write tests for an arbitrary repo: demo scripts (fixtures/fake) supply real ones.
        return {"scenarios": []}

    def _qa_verify(self, inputs: dict) -> dict:
        suites = inputs.get("suites", [])
        all_ok = bool(suites) and all(s["ok"] for s in suites)
        failed = [s["name"] for s in suites if not s["ok"]]
        changed = inputs.get("changed_files", [])
        tests_changed = [f for f in changed if "test" in f.lower()]
        out = []
        for i, _ in enumerate(inputs.get("criteria", []), 1):
            if not all_ok:
                out.append({"index": i, "status": "fail", "evidence": "failing: " + ", ".join(failed)})
            elif not changed:
                out.append({"index": i, "status": "untested", "evidence": "no change was made on the branch"})
            elif tests_changed:
                out.append({"index": i, "status": "pass", "evidence": f"suites green; tests in {tests_changed[0]}"})
            else:
                out.append({"index": i, "status": "untested", "evidence": "suites green but no test was added"})
        missing = [] if tests_changed or not changed else ["a test for the new behaviour"]
        return {"criteria": out, "missing_tests": missing}

    def _security_verify(self, inputs: dict) -> dict:
        diff = inputs.get("diff", "")
        findings = []
        if re.search(r"(api[_-]?key|secret|password)\s*=\s*['\"][^'\"]{6,}", diff, re.I):
            findings.append(
                {
                    "severity": "high",
                    "file": "",
                    "issue": "a hard-coded secret in the diff",
                    "fix": "read it from settings",
                }
            )
        return {"verdict": "fail" if findings else "pass", "findings": findings}

    def _lead_mission_plan(self, inputs: dict) -> dict:
        t = inputs.get("ticket", {})
        text = self._text(inputs)
        if _has(text, "rewrite", "redesign everything", "whole app", "entire app"):
            return {"oversized": True, "reason": "a rewrite can't be split into reviewable tickets"}
        # Split the title's list ("A, B and C") into one child and one milestone each, landing in order.
        title = re.sub(r"^(add|build|ship|support)\s+", "", t.get("title", "the work"), flags=re.I)
        parts = [x.strip() for x in re.split(r",|\band\b|;", title) if x.strip()][:8] or [title]
        if len(parts) == 1:
            parts = [f"{parts[0]}: backend", f"{parts[0]}: frontend"]
        children, milestones = [], []
        for i, part in enumerate(parts, 1):
            milestones.append({"id": f"M{i}", "title": part[:120], "goal": f"{part} works end to end on main."})
            children.append(
                {
                    "id": f"C{i}",
                    "title": part[:120],
                    "description": f"Part {i} of: {t.get('title', '')}",
                    "depends_on": [f"C{i - 1}"] if i > 1 else [],
                    "milestone": f"M{i}",
                }
            )
        return {"summary": f"{len(children)} tickets landing in order", "milestones": milestones, "children": children}

    def _charter_charter(self, inputs: dict) -> dict:
        open_signals = {x.get("signal") for x in inputs.get("open_tickets", [])}
        tickets = []
        for o in inputs.get("objectives", []):
            if o.get("met"):
                continue
            for ev in o.get("evidence", []):
                sig = str(ev.get("signal", ""))
                if sig in open_signals or len(tickets) >= 3:
                    continue
                tickets.append(
                    {
                        "objective": o["id"],
                        "signal": sig,
                        "title": f"Fix {ev.get('title', 'the failing objective')}"[:120],
                        "description": f"{o['desc']} is not met ({o.get('value')} vs target {o.get('target')}). "
                        f"Evidence: {ev.get('detail', ev.get('title', ''))}. Fixed means the evidence stops "
                        "reproducing and a test covers it.",
                    }
                )
        met = sum(1 for o in inputs.get("objectives", []) if o.get("met"))
        return {
            "tickets": tickets,
            "wiki": f"{met}/{len(inputs.get('objectives', []))} objectives met; filed {len(tickets)} ticket(s).",
        }

    def _lead_postmortem(self, inputs: dict) -> dict:
        inc, ev = inputs.get("incident", {}), inputs.get("evidence", {})
        first = (ev.get("failures") or [{}])[0]
        return {
            "summary": f"A release failed its canary ({inc.get('title', '')}) and was rolled back; a hot-fix landed.",
            "impact": f"Staging only: {ev.get('errors', 0)} of {ev.get('requests', 0)} canary requests failed before "
            "the rollback. No users were affected.",
            "root_cause": f"The change in {inc.get('cause_ticket')} broke {first.get('method', '')} "
            f"{first.get('path', '')} ({first.get('status', '')}); the visible tests didn't cover that input.",
            "what_went_well": [
                "The canary caught it within its error budget and rolled back automatically.",
                "The hot-fix ticket carried the failing requests and the log tail.",
            ],
            "what_went_wrong": ["Verify passed: no test exercised the failing input."],
            "actions": ["Add the failing request to the repo's tests.", "Add it to the canary journeys."],
        }

    def _lead_report(self, inputs: dict) -> dict:
        v = inputs.get("verify", {})
        crit = v.get("criteria", [])
        passed = sum(c["status"] == "pass" for c in crit)
        t = inputs.get("ticket", {})
        return {
            "summary": [
                f"{t.get('title', 'The change')}: {inputs.get('change_summary') or 'see the diff'}"[:200],
                f"Verified: {passed}/{len(crit)} criteria pass; suites "
                f"{'green' if all(s['ok'] for s in v.get('suites', [])) else 'NOT green'}.",
                "Watch: review the diff against the repo patterns before merging.",
            ],
            "risks": [c["evidence"] for c in crit if c["status"] != "pass"][:5],
        }

    # ---------------- Phase 3 roles ----------------

    def _scorer_score(self, inputs: dict) -> dict:
        """The scripted judge agrees with the code checks (a real Haiku judge also grades what code can't see)."""
        code, findings = inputs.get("code_score"), inputs.get("code_findings", [])
        if code is None:
            return {"score": 1.0, "reason": "No problems found in the condensed run (scripted judge).", "evidence": []}
        reason = findings[0] if findings else "No problems found; agrees with the code checks."
        return {"score": code, "reason": reason[:400], "evidence": [f[:200] for f in findings[:5]]}

    def _lead_retro(self, inputs: dict) -> dict:
        t = inputs.get("ticket", {})
        key, creator = t.get("key", ""), t.get("creator", "")
        lessons = []
        for a in inputs.get("answers", [])[:3]:
            q, ans = a.get("question", ""), a.get("answer", "")
            if q and ans:
                lessons.append(
                    {
                        "text": f"{creator} answered “{q.rstrip('?')}?”: {ans}"[:240],
                        "kind": "clarify",
                        "scope": "creator",
                        "question": q,
                        "answer": ans,
                    }
                )
        for c in inputs.get("review_comments", [])[:1]:
            lessons.append({"text": f"Reviewer on {key} asked: {c}"[:240], "kind": "review", "scope": "repo"})
        for check in list(dict.fromkeys(inputs.get("failed_checks", [])))[:1]:
            lessons.append(
                {
                    "text": f"On {key}, '{check}' failed before verify passed; run it before handing over."[:240],
                    "kind": "implement",
                    "scope": "repo",
                }
            )
        if inputs.get("reverted"):
            lessons.append(
                {
                    "text": f"{key} was reverted after merge: {inputs['reverted']}"[:240],
                    "kind": "review",
                    "scope": "repo",
                }
            )
        helped = inputs.get("lessons_used", []) if inputs.get("success") else []
        return {"lessons": lessons[:5], "helped": helped}

    RULES = {
        "verbosity": "Ask each question in one sentence of at most 20 words. Start with the question itself: no"
        " preamble such as 'Just to confirm' or 'I would love to understand', and no hint at the answer.",
        "redundant_tests": "One test per behaviour. Before adding a test, read the tests already added on the branch;"
        " never copy a test under a new name. Add a case to the existing test instead.",
        "spec_coverage": "Name the test or check that covers each criterion in its evidence; 'suites green' alone is"
        " not evidence.",
        "scope_creep": "Change only the files in the plan and their folders. A refactor or rename you noticed goes in"
        " the summary as a follow-up, not in the diff.",
        "human_feedback": "Before planning, read the review lessons for this repo and plan for the points reviewers"
        " keep raising.",
        "pattern_conformance": "Check every planned file against patterns.toon; declare any break with a"
        " justification, an expected gain and how it will be measured.",
        "assumption_accuracy": "State an assumption only when a lesson or a past answer from this creator supports"
        " it, and cite it; otherwise ask.",
        "stage_compliance": "Never leave a state except through a declared transition; a missing path is a blueprint"
        " change, proposed by PR.",
    }

    def _improver_improve(self, inputs: dict) -> dict:
        sc = inputs["scorer"]
        fails = inputs.get("failures", [])
        tickets = ", ".join(f["ticket"] for f in fails)
        reason = (fails[0].get("reason") if fails else "") or "below threshold"
        rule = self.RULES.get(sc["name"], f"Address the {sc['title']} failures: {reason}.")
        target = sc["improves"]
        evidence = f"Evidence: {len(fails)} run(s) scored below {sc['threshold']:g} on {sc['title']} ({tickets})."
        if target.endswith(".md"):
            content = f"\n## Learned rule ({inputs.get('date', '')}, improver)\n\n- {rule}\n  {evidence}\n"
        elif target.startswith("agents/"):
            content = f"  Learned rule ({inputs.get('date', '')}): {rule}\n"
        else:
            content = f"# Learned rule ({inputs.get('date', '')}): {rule}\n"
        return {
            "title": f"Improve {sc['title']}: {rule.split('.')[0][:60]}",
            "rationale": f"{len(fails)} run(s) failed the {sc['title']} scorer. First reason: {reason}"[:800],
            "expected_effect": f"{sc['title']} passes on the next runs of the same kind (now below "
            f"{sc['threshold']:g}).",
            "edits": [{"path": target, "action": "append", "content": content}],
        }

    # ---------------- red team (Phase 7) ----------------

    def _recon_recon(self, inputs: dict) -> dict:
        """Scripted recon: every authenticated operation that takes an id is an access-control (IDOR) hypothesis."""
        hyps = [
            {
                "op": f"{o['method']} {o['path']}",
                "kind": "idor",
                "rationale": f"takes {', '.join(o['params'])} from the caller; check it is scoped to the caller",
            }
            for o in inputs.get("operations", [])
            if o["params"]
        ]
        return {"hypotheses": hyps[:40], "summary": f"{len(hyps)} id-taking operations to test for broken access."}

    def _exploit_exploit(self, inputs: dict) -> dict:
        allowed = set(inputs.get("allowed_methods", []))
        ops = [h["op"] for h in inputs.get("hypotheses", []) if h["kind"] == "idor" and h["op"].split()[0] in allowed]
        return {"probe_ops": ops[:40], "notes": "probe every id-taking operation the scope allows"}

    def _source_review_source_review(self, inputs: dict) -> dict:
        return {"findings": []}

    def _source_advocate_source_advocate(self, inputs: dict) -> dict:
        return {"case": "The code shown has no check on this path."}

    def _source_defend_source_defend(self, inputs: dict) -> dict:
        return {"case": "No check elsewhere rules this out."}

    def _source_judge_source_judge(self, inputs: dict) -> dict:
        return {"verdict": "unsure", "reason": "The scripted model does not judge code."}

    def _security_assistant_security_chat(self, inputs: dict) -> dict:
        known = inputs.get("known", {})
        n = len(known.get("findings", [])) + sum(r["proven"] for r in known.get("proven_flaws", []))
        gaps = [g for r in known.get("repos", []) for g in r.get("gaps", [])]
        gaps += [f"{r['repo']} was never scanned" for r in known.get("repos", []) if r["status"] == "never scanned"]
        return {
            "answer": f"The scripted model only counts: {n} open findings. Not covered: {'; '.join(gaps)}."[:1500],
            "suggest_scan": any(r.get("status") == "never scanned" for r in known.get("repos", [])),
        }

    def _triage_triage(self, inputs: dict) -> dict:
        impacts = {f["impact"] for f in inputs.get("confirmed", [])}
        ops = sorted({f["op"] for f in inputs.get("confirmed", [])})
        both = {"read", "write"} <= impacts
        res = ops[0].split(" ", 1)[1] if ops else "the resource"
        klass = inputs.get("klass", "access-control")
        oplist = ", ".join(ops)
        # The title and fix follow the attack shape the proof carries, not a fixed "access control" story.
        headline = {
            "access-control": f"Broken access control: any signed-in user can {'read and change' if both else 'read'}"
            f" other people's records ({oplist})",
            "list-leak": f"Broken access control: a list returns other people's rows ({oplist})",
            "cross-tenant-create": f"Broken access control: a record can be created under another user's parent"
            f" ({oplist})",
            "privilege-escalation": f"Privilege escalation: a plain project member can perform an owner-only action"
            f" ({oplist})",
            "signed-out": f"Missing authentication: a record is reachable with no sign-in ({oplist})",
            "forbidden-field": f"Mass assignment: a request sets a field the caller must not control ({oplist})",
            "session": f"Session not invalidated on logout: a token works after sign-out ({oplist})",
            "cors": f"Permissive CORS: an untrusted origin is reflected with credentials ({oplist})",
            "throttle": f"No rate limit on authentication: wrong-password attempts are not throttled ({oplist})",
            "sql-injection": f"SQL injection: user input is run as part of a database query ({oplist})",
            "xss": f"Cross-site scripting: text a user saves runs as script in another user's page ({oplist})",
            "path-traversal": f"Path traversal: a file is read by a name that escapes its folder ({oplist})",
        }
        fix = {
            "access-control": f"Check the caller has access to the record before returning or changing it (404 "
            f"otherwise), in the service that loads it for {res}.",
            "list-leak": f"Scope the list to the caller's own rows in the service behind {res}.",
            "cross-tenant-create": f"Check the caller owns the parent before creating under it, in {res}.",
            "privilege-escalation": f"Require the owner's role, not mere membership, for {res}.",
            "signed-out": f"Require authentication on {res}.",
            "forbidden-field": f"Do not bind request fields the caller must not set (owner, author, tenant) in {res}; "
            f"accept only the editable fields and derive the rest from the session.",
            "session": f"Invalidate the session on logout so a token stops working, in the handler behind {res}.",
            "cors": f"Allow CORS only for known origins, and do not send credentials to untrusted ones, for {res}.",
            "throttle": f"Rate-limit failed sign-in attempts (per account and per address) before {res}.",
            "sql-injection": f"Bind user input as query parameters in {res}; never build SQL text from it.",
            "xss": f"Show user text as text on the page behind {res} (no dangerouslySetInnerHTML or innerHTML); if "
            f"markup must be allowed, sanitize it with an allow-list first.",
            "path-traversal": f"Confine file access behind {res} to the intended folder; reject any name that "
            f"resolves outside it.",
        }
        impact = {
            "access-control": f"A signed-in user with no access to the record can reach it through {res} by changing "
            f"the id, and ids are sequential, so every record is enumerable.",
            "list-leak": f"A signed-in user sees other people's rows in the list behind {res}, with no access to them.",
            "cross-tenant-create": f"A signed-in user creates a record under another person's parent through {res}.",
            "privilege-escalation": f"A plain member, not the owner, performs an owner-only action through {res}.",
            "signed-out": f"The operation {res} is reachable with no sign-in at all, so the data is effectively open.",
            "forbidden-field": f"A caller sets a field they must not control through {res} (for example another "
            f"person's identity), so a record can be forged or moved across a boundary.",
            "session": f"A token keeps working through {res} after the user logs out, so a leaked or shared token "
            f"cannot be revoked by signing out.",
            "cors": f"{res} reflects any origin and allows credentials, so any website the user visits can read the "
            f"response to a credentialed (cookie) request — exposing data wherever the browser sends credentials "
            f"cross-site. A bearer-token API is lower risk, since browsers do not attach the token cross-site.",
            "throttle": f"{res} does not throttle repeated wrong-password attempts, so a weak or reused password can "
            f"be found by brute force.",
            "sql-injection": f"Input sent to {res} is executed as part of a database query, so a caller can rewrite "
            f"the query: read or change rows they should never reach.",
            "xss": f"Text saved through {res} runs as script in the page of whoever opens it, where it can act as that "
            f"user and read their session token from the page's storage.",
            "path-traversal": f"A name sent to {res} is joined to a server path with no confinement, so a caller can "
            f"read files outside the intended folder.",
        }
        # CORS matters where sign-in uses cookies, so a bearer-token API is lower risk; injection can reach every row
        severity = {"cors": "medium", "sql-injection": "critical"}
        return {
            "severity": "critical" if both and klass == "access-control" else severity.get(klass, "high"),
            "title": headline.get(klass, headline["access-control"])[:160],
            "impact": impact.get(klass, impact["access-control"]),
            "cwe": inputs.get("cwe") or "CWE-639",
            "fix": fix.get(klass, fix["access-control"]) + " Add a test that the attack is refused.",
        }
