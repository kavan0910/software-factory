"""What one commit of a repo serves, calls and depends on.

Detected facts come from the code; `.factory/system.yaml` in the repo states what the code cannot say (its purpose, its
owner, what it depends on) and corrects the detection. Every fact keeps which of the two it is. A framework or a
language the factory cannot read is listed as unknown: the caller must never take it for "serves nothing".

    # .factory/system.yaml
    purpose: Keeps people's tasks and projects
    owner: "@acme/tasks"
    kind: service
    depends_on: [billing-api]
    hosts: [tasks.acme.com]                  # other repos call it by these names
    serves: ["GET /internal/export"]         # a route the factory missed
    not_serves: ["GET /old"]                 # one it only thinks is there
    calls: ["POST /v1/charges"]
    not_calls: []

Everything here is untrusted input: sizes are capped, YAML may hold no aliases and no deep nesting, and a file that
breaks a rule is left out with a note.
"""

from __future__ import annotations

import json
import re
import time
import tomllib
from dataclasses import asdict, dataclass, field
from typing import Annotated, Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError
from swf_base.code import SKIP
from swf_base.source import Source
from swf_records import load

from .js_code import JavaScript
from .paths import ANY, METHODS, Call, Route, clean, split_host
from .python_code import Python

VERSION = 2  # raise it when detection changes, so every repo is read again
SYSTEM_FILE = ".factory/system.yaml"
MAX_ROUTES, MAX_CALLS, MAX_NAMES = 1500, 2500, 400
SCAN_S = 30  # for one repo's code; it is read between two steps of the line
CODE = re.compile(r"\.(py|[cm]?[jt]sx?)$")
NOT_READ = {
    "go": "Go", "java": "Java", "kt": "Kotlin", "rb": "Ruby", "php": "PHP", "cs": "C#", "rs": "Rust", "ex": "Elixir",
    "scala": "Scala", "swift": "Swift", "dart": "Dart", "vue": "Vue files", "svelte": "Svelte files",
}  # fmt: skip
SERVERS_NOT_READ = {
    "django": "Django", "tornado": "Tornado", "sanic": "Sanic", "falcon": "Falcon", "bottle": "Bottle",
    "pyramid": "Pyramid", "litestar": "Litestar", "@nestjs/core": "NestJS", "next": "Next.js", "@hapi/hapi": "hapi",
    "restify": "Restify", "@trpc/server": "tRPC", "graphql": "GraphQL", "@apollo/server": "GraphQL",
    "strawberry-graphql": "GraphQL", "grpcio": "gRPC", "@grpc/grpc-js": "gRPC", "nuxt": "Nuxt",
    "@remix-run/node": "Remix",
}  # fmt: skip
WEB = {"react", "vue", "svelte", "@angular/core", "preact", "solid-js", "next", "nuxt"}


@dataclass
class Facts:
    routes: list[Route] = field(default_factory=list)  # from the code
    documented: list[Route] = field(default_factory=list)  # from an OpenAPI file, which can be out of date
    calls: list[Call] = field(default_factory=list)
    unread_calls: list[tuple[str, int]] = field(default_factory=list)
    provides: list[str] = field(default_factory=list)  # package names
    needs: list[str] = field(default_factory=list)
    kind: str = ""
    purpose: str = ""
    owner: str = ""
    declared: dict = field(default_factory=dict)
    unknown_servers: list[str] = field(default_factory=list)
    unknown_languages: list[str] = field(default_factory=list)
    unread_files: list[str] = field(default_factory=list)  # code nobody read: nothing in it is gone, only unseen
    notes: list[str] = field(default_factory=list)

    @property
    def gaps(self) -> list[str]:
        return [*self.unknown_servers, *self.unknown_languages]

    def as_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------------------------------------ hostile YAML and JSON

