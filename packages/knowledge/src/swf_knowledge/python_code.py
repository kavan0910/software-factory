"""Routes and HTTP calls in Python, read from the syntax tree (never imported, never run).

Routes: FastAPI and Flask, with the prefix of every router they are mounted under. redteam/surface.py answers "which
operations might this change reach" and tries every prefix on every route; here one lost route must be told from
another, so the mounts are followed and only a router nobody mounts falls back to trying them all.
Calls: requests, httpx, aiohttp and locust.
"""

from __future__ import annotations

import ast
import re
import time
import warnings
from collections.abc import Iterator

from .paths import ANY, METHODS, Call, Route, clean, split_host

ROOTS = {"FastAPI": "fastapi", "Flask": "flask"}
ROUTERS = {"APIRouter": "fastapi", "Blueprint": "flask"}
SIMPLE = {"str", "int", "float", "bool", "UUID", "date", "datetime", "Decimal"}
SESSIONS = {"Client", "AsyncClient", "Session", "ClientSession"}
HTTP_LIBS = {"requests", "httpx", "aiohttp"}
MAX_PLACES = 20  # one router mounted in this many places is plenty
_WORTH_READING = re.compile(r"\b(fastapi|flask|requests|httpx|aiohttp|locust|BaseModel|SQLModel)\b")

Node = tuple[str, str]  # (file, the router's variable)


def parse(text: str) -> ast.Module | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            return ast.parse(text)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None


def _name(e: ast.AST | None) -> str:
    """The last word of a name: `api.router` and `router` are both "router"."""
    return e.attr if isinstance(e, ast.Attribute) else e.id if isinstance(e, ast.Name) else ""


def _kw(call: ast.Call, *names: str) -> ast.expr | None:
    return next((k.value for k in call.keywords if k.arg in names), None)


def _pieces(e: ast.AST | None, consts: dict[str, str], depth: int = 0) -> list[str | None]:
    """A string expression as its parts; None is a part only known when the code runs."""
    if isinstance(e, ast.Constant) and isinstance(e.value, str):
        return [e.value]
    if isinstance(e, ast.Name) and e.id in consts:
        return [consts[e.id]]
    if depth < 20 and isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
        return _pieces(e.left, consts, depth + 1) + _pieces(e.right, consts, depth + 1)
    if isinstance(e, ast.JoinedStr):
        out: list[str | None] = []
        for v in e.values:
            out += _pieces(v.value if isinstance(v, ast.FormattedValue) else v, consts, depth + 1)
        return out
    return [None]


def _text(e: ast.AST | None, consts: dict[str, str]) -> str | None:
    parts = _pieces(e, consts)
    return "".join(parts) if None not in parts else None


def url(parts: list[str | None]) -> tuple[str, str, bool] | None:
    """(host, path, loose) of a URL put together from parts, or None when nothing of the path can be read."""
    loose = False
    while parts and parts[0] is None:
        parts, loose = parts[1:], True
    text = "".join("{}" if p is None else p for p in parts)
    if text.endswith("{}") and re.search(r"[A-Za-z0-9}]\{\}$", text):
        text = text[:-2]  # "/tasks" + query: what follows a finished word is a query string
    if not text.strip("/{}"):
        return None
    host, path = split_host(text)
    path = clean(path)
    return (host, path, loose and not host) if path != "/" or not loose else None


class File:
    def __init__(self, path: str, tree: ast.Module):
        self.path, self.tree = path, tree
        self.nodes = list(ast.walk(tree))
        self.consts = {
            s.targets[0].id: s.value.value
            for s in tree.body
            if isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name)
            and isinstance(s.value, ast.Constant) and isinstance(s.value.value, str)
        }  # fmt: skip
        self.imports: dict[str, tuple[str, str]] = {}  # local name -> (module as a path, symbol or "")
        self.modules: set[str] = set()
        for n in self.nodes:
            if isinstance(n, ast.Import):
                for a in n.names:
                    self.modules.add(a.name.split(".")[0])
                    self.imports[a.asname or a.name.split(".")[0]] = (a.name.replace(".", "/"), "")
            elif isinstance(n, ast.ImportFrom):
                base = (n.module or "").replace(".", "/")
                if n.level:
                    up = path.split("/")[: -n.level]
                    base = "/".join([*up, *([base] if base else [])])
                else:
                    self.modules.add(base.split("/")[0])
                for a in n.names:
                    self.imports[a.asname or a.name] = (base, a.name)


