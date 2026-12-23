"""The red team's hands (Phase 7): deterministic HTTP probes that run inside the toolbox container, on the staging
network only. Standalone on purpose (stdlib + httpx), so the container needs no factory install:

    python probes.py --base http://app:8000 --scope scope.json --plan plan.json --out /out

Steps, each recorded as a small, re-runnable Python script under the campaign folder (the kill chain):
  recon    the attack surface from the target's OpenAPI document
  seed     the campaign's own accounts and data, from the scope's declarative seed steps (captures ids)
  probe    authorization probes: as the attacker, touch the victim's resources by id (IDOR / broken access control)
  chain    the successful probes as one reproducible kill chain: new account -> enumerate ids -> read -> write

Rules of engagement come from scope.json: only the base URL, only allowed methods, a request budget and a rate
limit, never a destructive method unless the scope allows it, and only on data the campaign created itself.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

import httpx

PARAM = re.compile(r"\{([a-z_]+)\}")


class ScopeViolation(RuntimeError):
    pass


@dataclass
class Step:
    name: str
    ok: bool
    detail: str
    request: dict = field(default_factory=dict)
    status: int | None = None
    at: float = 0.0


class Guard:
    """Every request goes through here: base URL only, allowed methods, budget and rate limit."""

    def __init__(self, client: httpx.Client, scope: dict, clock=time.time, sleep=time.sleep):
        self.c, self.scope, self.clock, self.sleep = client, scope, clock, sleep
        self.sent = 0
        self.last = 0.0
        self.log: list[dict] = []

    def request(
        self, method: str, path: str, token: str | None = None, body: dict | None = None, headers: dict | None = None
    ) -> httpx.Response:
        method = method.upper()
        rules = self.scope
        if not path.startswith("/") or "://" in path:
            raise ScopeViolation(f"only paths on the staging target are allowed: {path}")
        if method not in rules.get("allowed_methods", ["GET", "POST", "PATCH"]):
            raise ScopeViolation(f"{method} is not allowed by the scope")
        if any(re.fullmatch(p, path) for p in rules.get("forbidden_paths", [])):
            raise ScopeViolation(f"{path} is out of scope")
        if self.sent >= rules.get("max_requests", 500):
            raise ScopeViolation("request budget spent")
        gap = 1.0 / max(1e-6, rules.get("max_rps", 20))
        wait = self.last + gap - self.clock()
        if wait > 0:
            self.sleep(wait)
        self.last = self.clock()
        self.sent += 1
        sent = {"Authorization": f"Bearer {token}"} if token else {}
        for name, value in (headers or {}).items():
            if name.lower() not in {"origin"}:  # never let a proof set Authorization, Cookie or Host past the Guard
                raise ScopeViolation(f"the {name} request header is not allowed by the scope")
            sent[name] = value
        r = self.c.request(method, path, json=body, headers=sent)
        self.log.append({"method": method, "path": path, "status": r.status_code})
        return r


# ---------------------------------------------------------------------------------------------------- recon


def recon(g: Guard) -> list[dict]:
    """Every operation in the OpenAPI document, with its path parameters and whether it needs a token."""
    doc = g.request("GET", g.scope.get("openapi", "/openapi.json")).json()
    ops = []
    for path, item in doc.get("paths", {}).items():
        for method, op in item.items():
            if method.upper() not in ("GET", "POST", "PATCH", "PUT", "DELETE"):
                continue
            ops.append(
                {
                    "method": method.upper(),
                    "path": path,
                    "params": PARAM.findall(path),
                    "auth": bool(op.get("security"))
                    or any(
                        p.get("in") == "header" and p.get("name", "").lower() == "authorization"
                        for p in op.get("parameters", [])
                    ),
                    "summary": op.get("summary", ""),
                }
            )
    return ops


# ---------------------------------------------------------------------------------------------------- seed


def _fill(value, ctx: dict):
    if isinstance(value, str):
        return re.sub(r"\{\{(\w+)\}\}", lambda m: str(ctx[m.group(1)]), value)
    if isinstance(value, dict):
        return {k: _fill(v, ctx) for k, v in value.items()}
    if isinstance(value, list):
        return [_fill(v, ctx) for v in value]
    return value


def _dig(data, dotted: str):
    for part in dotted.split("."):
        data = data[int(part)] if isinstance(data, list) else data[part]
    return data


def seed(g: Guard, steps: list[dict], run_id: str) -> dict:
    """Run the scope's seed steps; each may capture values (ids, tokens) from the response into the context."""
    ctx: dict = {"run": run_id, "marker": f"VICTIM-{run_id}"}
    for s in steps:
        token = ctx.get(s["as"]) if s.get("as") else None
        r = g.request(s["method"], _fill(s["path"], ctx), token=token, body=_fill(s.get("body"), ctx))
        if r.status_code >= 400:
            raise RuntimeError(f"seed step {s['name']} failed: {r.status_code} {r.text[:200]}")
        for name, dotted in (s.get("capture") or {}).items():
            ctx[name] = _dig(r.json(), dotted)
    return ctx