MAX_DEPTH, MAX_EVENTS = 40, 200_000
_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_yaml(text: str) -> Any:
    """YAML as plain data. Its events are counted before anything is built: an alias can make a small file huge, and
    deep nesting can exhaust the stack."""
    depth = 0
    try:
        for i, e in enumerate(yaml.parse(text, Loader=_LOADER)):
            if isinstance(e, yaml.AliasEvent):
                raise ValueError("YAML aliases are not read")
            depth += isinstance(e, yaml.CollectionStartEvent) - isinstance(e, yaml.CollectionEndEvent)
            if depth > MAX_DEPTH or i > MAX_EVENTS:
                raise ValueError("too deep or too long")
        return yaml.load(text, Loader=_LOADER)  # noqa: S506 - a safe loader
    except (yaml.YAMLError, RecursionError) as e:
        raise ValueError(f"not valid YAML ({type(e).__name__})") from None


def safe_json(text: str) -> Any:
    try:
        return json.loads(text)
    except RecursionError:
        raise ValueError("too deep") from None


def _dict(v: Any) -> dict:
    return v if isinstance(v, dict) else {}


def _list(v: Any) -> list:
    return v if isinstance(v, list) else []


def line_of_text(v: Any, limit: int = 300) -> str:
    """Text from a repo on one line, with nothing in it that a table, a comment or a terminal would act on."""
    s = "".join(c if c.isprintable() else " " for c in str(v or ""))
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


# ------------------------------------------------------------------------------------------------ .factory/system.yaml

Name = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120, pattern=r"^[^\x00-\x1f`|<>]+$")
]
Op = Annotated[str, StringConstraints(strip_whitespace=True, max_length=320, pattern=r"^([A-Za-z]{3,7} )?/[^\s`|]*$")]


class Declared(BaseModel):
    model_config = ConfigDict(extra="forbid")
    purpose: str = Field("", max_length=600)
    owner: str = Field("", max_length=120)
    kind: str = Field("", max_length=40)
    depends_on: list[Name] = Field([], max_length=50)
    provides: list[Name] = Field([], max_length=50)
    hosts: list[Name] = Field([], max_length=20)
    serves: list[Op] = Field([], max_length=300)
    not_serves: list[Op] = Field([], max_length=300)
    calls: list[Op] = Field([], max_length=300)
    not_calls: list[Op] = Field([], max_length=300)


def parse_op(op: str) -> tuple[str, str]:
    """("GET", "/x") from "GET /x"; a bare path means every method."""
    method, _, path = op.strip().rpartition(" ")
    method = method.strip().upper()
    return (method if method.lower() in METHODS else ANY), clean(split_host(path)[1])


def _declared(text: str | None, facts: Facts) -> Declared:
    if text is None:
        return Declared()
    try:
        doc = safe_yaml(text) or {}
        if isinstance(doc, dict) and "schema" in doc:  # a component record, which another tool may have written
            load(doc, "component")
            doc = {k: v for k, v in doc.items() if k in Declared.model_fields}
        return Declared.model_validate(doc)
    except ValidationError as e:
        first = e.errors()[0]
        why = f"{'.'.join(str(x) for x in first['loc'])}: {first['msg']}"
    except ValueError as e:
        why = str(e)
    facts.notes.append(f"{SYSTEM_FILE} was not used: {line_of_text(why, 200)}")
    return Declared()


# ------------------------------------------------------------------------------------------------ OpenAPI


def _fields(schema: Any, doc: dict, depth: int = 0) -> tuple[list[str], list[str]]:
    """(required, all) field names of a schema: through $ref, allOf and the items of a list."""
    schema = _dict(schema)
    ref = schema.get("$ref")
    if isinstance(ref, str) and depth < 6:
        at: Any = doc
        for part in ref.removeprefix("#/").split("/"):
            at = _dict(at).get(part)
        return _fields(at, doc, depth + 1)
    if depth < 6 and "items" in schema:
        return _fields(schema["items"], doc, depth + 1)
    required = [str(x) for x in _list(schema.get("required"))[:200]]
    names = [str(k) for k in list(_dict(schema.get("properties")))[:200]]
    for part in _list(schema.get("allOf"))[:10] if depth < 6 else []:
        r, n = _fields(part, doc, depth + 1)
        required, names = required + r, names + n
    return required, names


