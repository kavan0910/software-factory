"""Routes and HTTP calls in JavaScript and TypeScript, read as text (there is no parser here, and none is needed).

First comments and the insides of strings are blanked, so brackets can be paired; then calls are looked at one by one.
Routes: Express and what looks like it (Fastify, Hono, Koa's router).
Calls: fetch, axios, ky and the like, and the small wrapper most frontends put around them:

    export async function request<T>(path, options) { return fetch(`${BASE}/api${path}`, ...) }
    request<User>("/auth/me")                          # is GET /api/auth/me

Every pattern has a bounded length and every bracket is paired once, so a hostile file costs no more than a long one.
"""

from __future__ import annotations

import bisect
import posixpath
import re
import time
from dataclasses import dataclass

from ..redteam.surface import JS_SERVER
from .paths import ANY, METHODS, Call, Route, clean
from .python_code import url

# Each alternative ends at the end of the text at the latest, so nothing here is ever tried twice.
_SKIPPED = re.compile(
    r"//[^\n]*|/\*(?:.*?\*/|.*\Z)|'(?:[^'\\\n]|\\.)*+(?:'|(?=\n)|\\?\Z)|\"(?:[^\"\\\n]|\\.)*+(?:\"|(?=\n)|\\?\Z)"
    r"|`(?:[^`\\]|\\.)*+(?:`|\\?\Z)",
    re.S,
)
_ID = r"[A-Za-z_$][\w$]{0,60}"
_SITE = re.compile(rf"(?<![\w$.])((?:{_ID}\??\.){{0,3}}{_ID})\s{{0,3}}([(<])")
_FUNC = re.compile(
    rf"(?<![\w$.])(?:function\s{{1,3}})?({_ID})\s{{0,3}}(?:(?::[^=;(){{}}]{{0,80}})?[=:]\s{{0,5}}(?:async\s{{1,3}})?"
    rf"(?:function\s{{0,3}})?)?(?:<[^()<>]{{0,100}}>\s{{0,3}})?\("
)
_AFTER = re.compile(r"\s{0,5}(?::\s{0,3}[^=;{}()]{1,160})?\s{0,5}(=>|\{)")
_ONE_PARAM = re.compile(rf"(?<![\w$.])({_ID})\s{{0,3}}[=:]\s{{0,3}}(?:async\s{{1,3}})?({_ID})\s{{0,3}}=>")
_CONST = re.compile(rf"(?<![\w$.])(?:const|let|var)\s{{1,5}}({_ID})\s{{0,3}}(?::[^=;\n]{{0,80}})?=\s{{0,5}}")
_IMPORT = re.compile(r"(?<![\w$.])import\s{1,5}([\w$\s{},*]{1,1000}?)\s{0,5}from\s{0,5}(?=['\"])")
_REQUIRE = re.compile(
    rf"(?:const|let|var)\s{{1,5}}({_ID}|\{{[\w$\s,:]{{1,500}}\}})\s{{0,3}}=\s{{0,3}}require\(\s{{0,3}}(?=['\"])"
)
_EXPORTED = re.compile(rf"(?:module\.exports\s{{0,3}}=|export\s{{1,3}}default)\s{{1,3}}({_ID})\s{{0,3}}(?:;|\n|\Z)")
_METHOD_KEY = re.compile(r"(?<![\w$.])method(?=\s{0,3}[:,}])")
_KEYWORDS = {"if", "for", "while", "switch", "catch", "return", "function", "typeof", "await", "new", "constructor"}
_PATHY = re.compile(r"(?i)^(path|pathname|url|uri|endpoint|route|resource|href)$")
_ROUTER = re.compile(r"^(?:new\s+)?(?:express|fastify|Fastify|Hono|Router|express\.Router|KoaRouter)$")
_MADE_BY = re.compile(rf"(?:new\s{{1,3}})?({_ID}(?:\.{_ID})?)\s{{0,3}}(?:<[^()]{{0,100}}>)?\(")
SERVER_NAMES = {"app", "router", "server", "fastify"}
CLIENTS = {"axios", "ky", "got", "superagent", "$fetch", "ofetch"}
FETCHES = {"fetch", "window.fetch", "globalThis.fetch", "self.fetch", "$fetch", "ofetch"}
MAX_ARGS = 6000
MAX_SITES = 4000


