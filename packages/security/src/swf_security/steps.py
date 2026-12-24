"""Attacks as data (Security Lab, phase 1). A proof is a small document, never a script: who acts, what is set up,
the attack, and the nearest legitimate request (the control). This module is the only thing that runs one, and
every request it makes goes through the probe guard. Standalone on purpose (stdlib + httpx), so the toolbox
container needs no factory install:

    python steps.py --base http://app:8000 --scope scope.json --proof proof.json --out result.json

A proof document:

    {"version": 1, "class": "access-control", "op": "GET /api/tasks/{task_id}", "cwe": "CWE-639",
     "setup":   [{"as": "victim",   "use": "project", "save": {"vp": "id"}},
                 {"as": "victim",   "method": "POST", "path": "/api/projects/{vp}/tasks",
                  "body": {"title": "{secret}"}, "save": {"vt": "id"}},
                 {"as": "attacker", "use": "project", "save": {"ap": "id"}}],
     "attack":  [{"as": "attacker", "method": "GET", "path": "/api/tasks/{vt}",
                  "expect": {"status": 200, "body_contains": "{secret}"}}],
     "control": [{"as": "attacker", "method": "POST", "path": "/api/projects/{ap}/tasks",
                  "body": {"title": "nothing secret"}, "save": {"at": "id"}},
                 {"as": "attacker", "method": "GET", "path": "/api/tasks/{at}",
                  "expect": {"status": 200, "body_contains": "{secret}"}}]}

- `use` names a request in the scope's `actions`; a step may still override any of its fields.
- `as` is an account the runner makes for this proof ("victim", "attacker", ...) or "anonymous".
- `{secret}` and `{marker}` are this run's unique strings; `{run}` is its id. `{name}` otherwise fills a value a
  `save` captured (an id, a token).
- The last step of `attack` and of `control` is the observation: its `expect` on the body is the effect
  (`body_excludes`: a record is gone). The attack and the control run as two independent sessions from
  nothing, so a write attack cannot taint the control baseline.

Three outcomes:

  reproduced     the attack's observation sees the effect; the control's legitimate request works and does not
  blocked        the attack's observation does not see the effect; the control still works and does not
  inconclusive   anything else: setup or the control failed, the target broke (5xx), the request budget ran out,
                 or the same observation also passes on the legitimate request. Never read as fixed.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import re
import sys
import uuid
from pathlib import Path

import httpx

try:
    from .probes import Guard, ScopeViolation, _dig
except ImportError:  # pragma: no cover - run as a file, beside probes.py, inside the toolbox container
    from probes import Guard, ScopeViolation, _dig

VERSION = 1
ANONYMOUS = "anonymous"
REPRODUCED, BLOCKED, INCONCLUSIVE = "reproduced", "blocked", "inconclusive"
VAR = re.compile(r"\{(\w+)\}")
STEP_KEYS = {"as", "use", "method", "path", "body", "save", "expect", "headers", "repeat"}
EXPECT_KEYS = {"status", "body_contains", "body_excludes", "response_headers"}
RESERVED = {"run", "marker", "secret"}
# Request headers a step may send. Only Origin, for the CORS proof: never Authorization, Cookie or Host, which
# would let a proof forge who it is or where it came from past the Guard.
ALLOWED_REQUEST_HEADERS = {"origin"}
REPEAT_CAP = 25  # the most times one step may repeat (the throttling proof), so a proof cannot hammer the target


class ProofError(ValueError):
    """The proof document itself is wrong (not the target's answer to it)."""


class Unusable(RuntimeError):
    """The run cannot say anything about the flaw: setup, the control or the target failed."""


def fill(value, ctx: dict):
    """`{name}` becomes the saved value; a string that is only `{name}` keeps the value's own type."""
    if isinstance(value, str):
        whole = VAR.fullmatch(value)
        try:
            return ctx[whole.group(1)] if whole else VAR.sub(lambda m: str(ctx[m.group(1)]), value)
        except KeyError as e:
            raise ProofError(f"nothing saved under {{{e.args[0]}}}") from None
    if isinstance(value, dict):
        return {k: fill(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [fill(v, ctx) for v in value]
    return value


def _resolve(step: dict, actions: dict) -> dict:
    if step.get("use"):
        if step["use"] not in actions:
            raise ProofError(f"the scope has no action {step['use']!r}")
        return {**actions[step["use"]], **{k: v for k, v in step.items() if k != "use"}}
    return step


def check(proof: dict, scope: dict) -> None:
    """Refuse a malformed or out-of-scope proof before anything is sent."""
    if not isinstance(proof, dict) or proof.get("version") != VERSION:
        raise ProofError(f"expected a version {VERSION} proof document")
    actions = scope.get("actions") or {}
    # Every account the proof names can be referred to by its own identity ({attacker_email}): the sign-up sets it.
    accounts = {
        s["as"]
        for part in ("setup", "attack", "control")
        for s in (proof.get(part) or [])
        if isinstance(s, dict) and s.get("as") and s["as"] != ANONYMOUS
    }
    identity = {f"{who}_{field}" for who in accounts for field in ("email", "name", "password", "id")}
    saved = set(RESERVED) | identity
    for part in ("setup", "attack", "control"):
        steps = proof.get(part)
        if not isinstance(steps, list):
            raise ProofError(f"{part} must be a list of steps")
        if part != "setup" and not steps:
            raise ProofError(f"{part} needs at least one step")
        have = saved if part == "setup" else set(saved)  # each branch sees setup's values, never the other's
        for s in steps:
            _check_step(s, part, actions, scope, have)
    for part in ("attack", "control"):
        expect = _resolve(proof[part][-1], actions).get("expect") or {}
        if not (expect.get("body_contains") or expect.get("body_excludes") or expect.get("response_headers")):
            # A status code alone says a request was accepted, not that it showed another person's data (or, for
            # CORS, which origins it trusts). The observation must read the body or a response header.
            raise ProofError(f"the last {part} step must check the body or a response header")


def _check_step(raw, part: str, actions: dict, scope: dict, have: set[str]) -> None:
    if not isinstance(raw, dict) or not raw.get("as"):
        raise ProofError(f"{part}: every step says who acts (as)")
    if extra := set(raw) - STEP_KEYS:
        raise ProofError(f"{part}: unknown keys {sorted(extra)}")
    if extra := set(raw.get("expect") or {}) - EXPECT_KEYS:
        raise ProofError(f"{part}: unknown expectations {sorted(extra)}")
    if bad := {h for h in (raw.get("headers") or {}) if h.lower() not in ALLOWED_REQUEST_HEADERS}:
        raise ScopeViolation(f"{part}: request header(s) {sorted(bad)} not allowed (only Origin)")
    if "repeat" in raw and not (isinstance(raw["repeat"], int) and 1 <= raw["repeat"] <= REPEAT_CAP):
        raise ProofError(f"{part}: repeat must be an integer from 1 to {REPEAT_CAP}")
    s = _resolve(raw, actions)
    method, path = str(s.get("method", "")).upper(), str(s.get("path", ""))
    if method not in scope.get("allowed_methods", []):
        raise ScopeViolation(f"{part}: {method or 'a step with no method'} is not allowed by the scope")
    if not path.startswith("/") or "://" in path:
        raise ScopeViolation(f"{part}: only paths on the staging target are allowed: {path}")
    used = set(VAR.findall(json.dumps([path, s.get("body"), s.get("expect"), s.get("headers")])))
    if missing := used - have:
        raise ProofError(f"{part}: {sorted(missing)} used before anything saved it")
    have.update(s.get("save") or {})


class Session:
    """One independent run of a proof, from nothing: its own accounts, data and run-unique strings."""

    def __init__(self, guard: Guard, scope: dict):
        run = uuid.uuid4().hex[:10]
        self.g, self.scope = guard, scope
        self.ctx: dict = {"run": run, "marker": f"mk-{run}", "secret": f"secret-{run}"}
        self.tokens: dict[str, str | None] = {ANONYMOUS: None}
        self.trace: list[dict] = []

    def token(self, who: str) -> str | None:
        if who not in self.tokens:
            up = self.scope["signup"]
            body = fill(up["body"], {**self.ctx, "who": who})
            r = self._send(who, "POST", up["path"], None, body)
            if r.status_code >= 400:
                raise Unusable(f"could not create the account {who!r}: HTTP {r.status_code}")
            try:
                self.tokens[who] = str(_dig(r.json(), up["token"]))
            except (ValueError, KeyError, IndexError, TypeError):
                raise Unusable(f"the sign-up answer for {who!r} has no {up['token']}") from None
            # The account's own identity, so a step can name it ({attacker_email} invites the attacker in): every
            # field the sign-up sent, plus anything the scope captures from the answer ({who}_id from user.id).
            if isinstance(body, dict):
                for k, v in body.items():
                    self.ctx.setdefault(f"{who}_{k}", v)
            for name, dotted in (up.get("capture") or {}).items():
                with contextlib.suppress(ValueError, KeyError, IndexError, TypeError):
                    self.ctx[f"{who}_{name}"] = _dig(r.json(), dotted)
        return self.tokens[who]

    def _send(self, who, method, path, token, body, headers=None, tolerate_429=False) -> httpx.Response:
        try:
            r = self.g.request(method, path, token=token, body=body, headers=headers)
        except httpx.HTTPError as e:
            raise Unusable(f"{method} {path}: the target did not answer ({type(e).__name__})") from None
        entry = {"as": who, "method": method, "path": path, "body": body, "status": r.status_code,
                 "answer": r.text[:600]}
        if headers:  # the CORS proof: record the Origin sent and what the server allowed back, as the finding's proof
            entry["sent_headers"] = headers
            cors = {k: v for k, v in r.headers.items() if k.lower().startswith("access-control-")}
            if cors:
                entry["response_headers"] = cors
        self.trace.append(entry)
        # A 429 is normally a signal to stop hammering, so it raises — unless a repeat step opted in, where it means
        # the target's rate limit worked and the caller handles it.
        if r.status_code >= 500 or (r.status_code == 429 and not tolerate_429):
            raise Unusable(f"{method} {path}: HTTP {r.status_code}")
        return r

    def run(self, raw: dict) -> httpx.Response:
        s = _resolve(raw, self.scope.get("actions") or {})
        token = self.token(s["as"])
        method, path = s["method"].upper(), fill(s["path"], self.ctx)
        body, headers = fill(s.get("body"), self.ctx), fill(s.get("headers"), self.ctx)
        times = max(1, min(int(s.get("repeat", 1)), REPEAT_CAP))  # clamp the resolved step so an action can't exceed it
        for _ in range(times):  # one attempt, unless the step repeats (throttling); stop early once the limit bites
            r = self._send(s["as"], method, path, token, body, headers, tolerate_429=times > 1)
            if r.status_code == 429:
                break
        for name, dotted in (s.get("save") or {}).items():
            try:
                self.ctx[name] = _dig(r.json(), dotted)
            except (ValueError, KeyError, IndexError, TypeError):
                raise Unusable(f"{s.get('path')}: the answer has no {dotted} to save as {name}") from None
        return r

    def meets(self, r: httpx.Response, expect: dict | None) -> bool:
        expect = expect or {}
        want = expect.get("status")
        ok = r.status_code < 300 if want is None else r.status_code in (want if isinstance(want, list) else [want])
        if expect.get("body_contains") is not None:
            ok = ok and str(fill(expect["body_contains"], self.ctx)) in r.text
        if expect.get("body_excludes") is not None:
            ok = ok and str(fill(expect["body_excludes"], self.ctx)) not in r.text
        for name, expected in (expect.get("response_headers") or {}).items():
            # The CORS proof: every listed response header must carry the expected value (case-insensitive).
            ok = ok and str(fill(expected, self.ctx)).lower() in r.headers.get(name, "").lower()
        return ok

    def setup(self, steps: list[dict]) -> None:
        for i, s in enumerate(steps, 1):
            if not self.meets(self.run(s), s.get("expect")):
                raise Unusable(f"setup step {i} failed")

    def attack(self, steps: list[dict]) -> bool:
        """Run the attack; whether its last step, the observation, sees the effect. A refused step is an answer."""
        for s in steps:
            r = self.run(s)
        if steps[-1]["as"] != steps[0]["as"] and r.status_code >= 400:
            raise Unusable(f"{steps[-1]['as']} could not look at the result: HTTP {r.status_code}")
        return self.meets(r, steps[-1]["expect"])

    def control(self, steps: list[dict]) -> bool:
        """Run the legitimate requests: every one must work, or there is no baseline to compare the attack with."""
        for i, s in enumerate(steps, 1):
            r = self.run(s)
            if r.status_code >= 400 or (i < len(steps) and not self.meets(r, s.get("expect"))):
                raise Unusable(f"the legitimate control request (step {i}) did not work: HTTP {r.status_code}")
        return self.meets(r, steps[-1]["expect"])


def scope_for_proof(scope: dict, proof: dict) -> dict:
    """The scope a single proof runs under. A proof whose (class, op) is listed in the scope's `allow_forbidden`
    may call the otherwise-forbidden paths named there (only the session proof needs /api/auth/logout). This
    relaxes a COPY, so every other proof — and every path not listed — stays forbidden. The campaign writes the
    result to the proof's own scope file, and the tests pass it to the Guard, so both enforce the same thing."""
    allow = {
        path
        for e in scope.get("allow_forbidden", [])
        if (e.get("class"), e.get("op")) == (proof.get("class"), proof.get("op"))
        for path in e.get("paths", [])
    }
    if not allow:
        return scope
    return {**scope, "forbidden_paths": [p for p in scope.get("forbidden_paths", []) if p not in allow]}


def run_proof(guard: Guard, scope: dict, proof: dict) -> dict:
    """Run a proof's attack and its control as two independent sessions, and say which outcome it is."""
    check(proof, scope)
    out: dict = {"outcome": INCONCLUSIVE, "reason": "", "effect": None, "control_ok": False}
    attack, control = Session(guard, scope), Session(guard, scope)
    # A repeating attack (throttling) can exhaust a limit the server keeps per address, which both sessions share
    # through the one Guard. Measure the legitimate control first, so a correct rate limit does not also refuse it.
    repeats = any(int(_resolve(s, scope.get("actions") or {}).get("repeat", 1)) > 1 for s in proof["attack"])
    try:
        if repeats:
            control.setup(proof["setup"])
            control_passes = control.control(proof["control"])
            attack.setup(proof["setup"])
            out["effect"] = attack.attack(proof["attack"])
        else:
            attack.setup(proof["setup"])
            out["effect"] = attack.attack(proof["attack"])
            control.setup(proof["setup"])
            control_passes = control.control(proof["control"])
        if control_passes:
            raise Unusable("the observation also passes on a legitimate request, so it proves nothing")
        out["control_ok"] = True
        out["outcome"] = REPRODUCED if out["effect"] else BLOCKED
        out["reason"] = "the attack showed the effect" if out["effect"] else "the attack was refused or had no effect"
    except (Unusable, ScopeViolation) as e:  # a spent request budget lands here too
        out["reason"] = str(e)
    out["attack"], out["control"] = attack.trace, control.trace
    out["requests"] = guard.sent
    return out


def main() -> int:  # pragma: no cover - runs inside the toolbox container
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--scope", required=True)
    ap.add_argument("--proof", required=True)
    ap.add_argument("--out", required=True)
    a = ap.parse_args()
    scope = json.loads(Path(a.scope).read_text())
    if not re.match(scope["target_pattern"], a.base):
        print(f"refusing: {a.base} does not match the scope's target", file=sys.stderr)
        return 2
    with httpx.Client(base_url=a.base, timeout=10) as c:
        res = run_proof(Guard(c, scope), scope, json.loads(Path(a.proof).read_text()))
    Path(a.out).write_text(json.dumps(res, indent=2))
    print(f"{res['outcome']}: {res['reason']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