def openapi(doc: Any, file: str) -> list[Route]:
    doc, out = _dict(doc), []
    if not ("openapi" in doc or "swagger" in doc):
        return []
    server = _dict(next(iter(_list(doc.get("servers"))), {})).get("url") or doc.get("basePath") or ""
    base = split_host(str(server))[1] if server else ""
    for path, item in list(_dict(doc.get("paths")).items())[:MAX_ROUTES]:
        item = _dict(item)
        for method, op in item.items():
            if str(method).lower() not in METHODS or len(out) >= MAX_ROUTES:
                continue
            op, needs = _dict(op), []
            for p in [*_list(item.get("parameters")), *_list(op.get("parameters"))][:100]:
                p = _dict(p)
                if p.get("in") == "query" and p.get("required") is True:
                    needs.append(f"query parameter {line_of_text(p.get('name'), 60)}")
            body = next(iter(_dict(_dict(op.get("requestBody")).get("content")).values()), {})
            needs += [f"field {line_of_text(x, 60)}" for x in _fields(_dict(body).get("schema"), doc)[0]]
            gives = None
            for code, answer in _dict(op.get("responses")).items():
                if str(code).startswith("2"):
                    answer = _dict(answer)
                    content = next(iter(_dict(answer.get("content")).values()), answer)
                    gives = sorted({line_of_text(x, 60) for x in _fields(_dict(content).get("schema"), doc)[1]}) or None
                    break
            full = clean(f"{base}/{path}")
            out.append(Route(str(method).upper(), full, file, 0, "openapi", True, sorted(needs), gives))
    return out


# ------------------------------------------------------------------------------------------------ manifests and owners


def _requirement(line: Any) -> str:
    m = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9._-]{0,100})", str(line))
    return m[1].lower() if m else ""


def _manifest(name: str, text: str, facts: Facts, about: list[str]) -> None:
    if name == "package.json":
        d = _dict(safe_json(text))
        facts.provides.append(line_of_text(d.get("name"), 120))
        about.append(line_of_text(d.get("description")))
        for k in ("dependencies", "peerDependencies"):
            facts.needs += [line_of_text(x, 120) for x in list(_dict(d.get(k)))[:MAX_NAMES]]
    elif name == "pyproject.toml":
        d = _dict(tomllib.loads(text))
        project, poetry = _dict(d.get("project")), _dict(_dict(d.get("tool")).get("poetry"))
        facts.provides.append(line_of_text(project.get("name") or poetry.get("name"), 120))
        about.append(line_of_text(project.get("description") or poetry.get("description")))
        facts.needs += [_requirement(x) for x in _list(project.get("dependencies"))[:MAX_NAMES]]
        facts.needs += [_requirement(x) for x in list(_dict(poetry.get("dependencies")))[:MAX_NAMES] if x != "python"]
    elif name == "requirements.txt":
        facts.needs += [_requirement(x) for x in text.splitlines()[:MAX_NAMES] if x.strip()[:1] not in ("#", "-", "")]
    elif name == "go.mod":
        module = re.search(r"^module\s+(\S{1,200})", text, re.M)
        facts.provides.append(line_of_text(module[1], 200) if module else "")
        needs = re.findall(r"^\s*(?:require\s+)?([\w.-]+\.[\w-]+/\S{1,200})\s+v\d", text[:100_000], re.M)
        facts.needs += [line_of_text(x, 200) for x in needs[:MAX_NAMES]]


def _owner(text: str) -> str:
    """Who owns everything, per CODEOWNERS: the last rule for the whole repo wins."""
    who = ""
    for line in text.splitlines()[:2000]:
        rule, _, rest = line.split("#", 1)[0].strip().partition(" ")
        if rule in ("*", "/", "/*", "**", "/**") and rest.strip():
            who = rest
    return line_of_text(who, 120)


def _first_words(readme: str) -> str:
    """The first ordinary paragraph of a README."""
    for block in re.split(r"\n\s*\n", readme[:6000]):
        s = block.strip()
        if s and s[0] not in "#<![|`>-*=" and len(s) > 20:
            return line_of_text(re.sub(r"\[([^\]]{1,200})\]\([^)]{0,300}\)", r"\1", s))
    return ""