class Python:
    def __init__(self, texts: dict[str, str], until: float = float("inf")):
        self.unread: list[str] = []
        self.files: dict[str, File] = {}
        for path, text in texts.items():
            if "class " not in text and not _WORTH_READING.search(text):
                continue
            tree = parse(text) if time.monotonic() < until else None
            if tree is None:
                self.unread.append(path)
                continue
            self.files[path] = File(path, tree)
        self._ends: dict[str, list[str]] = {}
        for p in self.files:
            stem = p.removesuffix(".py").removesuffix("/__init__")
            bits = stem.split("/")
            for i in range(max(0, len(bits) - 6), len(bits)):
                self._ends.setdefault("/".join(bits[i:]), []).append(p)
        self.classes = self._classes()

    def _module(self, path: str) -> str | None:
        hits = self._ends.get(path, []) if path else []
        return hits[0] if len(hits) == 1 else next((h for h in hits if h == f"{path}.py"), None)

    # -------------------------------------------------------------------------------------------- request bodies

    def _classes(self) -> dict[str, tuple[list[str], dict[str, bool]] | None]:
        """{class: (bases, {field: required})}; None for a name two files define, since which one is unknown."""
        out: dict[str, tuple[list[str], dict[str, bool]] | None] = {}
        for f in self.files.values():
            for c in (n for n in f.nodes if isinstance(n, ast.ClassDef)):
                fields = {}
                for s in c.body:
                    if not isinstance(s, ast.AnnAssign) or not isinstance(s.target, ast.Name):
                        continue
                    name, value = s.target.id, s.value
                    if name.startswith("_") or name == "model_config" or "ClassVar" in ast.dump(s.annotation)[:200]:
                        continue
                    required = value is None
                    if isinstance(value, ast.Call) and _name(value.func) == "Field":
                        required = self._no_default(value)
                        alias = _kw(value, "alias", "validation_alias")
                        name = _text(alias, f.consts) or name if alias is not None else name
                    fields[name] = required
                bases = [_name(b.value if isinstance(b, ast.Subscript) else b) for b in c.bases]
                out[c.name] = None if c.name in out else (bases, fields)
        return out

    @staticmethod
    def _no_default(call: ast.Call) -> bool:
        if _kw(call, "default", "default_factory") is not None:
            return False
        return not call.args or (isinstance(call.args[0], ast.Constant) and call.args[0].value is Ellipsis)

    def model(self, name: str, depth: int = 0) -> dict[str, bool] | None:
        """The fields of a pydantic model, its parents' first; None when it is not one the factory can read."""
        known = self.classes.get(name)
        if known is None or depth > 8:
            return None
        bases, own = known
        fields: dict[str, bool] = {}
        is_model = False
        for b in bases:
            if b in ("BaseModel", "SQLModel"):
                is_model = True
            elif (parent := self.model(b, depth + 1)) is not None:
                fields |= parent
                is_model = True
        return {**fields, **own} if is_model else None

    def _models_in(self, e: ast.AST | None) -> list[dict[str, bool]]:
        names = dict.fromkeys(_name(n) for n in ast.walk(e) if isinstance(n, ast.Name | ast.Attribute)) if e else []
        return [m for n in names if (m := self.model(n)) is not None]

    def _contract(self, fn, path: str, deco: ast.Call) -> tuple[list[str], list[str] | None]:
        """What a FastAPI route needs from its caller, and the fields it answers with."""
        a, needs, bodies = fn.args, [], []
        plain = [*a.posonlyargs, *a.args]
        pairs = list(zip(plain, [None] * (len(plain) - len(a.defaults)) + list(a.defaults), strict=True))
        pairs += list(zip(a.kwonlyargs, a.kw_defaults, strict=True))
        in_path = set(re.findall(r"\{(\w+)", path))
        for arg, default in pairs:
            hint, how = arg.annotation, ""
            annotated = isinstance(hint, ast.Subscript) and _name(hint.value) == "Annotated"
            if annotated and isinstance(hint.slice, ast.Tuple):
                how = next((_name(x.func) for x in hint.slice.elts[1:] if isinstance(x, ast.Call)), "")
                hint = hint.slice.elts[0]
            if isinstance(default, ast.Call):
                how = _name(default.func)
                required = self._no_default(default)
            else:
                required = default is None
            if arg.arg in in_path or how not in ("", "Query", "Body"):
                continue
            if _name(hint) in SIMPLE and how != "Body":
                needs += [f"query parameter {arg.arg}"] if required else []
            elif (fields := self.model(_name(hint))) is not None and required:
                if how == "Query":
                    needs += [f"query parameter {k}" for k, r in fields.items() if r]
                else:
                    bodies.append(fields)
        if len(bodies) == 1:  # several bodies are sent under their own names, which is a different shape
            needs += [f"field {k}" for k, r in bodies[0].items() if r]
        answer = self._models_in(_kw(deco, "response_model") or fn.returns)
        return sorted(needs), sorted({k for m in answer for k in m}) if answer else None

    # -------------------------------------------------------------------------------------------- routes

    def routes(self) -> list[Route]:
        nodes: dict[Node, tuple[str, str, bool]] = {}  # -> (its own prefix, framework, is the app)
        mounts: dict[Node, list[tuple[Node, str | None, bool]]] = {}  # child -> (parent, prefix, replaces its own)
        for f in self.files.values():
            for n in f.nodes:
                value = n.value if isinstance(n, ast.Assign | ast.AnnAssign) else None
                if isinstance(value, ast.Call) and (kind := _name(value.func)) in {**ROOTS, **ROUTERS}:
                    for target in n.targets if isinstance(n, ast.Assign) else [n.target]:
                        if _name(target):
                            prefix = _text(_kw(value, "prefix", "url_prefix"), f.consts) or ""
                            nodes[f.path, _name(target)] = (prefix, {**ROOTS, **ROUTERS}[kind], kind in ROOTS)
        for f in self.files.values():
            loops = {
                _name(n.target): n.iter.elts
                for n in f.nodes
                if isinstance(n, ast.For) and _name(n.target) and isinstance(n.iter, ast.Tuple | ast.List)
            }
            for n in f.nodes:
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
                    continue
                if n.func.attr not in ("include_router", "register_blueprint", "mount"):
                    continue
                parent = self._node(f, n.func.value, nodes)
                args = list(n.args)
                if n.func.attr == "mount":
                    prefix, child = (args[0], args[1]) if len(args) > 1 else (None, None)
                else:
                    prefix, child = _kw(n, "prefix", "url_prefix"), args[0] if args else None
                if parent is None or child is None:
                    continue
                at = "" if prefix is None else _text(prefix, f.consts)
                replaces = n.func.attr == "register_blueprint" and prefix is not None
                for ref in loops.get(_name(child), [child]) if isinstance(child, ast.Name) else [child]:
                    if (c := self._node(f, ref, nodes)) is not None:
                        mounts.setdefault(c, []).append((parent, at, replaces))
        everywhere = sorted({"", *(p for ms in mounts.values() for _, p, _ in ms if p)})[:MAX_PLACES]

        known: dict[Node, list[tuple[str, bool]]] = {}

        def places(node: Node) -> list[tuple[str, bool]]:
            if node in known:
                return known[node]
            own, _, app = nodes[node]
            if app and node not in mounts:
                known[node] = [("", True)]
                return known[node]
            known[node] = [(f"{p}{own}", False) for p in everywhere]  # nobody mounts it, or it mounts itself
            out = []
            for parent, at, replaces in mounts.get(node, [])[:MAX_PLACES] if len(known) < 200 else []:
                for above, exact in places(parent):
                    out.append((f"{above}{at or ''}{'' if replaces else own}", exact and at is not None))
            known[node] = list(dict.fromkeys(out))[:MAX_PLACES] or known[node]
            return known[node]

        out: list[Route] = []
        for f in self.files.values():
            for fn in f.nodes:
                if not isinstance(fn, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                for d in fn.decorator_list:
                    if not (isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)):
                        continue
                    methods = self._methods(d)
                    path = _text(d.args[0] if d.args else _kw(d, "path", "rule"), f.consts)
                    if not methods or path is None or (path and not path.startswith("/")):
                        continue
                    node = self._node(f, d.func.value, nodes)
                    if node is None and not (path and f.modules & {"fastapi", "flask"}):
                        continue
                    framework = nodes[node][1] if node else "fastapi" if "fastapi" in f.modules else "flask"
                    needs, gives = self._contract(fn, path, d) if framework == "fastapi" else ([], None)
                    for at, exact in places(node) if node else [(p, False) for p in everywhere]:
                        for m in methods:
                            full = clean(f"{at}{path}")
                            out.append(Route(m, full, f.path, d.lineno, framework, exact, needs, gives))
        return out

    @staticmethod
    def _methods(d: ast.Call) -> list[str]:
        if d.func.attr in METHODS:
            return [d.func.attr.upper()]
        if d.func.attr not in ("route", "api_route"):
            return []
        given = _kw(d, "methods")
        if given is None:
            return ["GET"]
        names = [str(getattr(e, "value", "")).upper() for e in getattr(given, "elts", [])]
        return [m for m in names if m.lower() in METHODS] or [ANY]

    def _node(self, f: File, e: ast.AST, nodes: dict) -> Node | None:
        """The router an expression means: a variable here, or `module.router`, or one imported by name."""
        if isinstance(e, ast.Name):
            if (f.path, e.id) in nodes:
                return f.path, e.id
            base, symbol = f.imports.get(e.id, ("", ""))
            home = self._module(base)
            return (home, symbol) if home and (home, symbol) in nodes else None
        if isinstance(e, ast.Attribute) and isinstance(e.value, ast.Name):
            if (f.path, e.attr) in nodes and e.value.id == "self":
                return f.path, e.attr
            base, symbol = f.imports.get(e.value.id, ("", ""))
            home = self._module(f"{base}/{symbol}".strip("/"))
            return (home, e.attr) if home and (home, e.attr) in nodes else None
        return None

    # -------------------------------------------------------------------------------------------- calls

    def calls(self) -> tuple[list[Call], list[tuple[str, int]]]:
        """(the HTTP calls, the places of those whose address is only known when the code runs)."""
        out, unread = [], []
        for f in self.files.values():
            if not f.modules & (HTTP_LIBS | {"locust"}):
                continue
            sessions = dict(self._sessions(f))
            for n in f.nodes:
                if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)):
                    continue
                on, verb = _name(n.func.value), n.func.attr
                direct = isinstance(n.func.value, ast.Name) and f.imports.get(on, ("", ""))[0] in HTTP_LIBS
                if not direct and on not in sessions and not ("locust" in f.modules and on == "client"):
                    continue
                args = list(n.args)
                if verb == "request":
                    method = _text(args.pop(0) if args else _kw(n, "method"), f.consts)
                    method = method.upper() if method and method.lower() in METHODS else ANY
                elif verb in METHODS:
                    method = verb.upper()
                else:
                    continue
                target = args[0] if args else _kw(n, "url")
                base = sessions.get(on, []) if not direct else []
                got = url([*base, *_pieces(target, f.consts)])
                if got is None:
                    unread.append((f.path, n.lineno))
                    continue
                out.append(Call(method, got[1], f.path, n.lineno, got[0], got[2]))
        return out, unread

    @staticmethod
    def _sessions(f: File) -> Iterator[tuple[str, list[str | None]]]:
        """Names that hold an HTTP client, with the address it was opened on."""
        for n in f.nodes:
            made: list[tuple[ast.AST, ast.AST | None]] = []
            if isinstance(n, ast.Assign):
                made = [(t, n.value) for t in n.targets]
            elif isinstance(n, ast.AnnAssign):
                made = [(n.target, n.value)]
            elif isinstance(n, ast.With | ast.AsyncWith):
                made = [(i.optional_vars, i.context_expr) for i in n.items if i.optional_vars is not None]
            for target, value in made:
                if isinstance(value, ast.Call) and _name(value.func) in SESSIONS and _name(target):
                    base = _kw(value, "base_url")
                    yield _name(target), [*_pieces(base, f.consts), "/"] if base is not None else []