@dataclass
class Wrapper:
    """A function whose caller gives (part of) the address."""

    at: int  # which argument is the address
    before: list[str | None]  # what the function puts in front of it
    method: str | int = "GET"  # the method, or which argument says it
    options: bool = False  # `method` is an argument holding {method: ...}, GET when it does not say


@dataclass
class Func:
    name: str
    params: list[str]
    start: int
    end: int


class File:
    def __init__(self, path: str, text: str):
        self.path, self.text = path, text
        self.strings: dict[int, int] = {}

        def blank(m: re.Match) -> str:
            s = m[0]
            if s[0] == "/":
                return " " * len(s)
            self.strings[m.start()] = m.end()
            return s[0] + " " * (len(s) - 2) + s[-1] if len(s) > 1 else s

        self.code = _SKIPPED.sub(blank, text)
        self.pairs: dict[int, int] = {}
        stack: list[tuple[str, int]] = []
        for m in re.finditer(r"[()\[\]{}]", self.code):
            if m[0] in "([{":
                stack.append((m[0], m.start()))
            elif stack and stack[-1][0] == {")": "(", "]": "[", "}": "{"}[m[0]]:
                self.pairs[stack.pop()[1]] = m.start()
        self.lines = [m.start() for m in re.finditer("\n", text)]
        self.consts = {m[1]: m.end() for m in _CONST.finditer(self.code)}
        self.funcs = self._funcs()
        self.starts = [f.start for f in self.funcs]
        made = set(self.starts)  # `function request(path)` looks like a call of it
        sites = (self._site(m) for m in _SITE.finditer(self.code))
        self.sites = [s for s in sites if s and s[1] not in made][:MAX_SITES]
        self.imports: dict[str, tuple[str, str]] = {}  # local name -> (where from, name there, "" for the default)
        for m in [*_IMPORT.finditer(self.code), *_REQUIRE.finditer(self.code)]:
            where = self.literal(m.end())
            if where:
                self._names(m[1], where)

    def _names(self, what: str, where: str) -> None:
        inside = re.search(r"\{([^{}]*)\}", what)
        for part in (inside[1] if inside else "").split(","):
            names = re.findall(r"[\w$]+", part.replace("type ", " "))
            if names:
                self.imports[names[-1]] = (where, names[0])
        first = re.match(rf"\s*(?:\*\s*as\s+)?({_ID})", what)
        if first:
            self.imports[first[1]] = (where, "")

    def line(self, at: int) -> int:
        return bisect.bisect_left(self.lines, at) + 1

    def literal(self, at: int) -> str | None:
        """The string that starts at this place, when it has nothing in it to work out."""
        end = self.strings.get(at)
        s = self.text[at + 1 : end - 1] if end else None
        return None if s is None or (self.text[at] == "`" and "${" in s) else s

    def split(self, start: int, end: int, sep: str = ",") -> list[tuple[int, int]]:
        """The parts between two places, cut at `sep` outside any bracket."""
        end = min(end, start + MAX_ARGS)
        out, at, i = [], start, start
        for m in re.finditer(rf"[{re.escape(sep)}(\[{{]", self.code[start:end]):
            p = start + m.start()
            if p < i:
                continue
            if m[0] == sep:
                out.append((at, p))
                at = i = p + 1
            else:
                i = self.pairs.get(p, end) + 1
        out.append((at, end))
        trimmed = []
        for a, b in out:
            chunk = self.code[a:b]
            a += len(chunk) - len(chunk.lstrip())
            if self.code[a:b].strip():
                trimmed.append((a, a + len(self.code[a:b].rstrip())))
        return trimmed

    def _site(self, m: re.Match) -> tuple[str, int, int] | None:
        """(what is called, where its arguments start, where they end)"""
        at = m.end() - 1
        if m[2] == "<":  # request<Page<Task>>( ... ): a type, or a comparison
            depth = 0
            for k in re.finditer(r"[<>();]", self.code[at : at + 300]):
                depth += {"<": 1, ">": -1}.get(k[0], 0)
                if k[0] in "();" and depth:
                    return None
                if depth == 0:
                    at += k.end()
                    break
            if self.code[at : at + 1] != "(":
                return None
        end = self.pairs.get(at)
        return (m[1].replace("?.", "."), at + 1, end) if end is not None else None

    def _funcs(self) -> list[Func]:
        out = []
        for m in _FUNC.finditer(self.code):
            if len(out) >= MAX_SITES:
                break
            end = self.pairs.get(m.end() - 1)
            after = _AFTER.match(self.code, end + 1) if end is not None and m[1] not in _KEYWORDS else None
            if after is None:
                continue
            params = []
            for a, b in self.split(m.end(), end):
                p = re.match(rf"(?:\.\.\.)?({_ID})", self.code[a:b])
                params.append(p[1] if p else "")
            out.append(Func(m[1], params, m.end(), self._body_end(after)))
        for m in _ONE_PARAM.finditer(self.code):
            after = re.compile(r"(=>)").search(self.code, m.start(2))
            out.append(Func(m[1], [m[2]], m.end(), self._body_end(after)))
        return sorted(out, key=lambda f: f.start)

    def _body_end(self, after: re.Match) -> int:
        at = after.end()
        if after[1] == "=>":
            at += len(self.code[at : at + 200]) - len(self.code[at : at + 200].lstrip())
        else:
            at -= 1
        if self.code[at : at + 1] == "{":
            return self.pairs.get(at, len(self.code))
        i, stop = at, min(len(self.code), at + MAX_ARGS)
        for m in re.finditer(r"[,;()\[\]{}]", self.code[at:stop]):
            p = at + m.start()
            if p < i:
                continue
            if m[0] in ",;)]}":
                return p
            i = self.pairs.get(p, stop) + 1
        return stop

    def around(self, at: int) -> Func | None:
        """The innermost named function around a place."""
        i = bisect.bisect_right(self.starts, at)
        return next((f for f in reversed(self.funcs[max(0, i - 40) : i]) if f.end >= at), None)

    def pieces(self, a: int, b: int, depth: int = 0) -> list[str | None]:
        """A string expression as parts; None is a part only known when the code runs, a parameter keeps its name as
        `\\0name`."""
        plus = self.split(a, b, "+") if "+" in self.code[a:b] else [(a, b)]
        if len(plus) > 1 and depth < 3:
            return [x for p in plus[:20] for x in self.pieces(*p, depth + 1)]
        if self.strings.get(a) == b:
            if self.text[a] != "`":
                return [self.text[a + 1 : b - 1]]
            out: list[str | None] = []
            for i, chunk in enumerate(re.split(r"\$\{([^{}]{0,200})\}", self.text[a + 1 : min(b - 1, a + 1000)])):
                out += [chunk] if i % 2 == 0 and chunk else [self._value(chunk, depth)] if i % 2 else []
            return out
        return [self._value(self.code[a:b], depth)]

    def _value(self, code: str, depth: int) -> str | None:
        name = code.strip()
        if not re.fullmatch(_ID, name):
            return None
        if name in self.consts and depth < 3:
            return self.literal(self.consts[name])
        return f"\0{name}"


