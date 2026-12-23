"""Turn a discovered operation into a proof document (Security Lab, phase 1).

The campaign's recon and probes find operations that take another user's object by id and answer when they should
not. This builds the declarative proof that steps.py runs: the victim makes an object, the attacker reaches it, and
the control is the attacker doing the same to their own object. One operation, one proof, one finding, so several
flaws are never merged into one.

It covers reading (GET) and changing (PATCH, PUT) another user's object by its id, and deleting it (DELETE). A
delete cannot be seen on the object itself, which is gone: the owner reads the object's collection instead and the
proof watches whether their secret disappeared. Creating under another user's parent (POST) is its own shape and is
not generated here. No exploit payloads: every request is well formed, and what makes it an attack is who sends it.
"""

from __future__ import annotations

import re

PARAM = re.compile(r"\{([a-z_]+)\}")
CWE = "CWE-639"
READS, WRITES, DELETES = ("GET",), ("PATCH", "PUT"), ("DELETE",)


def _object_action(scope: dict, param: str) -> str | None:
    """A scope action whose `save` fills `param` (e.g. create a task, saving its id as the path's {task_id})."""
    for name, act in (scope.get("actions") or {}).items():
        if param in (act.get("save") or {}):
            return name
    return None


def _needs(step: dict) -> set[str]:
    return set(PARAM.findall(str(step.get("path", "")) + str(step.get("body") or ""))) - {"secret", "marker", "run"}


def _make(scope: dict, who: str, name: str, save_as: str, body: dict | None = None) -> list[dict]:
    """The steps `who` runs to create one object with action `name`: its prerequisites first (a task needs a project
    to live in), each made by the same person, then the object itself, its id saved as `save_as`."""
    actions = scope["actions"]
    order: list[str] = []

    def visit(n: str, seen: tuple[str, ...]) -> None:
        if n in seen:
            raise ValueError(f"the scope's actions depend on each other in a loop: {' -> '.join((*seen, n))}")
        for var in sorted(_needs(actions[n])):
            dep = _object_action(scope, var)
            if dep is None:
                raise ValueError(f"no scope action saves {{{var}}}, which action {n!r} needs")
            visit(dep, (*seen, n))
        if n not in order:
            order.append(n)

    visit(name, ())
    steps = [{"as": who, "use": n} for n in order[:-1]]
    last: dict = {"as": who, "use": name, "save": {save_as: actions[name]["save"][_param_of(actions[name])]}}
    if body is not None:
        last["body"] = body
    return [*steps, last]


def _param_of(action: dict) -> str:
    [(param, _)] = action["save"].items()  # an object-making action saves exactly one id
    return param


def access_control_proof(op: dict, scope: dict) -> dict | None:
    """A proof that `op`, naming another user's object by id, is reachable without owning that object.

    `op` is {method, path, params}. Returns None (the campaign skips the op, it never guesses) when the path does not
    have exactly one id, the method is out of phase 1 or the scope, or the scope does not say how to make the object.
    """
    params = op.get("params") or PARAM.findall(op["path"])
    method = op["method"].upper()
    if len(params) != 1 or method not in READS + WRITES + DELETES or method not in scope.get("allowed_methods", []):
        return None
    param = params[0]
    make = _object_action(scope, param)
    if make is None:
        return None
    action = scope["actions"][make]
    field = scope.get("secret_field", "description")
    with_secret = {**(action.get("body") or {}), field: "{secret}"}  # keep the fields the object needs (a title)

    def at(who_var: str) -> str:
        return op["path"].replace("{" + param + "}", "{" + who_var + "}")

    look = {"as": "victim", "method": "GET", "path": at("victim"), "expect": {"body_contains": "{secret}"}}
    if method in DELETES:
        # A deleted object cannot be read back, so the owner watches its collection (the path that makes the object
        # is also where its kind is listed). The attacker's own object is created first, so the collection path's
        # parent id in context is the victim's at observation time.
        collection = action["path"]
        gone = {"expect": {"body_excludes": "{secret}"}}
        setup = [
            *_make(scope, "attacker", make, "mine"),
            *_make(scope, "victim", make, "victim", with_secret),
            # The owner sees their secret in the collection while the object exists. Without this, a collection that
            # never shows the field would make a refused delete look the same as one that went through.
            {"as": "victim", "method": "GET", "path": collection, "expect": {"body_contains": "{secret}"}},
        ]
        attack = [{"as": "attacker", "method": "DELETE", "path": at("victim")},
                  {"as": "victim", "method": "GET", "path": collection, **gone}]  # fmt: skip
        control = [{"as": "attacker", "method": "DELETE", "path": at("mine")},
                   {"as": "victim", "method": "GET", "path": collection, **gone}]  # fmt: skip
    elif method in WRITES:
        # PUT replaces the object, so it needs every field the object has; PATCH sends only what changes.
        def body(value: str) -> dict:
            return {**(action.get("body") or {}), field: value} if method == "PUT" else {field: value}

        setup = [
            *_make(scope, "victim", make, "victim"),
            # First prove the observation can see a change at all: the owner makes one and reads it back. Without
            # this, a route that answers 200 and quietly ignores the field would look like a route that refused.
            {"as": "victim", "method": method, "path": at("victim"), "body": body("{marker}")},
            {"as": "victim", "method": "GET", "path": at("victim"), "expect": {"body_contains": "{marker}"}},
            *_make(scope, "attacker", make, "mine"),
        ]
        attack = [{"as": "attacker", "method": method, "path": at("victim"), "body": body("{secret}")}, look]
        control = [{"as": "attacker", "method": method, "path": at("mine"), "body": body("{secret}")}, look]
    else:
        watch = {"expect": {"body_contains": "{secret}"}}
        setup = [
            *_make(scope, "victim", make, "victim", with_secret),
            # The owner reads their own object here first. If this route never shows the secret even to the person
            # it belongs to, the attack proves nothing, and the proof says inconclusive instead of "blocked".
            {"as": "victim", "method": "GET", "path": at("victim"), **watch},
            *_make(scope, "attacker", make, "mine"),
        ]
        attack = [{"as": "attacker", "method": "GET", "path": at("victim"), **watch}]
        control = [{"as": "attacker", "method": "GET", "path": at("mine"), **watch}]

    return {
        "version": 1,
        "class": "access-control",
        "op": f"{method} {op['path']}",
        "cwe": CWE,
        "setup": setup,
        "attack": attack,
        "control": control,
    }