MANIFESTS = ("package.json", "pyproject.toml", "requirements.txt", "go.mod")


def scan(src: Source) -> Facts:
    facts = Facts()
    files = [f for f in src.files if not SKIP.search(f)]
    base = lambda f: f.rsplit("/", 1)[-1]  # noqa: E731
    owners = [f for f in (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS") if f in src]
    readmes = [f for f in src.files if "/" not in f and f.lower().startswith("readme")][:1]
    manifests = sorted((f for f in files if base(f) in MANIFESTS), key=lambda f: f.count("/"))[:60]
    apis = [f for f in files if re.search(r"(?i)(openapi|swagger)[^/]*\.(json|ya?ml)$", f)][:20]
    small = src.read([*owners, *readmes, *manifests, *([SYSTEM_FILE] if SYSTEM_FILE in src else [])], 200_000)
    small |= src.read(apis, 2_000_000)
    code = src.read([f for f in files if CODE.search(f) and not f.endswith((".min.js", ".d.ts"))])

    about: list[str] = []
    for f in manifests:
        try:
            _manifest(base(f), small.get(f, ""), facts, about)
        except (ValueError, RecursionError):
            facts.notes.append(f"{line_of_text(f, 120)} could not be read")
    for f in apis:
        try:
            text = small.get(f, "{}")
            facts.documented += openapi(safe_json(text) if f.endswith(".json") else safe_yaml(text), f)
        except (ValueError, RecursionError):
            facts.notes.append(f"{line_of_text(f, 120)} could not be read")

    until = time.monotonic() + SCAN_S
    py = Python({f: t for f, t in code.items() if f.endswith(".py")}, until)
    js = JavaScript({f: t for f, t in code.items() if not f.endswith(".py")}, until)
    if py.unread or js.unread:
        facts.notes.append(f"{len(py.unread) + len(js.unread)} code files could not be parsed, or there was no time to")
    facts.unread_files = [*src.unread, *py.unread, *js.unread]
    calls, facts.unread_calls = map(list, py.calls())
    more, unread = js.calls()
    facts.unread_calls += unread
    facts.routes = list({(r.key, r.file, r.line): r for r in [*py.routes(), *js.routes()]}.values())
    facts.calls = [*calls, *more]
    for what, limit in (("routes", MAX_ROUTES), ("calls", MAX_CALLS)):
        if len(getattr(facts, what)) > limit:
            facts.notes.append(f"only the first {limit} {what} were kept")
            setattr(facts, what, getattr(facts, what)[:limit])

    facts.provides = sorted({x for x in facts.provides if x})
    facts.needs = sorted({x for x in facts.needs if x})[:MAX_NAMES]
    facts.unknown_servers = sorted({SERVERS_NOT_READ[x] for x in facts.needs if x in SERVERS_NOT_READ})
    if any("BaseHTTPRequestHandler" in t for f, t in code.items() if f.endswith(".py")):
        facts.unknown_servers.append("http.server")
    facts.unknown_languages = sorted({NOT_READ[e] for f in files if (e := f.rsplit(".", 1)[-1]) in NOT_READ})

    say = _declared(small.get(SYSTEM_FILE), facts)
    facts.declared = {k: v for k, v in say.model_dump().items() if v}
    facts.provides = list(dict.fromkeys([*facts.provides, *say.provides]))
    web = bool(WEB & set(facts.needs))
    served = facts.routes or facts.documented
    guess = "service and web app" if served and web else "service" if served else "web app" if web else ""
    facts.kind = line_of_text(say.kind, 40) or guess or ("library" if facts.provides else "")
    facts.owner = line_of_text(say.owner, 120) or next((o for f in owners if (o := _owner(small.get(f, "")))), "")
    facts.purpose = (
        line_of_text(say.purpose, 600)
        or next((a for a in about if a), "")
        or next((w for f in readmes if (w := _first_words(small.get(f, "")))), "")
    )
    facts.notes += src.notes
    return facts