class JavaScript:
    def __init__(self, texts: dict[str, str], until: float = float("inf")):
        self.files = {p: File(p, t) for p, t in texts.items() if time.monotonic() < until}
        self.unread = [p for p in texts if p not in self.files]
        self.server = any(JS_SERVER.search(f.text) for f in self.files.values())
        self._stems: dict[str, str] = {}
        for p in self.files:
            stem = re.sub(r"\.[cm]?[jt]sx?$", "", p)
            self._stems.setdefault(stem, p)
            if stem.endswith("/index"):
                self._stems.setdefault(stem.removesuffix("/index"), p)

    def _resolve(self, f: File, where: str) -> str | None:
        where = re.sub(r"\.[cm]?[jt]sx?$", "", where)
        if where.startswith("."):
            return self._stems.get(posixpath.normpath(posixpath.join(posixpath.dirname(f.path), where)))
        if where.startswith(("@/", "~/")):  # the usual alias of the source folder
            hits = [p for s, p in self._stems.items() if s.endswith("/" + where[2:]) or s == where[2:]]
            return hits[0] if len(hits) == 1 else None
        return None

    # -------------------------------------------------------------------------------------------- calls

    def calls(self) -> tuple[list[Call], list[tuple[str, int]]]:
        known: dict[tuple[str, str], Wrapper] = {}  # (file, name) -> what calling it means
        clients: dict[tuple[str, str], list[str | None]] = {}  # (file, axios instance) -> its base address
        for f in self.files.values():
            for name, a, b in f.sites:
                if name in ("axios.create", "ky.create", "ky.extend", "got.extend", "ofetch.create", "$fetch.create"):
                    holder = next((n for n, at in f.consts.items() if 0 <= a - at <= len(name) + 4), None)
                    if holder:
                        base = self._key(f, a, b, "baseURL", "prefixUrl", "prefix")
                        clients[f.path, holder] = [*(f.pieces(*base) if base else []), "/"] if base else []
        found: dict[tuple[str, int], Call | None] = {}
        for _ in range(3):  # a wrapper around a wrapper around fetch is as deep as it gets
            before = len(known)
            for f in self.files.values():
                for name, a, b in f.sites:
                    self._look(f, name, a, b, known, clients, found)
            if len(known) == before:
                break
        calls = [c for c in found.values() if c is not None]
        return calls, [(p, self.files[p].line(at)) for (p, at), c in found.items() if c is None]

    def _key(self, f: File, a: int, b: int, *names: str) -> tuple[int, int] | None:
        """Where the value of one of these keys is, in an object literal that starts at `a`."""
        if f.code[a : a + 1] != "{" or a not in f.pairs:
            return None
        for x, y in f.split(a + 1, f.pairs[a]):
            m = re.match(rf"({_ID})\s{{0,3}}:\s{{0,5}}", f.code[x:y])
            if m and m[1] in names:
                return x + m.end(), y
        return None

    def _callee(self, f: File, name: str, known: dict, clients: dict) -> tuple[Wrapper, list[str | None]] | None:
        def at(table: dict, short: str):
            if (f.path, short) in table:
                return table[f.path, short]
            where, there = f.imports.get(short, ("", ""))
            home = self._resolve(f, where) if where else None
            if home is None:
                return None
            if there:
                return table.get((home, there))
            hits = [v for (p, _), v in table.items() if p == home]  # its default export: only when there is one
            return hits[0] if len(hits) == 1 else None

        if name in FETCHES:
            return Wrapper(0, [], 1, options=True), []
        head, _, verb = name.rpartition(".")
        head = head.removeprefix("this.")
        is_client = head in CLIENTS and head not in f.imports or head and f.imports.get(head, ("",))[0] in CLIENTS
        base = [] if is_client else at(clients, head) if head else None
        if base is not None and verb.lower() in METHODS:
            return Wrapper(0, [], verb.upper()), base
        if base is not None and verb == "request":
            return Wrapper(0, [], ANY), base
        if name in CLIENTS or not head and at(clients, verb) is not None:
            return Wrapper(0, [], 1, options=True), at(clients, verb) or []
        w = at(known, name)
        if w is None and head and "." not in head:  # http.get("/x"), where `http` holds the wrappers
            where = f.imports.get(head, ("", ""))[0]
            home = f.path if head == "this" or head in f.consts else self._resolve(f, where) if where else None
            w = known.get((home, verb)) if home else None
        return (w, []) if w else None

    def _look(self, f: File, name: str, a: int, b: int, known: dict, clients: dict, found: dict) -> None:
        hit = self._callee(f, name, known, clients)
        if hit is None:
            return
        w, base = hit
        args = f.split(a, b)
        if w.at >= len(args):
            return
        x, y = args[w.at]
        config = self._key(f, x, y, "url")  # axios({ url, method })
        parts = [*base, *w.before, *f.pieces(*(config or (x, y)))]
        if config:
            method: str | int | None = self._method(f, x, y, None)
        elif isinstance(w.method, str):
            method = w.method
        elif w.method >= len(args):
            method = "GET" if w.options else ANY
        else:
            method = self._method(f, *args[w.method], w)
        fn = f.around(a)
        params = fn.params if fn else []
        for i, p in enumerate(parts):  # is the address, or the end of it, for the caller of this function to give?
            if not (p and p[0] == "\0" and p[1:] in params):
                continue
            last = next((q for q in reversed(parts[:i]) if q), "")
            if last.endswith("/") and not _PATHY.match(p[1:]):
                continue  # `/tasks/${id}`: a part of the address, not the address
            before = [None if q and q[0] == "\0" else q for q in parts[:i]]
            spec, options = self._passed_on(f, args, w, method, params)
            known.setdefault((f.path, fn.name), Wrapper(params.index(p[1:]), before, spec, options))
            found.pop((f.path, a), None)
            return
        got = url([None if p and p[0] == "\0" else p for p in parts])
        place = (f.path, a)
        if got is None:
            found.setdefault(place, None)
            return
        if re.search(r"\.(json|svg|png|wasm|txt|md|html|css|js)$", got[1]):
            return  # a file of the page itself
        found[place] = Call(method if isinstance(method, str) else ANY, got[1], f.path, f.line(a), got[0], got[2])

    @staticmethod
    def _passed_on(f: File, args: list, w: Wrapper, method, params: list[str]) -> tuple[str | int, bool]:
        """How a wrapper's caller says the method: fixed here, by an argument of its own, or inside its options."""
        if not isinstance(w.method, int) or w.method >= len(args):
            return (method if isinstance(method, str) else ANY), False
        x, y = args[w.method]
        said = f.code[x:y]
        if said in params:
            return params.index(said), True
        m = _METHOD_KEY.search(said)
        value = re.match(rf"\s*:\s*({_ID})", said[m.end() :]) if m else None
        named = value[1] if value else "method" if m and not re.match(r"\s*:", said[m.end() :]) else ""
        if named in params:
            return params.index(named), bool(value) and said[m.end() + value.end() :].lstrip()[:1] in (".", "?")
        spread = next((p for p in params if p and re.search(rf"\.\.\.\s*{re.escape(p)}(?![\w$])", said)), None)
        if not m and spread:
            return params.index(spread), True
        return (method if isinstance(method, str) else ANY), False

    def _method(self, f: File, x: int, y: int, w: Wrapper | None) -> str:
        """The method an argument says: a string, or {method: "POST"}; GET when an object leaves it out."""
        lit = f.literal(x) if f.strings.get(x) == y else None
        if lit is not None:
            return lit.upper() if lit.lower() in METHODS else ANY
        if f.code[x : x + 1] != "{":
            return ANY
        at = self._key(f, x, y, "method")
        if at is None:
            keys = [f.code[p:q] for p, q in f.split(x + 1, f.pairs.get(x, y))]
            return ANY if any(k.startswith("...") or k == "method" for k in keys) else "GET"
        lit = f.literal(at[0]) if f.strings.get(at[0]) == at[1] else None
        return lit.upper() if lit and lit.lower() in METHODS else ANY

    # -------------------------------------------------------------------------------------------- routes

    def routes(self) -> list[Route]:
        if not self.server:
            return []
        nodes: set[tuple[str, str]] = set()
        apps: set[tuple[str, str]] = set()
        for f in self.files.values():
            for name, at in f.consts.items():
                m = _MADE_BY.match(f.code, at)
                if m and _ROUTER.match(m[1]):
                    nodes.add((f.path, name))
                    if m[1] in ("express", "fastify", "Fastify", "Hono"):
                        apps.add((f.path, name))
        mounts: dict[tuple[str, str], list[tuple[tuple[str, str], str | None]]] = {}
        for f in self.files.values():
            for name, a, b in f.sites:
                on, _, verb = name.rpartition(".")
                if verb not in ("use", "register", "route") or not on:
                    continue
                args = f.split(a, b)
                prefix: str | None = ""
                if args and f.code[args[0][0]] in "'\"`":
                    prefix, args = f.literal(args[0][0]), args[1:]
                elif verb == "register" and len(args) > 1:
                    where = self._key(f, *args[1], "prefix")
                    prefix = f.literal(where[0]) if where else ""
                for x, y in args[:20]:
                    child = self._node(f, x, y, nodes)
                    if child:
                        mounts.setdefault(child, []).append(((f.path, on), prefix))
        everywhere = sorted({"", *(p for ms in mounts.values() for _, p in ms if p)})[:20]
        known: dict[tuple[str, str], list[tuple[str, bool]]] = {}

        def places(node: tuple[str, str]) -> list[tuple[str, bool]]:
            if node in known:
                return known[node]
            known[node] = [("", True)] if node in apps and node not in mounts else [(p, False) for p in everywhere]
            out = []
            for parent, at in mounts.get(node, [])[:20] if len(known) < 200 else []:
                for above, exact in places(parent):
                    out.append((f"{above}{at or ''}", exact and at is not None))
            known[node] = list(dict.fromkeys(out))[:20] or known[node]
            return known[node]

        out: list[Route] = []
        for f in self.files.values():
            for name, a, b in f.sites:
                on, _, verb = name.rpartition(".")
                node = (f.path, on)
                if node not in nodes and on not in SERVER_NAMES:
                    continue
                args = f.split(a, b)
                path = f.literal(args[0][0]) if args else None
                if path is None or not path.startswith(("/", "*")):
                    continue
                verbs = []
                if verb in (*METHODS, "all") and len(args) > 1:
                    verbs = [verb]
                elif verb == "route":  # router.route("/x").get(...).post(...)
                    at = b + 1
                    while m := re.compile(r"\s{0,40}\.\s{0,3}(\w{1,10})\s{0,3}\(").match(f.code, at):
                        verbs += [m[1]] if m[1] in (*METHODS, "all") else []
                        at = f.pairs.get(m.end() - 1, len(f.code)) + 1
                for v in verbs:
                    for at, exact in places(node):
                        method = ANY if v == "all" else v.upper()
                        out.append(Route(method, clean(f"{at}{path}"), f.path, f.line(a), "express", exact))
        return out

    def _node(self, f: File, x: int, y: int, nodes: set) -> tuple[str, str] | None:
        """The router an argument means: a variable, an import, or require("./routes/tasks")."""
        said = f.code[x:y]
        m = re.match(r"require\(\s{0,3}", said)
        if m:
            where, there = f.literal(x + m.end()) or "", ""
        elif re.fullmatch(_ID, said):
            if (f.path, said) in nodes:
                return f.path, said
            where, there = f.imports.get(said, ("", ""))
        else:
            return None
        home = self._resolve(f, where) if where else None
        if home is None:
            return None
        if (home, there) in nodes:
            return home, there
        told = _EXPORTED.search(self.files[home].code)
        if told and (home, told[1]) in nodes:
            return home, told[1]
        inside = [n for n in nodes if n[0] == home]
        # A plugin or `module.exports = (app) => {...}`: its routes hang on a parameter, by its usual name.
        return inside[0] if len(inside) == 1 else None if inside else (home, _param_name(self.files[home]))


def _param_name(f: File) -> str:
    used = {n.rpartition(".")[0] for n, _, _ in f.sites}
    return next((n for n in sorted(SERVER_NAMES) if n in used), "router")