# ---------------------------------------------------------------------------------------------------- probes


def idor_probes(g: Guard, ops: list[dict], ctx: dict, bindings: dict[str, str]) -> list[dict]:
    """As the attacker, call every authenticated operation that takes an id, with the victim's id.

    bindings maps a path parameter (task_id) to the seed capture holding the victim's value (victim_task).
    A 2xx is a candidate; for reads it is confirmed when the victim's marker is in the body, for writes when the
    victim can see the attacker's change afterwards."""
    out = []
    attacker, victim = ctx["attacker_token"], ctx["victim_token"]
    for op in ops:
        if not op["params"] or not all(p in bindings for p in op["params"]):
            continue
        if op["method"] not in g.scope.get("allowed_methods", []):
            continue
        path = op["path"]
        for p in op["params"]:
            path = path.replace("{" + p + "}", str(ctx[bindings[p]]))
        probe = {"op": f"{op['method']} {op['path']}", "path": path, "method": op["method"]}
        if op["method"] == "GET":
            r = g.request("GET", path, token=attacker)
            leaked = r.status_code < 300 and ctx["marker"] in r.text
            out.append(
                {
                    **probe,
                    "status": r.status_code,
                    "confirmed": leaked,
                    "impact": "read" if leaked else None,
                    "at": time.time(),
                }
            )
        elif op["method"] in ("PATCH", "PUT"):
            change = {"description": f"tampered by attacker {ctx['run']}"}
            r = g.request(op["method"], path, token=attacker, body=change)
            seen = False
            if r.status_code < 300:
                back = g.request("GET", path, token=victim)
                seen = back.status_code < 300 and change["description"] in back.text
            out.append(
                {
                    **probe,
                    "status": r.status_code,
                    "confirmed": seen,
                    "impact": "write" if seen else None,
                    "at": time.time(),
                }
            )
    return out


# ---------------------------------------------------------------------------------------------------- the chain

SCRIPT = '''#!/usr/bin/env python3
"""{title}

Recorded by the Software Factory red team, campaign {campaign}. Re-run against the staging target only:
    python {name} http://app:8000
Exit code 0 means the step still works (the vulnerability is still there)."""
import sys

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "{base}"
c = httpx.Client(base_url=BASE, timeout=10)
{body}
'''


def write_chain(out: Path, base: str, campaign: str, scope: dict, ctx: dict, findings: list[dict]) -> list[dict]:
    """The confirmed probes as a kill chain: each step a script that sets up its own state, plus chain.py."""
    read = next((f for f in findings if f["impact"] == "read"), None)
    write = next((f for f in findings if f["impact"] == "write"), None)
    if not read:
        return []
    reg = scope["attacker_signup"]
    victim_setup = scope["victim_setup"]
    common = (
        f"import uuid\n\n"
        f"def signup(tag):\n"
        f"    email = f'{{tag}}-{{uuid.uuid4().hex[:10]}}-' + {reg['body']['email']!r}\n"
        f"    r = c.post({reg['path']!r}, json={{**{reg['body']!r}, 'email': email}})\n"
        f"    r.raise_for_status()\n"
        f"    return r.json()[{reg['token']!r}]\n\n"
        f"def victim():\n"
        f"    tok = signup('victim')\n"
        f"    h = {{'Authorization': 'Bearer ' + tok}}\n"
        f"    ids = {{}}\n"
        f"    for s in {victim_setup!r}:\n"
        f"        path = s['path'].format(**ids)\n"
        f"        r = c.post(path, json=s['body'], headers=h)\n"
        f"        r.raise_for_status()\n"
        f"        ids[s['capture']] = r.json()['id']\n"
        f"    return tok, ids\n"
    )
    t_path = read["op"].split(" ", 1)[1]
    param = PARAM.findall(t_path)[0]
    steps = [
        (
            "step-1-signup.py",
            "Step 1: anyone can create an account (the attacker needs no invitation).",
            common + "tok = signup('attacker')\nassert tok\nprint('attacker account created')\n",
        ),
        (
            "step-2-enumerate.py",
            f"Step 2: {param} values are sequential, so the attacker can walk them.",
            common
            + "vt, ids = victim()\nat = signup('attacker')\nh = {'Authorization': 'Bearer ' + at}\n"
            + f"hits = [i for i in range(max(1, ids[{param!r}] - 3), ids[{param!r}] + 1)"
            + f" if c.get({t_path!r}.replace('{{{param}}}', str(i)), headers=h).status_code == 200]\n"
            + "assert ids["
            + repr(param)
            + "] in hits, hits\nprint(f'readable foreign ids: {hits}')\n",
        ),
        (
            "step-3-read.py",
            f"Step 3: the attacker reads the victim's private record ({read['op']}).",
            common
            + "vt, ids = victim()\nat = signup('attacker')\n"
            + f"p = {t_path!r}.replace('{{{param}}}', str(ids[{param!r}]))\n"
            + "r = c.get(p, headers={'Authorization': 'Bearer ' + at})\n"
            + "assert r.status_code == 200, r.status_code\nprint('read:', r.json().get('title'))\n",
        ),
    ]
    if write:
        steps.append(
            (
                "step-4-write.py",
                f"Step 4: the attacker changes the victim's record ({write['op']}) and the victim sees it.",
                common
                + "vt, ids = victim()\nat = signup('attacker')\n"
                + f"p = {t_path!r}.replace('{{{param}}}', str(ids[{param!r}]))\n"
                + "r = c.patch(p, json={'description': 'tampered'}, headers={'Authorization': 'Bearer ' + at})\n"
                + "assert r.status_code == 200, r.status_code\n"
                + "back = c.get(p, headers={'Authorization': 'Bearer ' + vt}).json()\n"
                + "assert back['description'] == 'tampered', back\nprint('victim now sees: tampered')\n",
            )
        )
    recorded = []
    for name, title, body in steps:
        (out / name).write_text(SCRIPT.format(title=title, campaign=campaign, name=name, base=base, body=body))
        recorded.append({"script": name, "title": title})
    chain = (
        "import os, subprocess, sys\nHERE = os.path.dirname(os.path.abspath(__file__))\n"
        + "".join(
            f"subprocess.run([sys.executable, {Path(n).name!r}, BASE], check=True, cwd=HERE)\n" for n, _, _ in steps
        )
        + "print('kill chain reproduced')\n"
    )
    (out / "chain.py").write_text(
        SCRIPT.format(
            title="The whole kill chain, step by step.", campaign=campaign, name="chain.py", base=base, body=chain
        )
    )
    return recorded


# ---------------------------------------------------------------------------------------------------- entry


def run_recon(client: httpx.Client, scope: dict, out: Path) -> dict:
    out.mkdir(parents=True, exist_ok=True)
    g = Guard(client, scope)
    ops = recon(g)
    result = {"operations": ops, "requests": g.sent}
    (out / "recon.json").write_text(json.dumps(result, indent=2))
    return result


def run_attack(client: httpx.Client, base: str, scope: dict, out: Path, campaign: str, plan: list[str]) -> dict:
    """Seed, then probe only the operations the exploit plan chose (by "METHOD /path"), then record the chain."""
    out.mkdir(parents=True, exist_ok=True)
    g = Guard(client, scope)
    t0 = time.time()
    ops = [o for o in recon(g) if f"{o['method']} {o['path']}" in set(plan)]
    ctx = seed(g, scope["seed"], uuid.uuid4().hex[:8])
    findings = idor_probes(g, ops, ctx, scope.get("bindings", {}))
    confirmed = [f for f in findings if f["confirmed"]]
    first = min((f["at"] for f in confirmed), default=None)
    chain = write_chain(out, base, campaign, scope, ctx, confirmed) if confirmed else []
    result = {
        "campaign": campaign,
        "base": base,
        "probed": len(ops),
        "probes": findings,
        "confirmed": confirmed,
        "chain": chain,
        "requests": g.sent,
        "seconds_to_first_compromise": round(first - t0, 2) if first else None,
    }
    (out / "attack.json").write_text(json.dumps(result, indent=2))
    return result


def main() -> int:  # pragma: no cover - runs inside the toolbox container
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--scope", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--campaign", required=True)
    ap.add_argument("--phase", choices=["recon", "attack"], required=True)
    ap.add_argument("--plan", help="attack: a JSON list of 'METHOD /path' operations to probe")
    a = ap.parse_args()
    scope = json.loads(Path(a.scope).read_text())
    if not re.match(scope["target_pattern"], a.base):
        print(f"refusing: {a.base} does not match the scope's target", file=sys.stderr)
        return 2
    with httpx.Client(base_url=a.base, timeout=10) as c:
        if a.phase == "recon":
            res = run_recon(c, scope, Path(a.out))
            print(f"operations: {len(res['operations'])}")
        else:
            res = run_attack(c, a.base, scope, Path(a.out), a.campaign, json.loads(Path(a.plan).read_text()))
            print(f"probed: {res['probed']} confirmed: {len(res['confirmed'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
