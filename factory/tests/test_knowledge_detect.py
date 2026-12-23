"""What the factory reads out of a repo: routes, calls, declarations, and hostile files (knowledge/detect.py)."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from swfactory.knowledge import detect, paths
from swfactory.knowledge.js_code import JavaScript
from swfactory.knowledge.python_code import Python
from swfactory.knowledge.source import Source, export


def commit(path: Path, files: dict[str, str | bytes]) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git = lambda *a: subprocess.run(["git", *a], cwd=path, check=True, capture_output=True)  # noqa: E731
    if not (path / ".git").exists():
        git("init", "-q", "-b", "main")
    for rel, body in files.items():
        (path / rel).parent.mkdir(parents=True, exist_ok=True)
        (path / rel).write_bytes(body.encode() if isinstance(body, str) else body)
    git("add", "-A")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "x")
    return path


def read(tmp_path, files) -> detect.Facts:
    return detect.scan(Source(commit(tmp_path / "r", files), "HEAD"))


def ops(items) -> set[str]:
    return {i.op for i in items}


FASTAPI = {
    "app/__init__.py": "",
    "app/main.py": (
        "from fastapi import FastAPI\nfrom app.routers import tasks, users\nfrom app.admin import router as admin\n"
        "app = FastAPI()\nfor r in (tasks.router, users.router):\n    app.include_router(r, prefix='/api')\n"
        "app.include_router(admin, prefix='/admin')\n@app.get('/health')\ndef health(): ...\n"
    ),
    "app/routers/__init__.py": "",
    "app/routers/tasks.py": (
        "from fastapi import APIRouter\nfrom app.models import TaskIn, TaskOut\nrouter = APIRouter(prefix='/tasks')\n"
        "@router.get('/{task_id}', response_model=TaskOut)\ndef one(task_id: int, verbose: bool = False): ...\n"
        "@router.post('')\ndef make(body: TaskIn, team: str) -> TaskOut: ...\n"
    ),
    "app/routers/users.py": "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/me')\ndef me(): ...\n",
    "app/admin.py": "from fastapi import APIRouter\nrouter = APIRouter()\n@router.delete('/me')\ndef me(): ...\n",
    "app/models.py": (
        "from pydantic import BaseModel, Field\nclass Base(BaseModel):\n    title: str\n"
        "class TaskIn(Base):\n    note: str | None = None\n    size: int = Field(ge=1)\n"
        "class TaskOut(Base):\n    id: int\n"
    ),
}


def test_fastapi_routes_have_the_prefix_of_the_router_they_hang_on(tmp_path):
    f = read(tmp_path, FASTAPI)
    # surface.py tries every prefix on every route; here /admin/tasks must not exist, or a lost route would hide
    assert ops(f.routes) == {
        "GET /api/tasks/{task_id}", "POST /api/tasks", "GET /api/me", "DELETE /admin/me", "GET /health",
    }  # fmt: skip
    assert all(r.exact for r in f.routes) and f.kind == "service"
    make = next(r for r in f.routes if r.method == "POST")
    assert make.needs == ["field size", "field title", "query parameter team"] and make.gives == ["id", "title"]


def test_a_router_nobody_mounts_is_marked_as_a_guess():
    text = "from fastapi import APIRouter\nrouter = APIRouter()\n@router.get('/x')\ndef x(): ...\n"
    r = Python({"a.py": text}).routes()
    assert [(x.op, x.exact) for x in r] == [("GET /x", False)]


def test_routers_that_mount_each_other_end():
    text = "from fastapi import APIRouter\n" + "".join(f"r{i} = APIRouter()\n" for i in range(60))
    text += "".join(f"r{i}.include_router(r{(i + k) % 60}, prefix='/{k}')\n" for i in range(60) for k in (1, 2, 3))
    text += "@r0.get('/x')\ndef x(): ...\n"
    began = time.monotonic()
    assert Python({"a.py": text}).routes() and time.monotonic() - began < 2


def test_flask_routes():
    text = (
        "from flask import Flask, Blueprint\napp = Flask(__name__)\nbp = Blueprint('b', __name__, url_prefix='/old')\n"
        "@app.route('/a/<int:id>', methods=['GET', 'POST'])\ndef a(id): ...\n@bp.route('/b')\ndef b(): ...\n"
        "@bp.put('/c')\ndef c(): ...\napp.register_blueprint(bp, url_prefix='/new')\n"
    )
    assert ops(Python({"a.py": text}).routes()) == {"GET /a/<int:id>", "POST /a/<int:id>", "GET /new/b", "PUT /new/c"}


def test_express_routes_through_required_and_imported_routers():
    js = JavaScript({
        "src/app.js": (
            "const express = require('express');\nconst tasks = require('./routes/tasks');\nconst app = express();\n"
            "// app.get('/commented', x)\napp.use(express.json());\napp.use('/api/tasks', auth, tasks);\n"
            "app.use('/v2', require('./routes/v2'));\napp.get('/health', (req, res) => res.json({ ok: true }));\n"
        ),
        "src/routes/tasks.js": (
            "const { Router } = require('express');\nconst router = Router();\nrouter.get('/:id', show);\n"
            "router.route('/').get(list).post(json(), create);\nmodule.exports = router;\n"
        ),
        "src/routes/v2.js": (
            "const express = require('express')\nconst r = express.Router()\nr.all('/any', h)\nmodule.exports = r\n"
        ),
    })  # fmt: skip
    routes = js.routes()
    assert ops(routes) == {
        "GET /health", "GET /api/tasks/:id", "GET /api/tasks", "POST /api/tasks", "* /v2/any",
    }  # fmt: skip
    assert all(r.exact for r in routes)


def test_calls_through_fetch_axios_and_a_wrapper():
    js = JavaScript({
        "src/api/client.ts": (
            "const BASE = import.meta.env.VITE_API ?? '';\n"
            "export async function request<T>(path: string, options: Options = {}): Promise<T> {\n"
            "  const r = await fetch(`${BASE}/api${path}${qs(options.query)}`, { method: options.method ?? 'GET' });\n"
            "  return r.json();\n}\nexport const del = (path: string) => request<void>(path, { method: 'DELETE' });\n"
        ),
        "src/http.ts": "import axios from 'axios';\nexport const http = axios.create({ baseURL: '/v1' });\n",
        "src/page.tsx": (
            "import { request, del as remove } from './api/client';\nimport { http } from '@/http';\n"
            "request<Page<Task>>(`/tasks/${id}/notes`, { query: { ...filters } });\nremove(`/tasks/${id}`);\n"
            "request('/tasks', { method: 'POST', body });\nhttp.get(`users/${u.id}`);\n"
            "fetch('/plain?x=1');\nfetch('https://api.example.com/v3/things', { method: 'PUT' });\n"
            "fetch(makeUrl());\nrequest('/tasks', { ...rest });\nfetch('/logo.svg');\n"
        ),
    })  # fmt: skip
    calls, unread = js.calls()
    assert ops(calls) == {
        "GET /api/tasks/{}/notes", "DELETE /api/tasks/{}", "POST /api/tasks", "GET /v1/users/{}", "GET /plain",
        "PUT /v3/things", "* /api/tasks",
    }  # fmt: skip
    assert next(c for c in calls if c.path == "/v3/things").host == "api.example.com"
    assert unread == [("src/page.tsx", 9)]  # an address made at run time is said to be unread, not left out


def test_calls_from_python():
    text = (
        "import httpx, requests\nBASE = 'http://localhost:8000'\nrequests.get(f'{BASE}/api/tasks/{tid}')\n"
        "httpx.request('PATCH', settings.url + '/api/me')\n"
        "with httpx.Client(base_url='http://tasks.internal/api') as c:\n    c.delete(f'/x/{i}')\n    c.get(where)\n"
        "cache.get('/not-a-call')\n"
    )
    calls, unread = Python({"a.py": text}).calls()
    assert [(c.op, c.host, c.loose) for c in calls] == [
        ("GET /api/tasks/{}", "", False), ("PATCH /api/me", "", True), ("DELETE /api/x/{}", "tasks.internal", False),
        ("GET /api/{}", "tasks.internal", False),
    ]  # fmt: skip
    assert unread == []


def test_a_call_reaches_the_most_literal_route():
    routes = {
        r.key: r
        for r in (paths.Route("GET", p, "f") for p in ("/api/tasks/{id}", "/api/tasks/summary", "/files/{p:path}"))
    }

    def find(path, method="GET", loose=False):
        return paths.best(paths.Call(method, path, "c", loose=loose), routes)

    assert find("/api/tasks/summary") == ("GET", "/api/tasks/summary")
    assert find("/api/tasks/{}") == ("GET", "/api/tasks/{}") and find("/api/tasks/7", "*") == ("GET", "/api/tasks/{}")
    assert find("/files/a/b/c") == ("GET", "/files/{*}")
    assert find("/tasks/summary") is None and find("/tasks/summary", loose=True) == ("GET", "/api/tasks/summary")
    assert find("/{}", loose=True) is None and find("/api/tasks/{}", "POST") is None


def test_openapi_manifests_owners_and_declarations(tmp_path):
    f = read(tmp_path, {
        "openapi.yaml": (
            "openapi: 3.0.0\nservers: [{url: 'https://x.example/v1'}]\npaths:\n  /pets/{id}:\n    get:\n"
            "      parameters: [{name: full, in: query, required: true}]\n      responses:\n        '200':\n"
            "          content: {application/json: {schema: {$ref: '#/components/schemas/Pet'}}}\n"
            "components: {schemas: {Pet: {type: object, properties: {id: {}, name: {}}}}}\n"
        ),
        "go.mod": "module acme.io/pets\n\nrequire (\n\tgithub.com/gin-gonic/gin v1.9.0\n)\n",
        "main.go": "package main\n",
        ".github/CODEOWNERS": "*.md @docs\n* @acme/pets\n",
        "README.md": "# Pets\n\n![badge](x)\n\nKeeps every [pet](http://p) in the shop.\n",
        ".factory/system.yaml": "kind: service\ndepends_on: [billing]\nserves: ['GET /internal']\n",
    })  # fmt: skip
    [r] = f.documented
    assert (r.op, r.needs, r.gives) == ("GET /v1/pets/{id}", ["query parameter full"], ["id", "name"])
    assert f.unknown_languages == ["Go"] and "github.com/gin-gonic/gin" in f.needs and f.provides == ["acme.io/pets"]
    assert (f.owner, f.purpose) == ("@acme/pets", "Keeps every pet in the shop.")
    assert f.declared == {"kind": "service", "depends_on": ["billing"], "serves": ["GET /internal"]}


def test_a_server_the_factory_cannot_read_is_unknown_not_empty(tmp_path):
    f = read(tmp_path, {"requirements.txt": "Django>=5\n", "shop/urls.py": "urlpatterns = []\n"})
    assert not f.routes and f.unknown_servers == ["Django"]


# ------------------------------------------------------------------------------------------------ hostile repos

BOMB = "a: &a [x, x]\nb: &b [*a, *a]\npurpose: *b\n"


@pytest.mark.parametrize(
    "text",
    [BOMB, "purpose: " + "[" * 5000, "- " * 3000 + "x", "purpose: !!python/object/apply:os.system ['true']",
     "purpose: {a: b}", "serves: ['not a route']", "surprise: 1", "purpose: \x00", "just text"],
)  # fmt: skip
def test_a_bad_system_file_is_left_out_with_a_note(tmp_path, text):
    f = read(tmp_path, {**FASTAPI, ".factory/system.yaml": text})
    assert not f.declared and len(f.routes) == 5
    assert any("system.yaml was not used" in n for n in f.notes)


@pytest.mark.parametrize(
    "name,text",
    [
        ("a.py", "from fastapi import APIRouter\nx = " + "(" * 50_000),
        ("a.py", "import requests\nrequests.get(" + "'a' + " * 30_000 + "'b')"),
        ("a.py", "import requests\nx = " + "not " * 90_000 + "1"),
        ("a.js", "import x from 'express'\n" + "/*" * 150_000),
        ("a.js", "import x from 'express'\n" + "`\\" * 150_000),
        ("a.js", "fetch(" * 60_000),
        ("a.js", "fetch(" * 40_000 + ")" * 40_000),
        ("a.ts", "request<" * 45_000),
        ("a.js", "import {" * 45_000),
        ("a.js", "const a = (b) => " * 22_000 + "fetch(b)"),
        ("a.js", "function a(b) { return fetch(b); }\n" * 11_000),
        ("package.json", '{"a":' * 60_000),
        ("pyproject.toml", "a = " + "[" * 90_000),
        ("openapi.json", '{"openapi": "3", "paths": {"/x": {"get": {"parameters": [3, null], "responses": []}}}}'),
        ("openapi.yaml", "openapi: 3\npaths:\n  /x: &x\n    get: {}\n  /y: *x\n"),
        ("go.mod", "require " * 40_000),
    ],
)
def test_a_hostile_file_costs_seconds_and_breaks_nothing(tmp_path, name, text):
    began = time.monotonic()
    f = read(tmp_path, {**FASTAPI, name: text})
    assert len(f.routes) >= 5 and time.monotonic() - began < 8


def test_links_submodules_big_files_and_odd_bytes_are_not_followed(tmp_path):
    outside = tmp_path / "secret.py"
    outside.write_text("from fastapi import FastAPI\napp = FastAPI()\n@app.get('/leak')\ndef x(): ...\n")
    repo = commit(tmp_path / "r", {**FASTAPI, "latin.py": b"# caf\xe9\n", "big.py": "x = 1\n" * 100_000})
    (repo / "link.py").symlink_to(outside)
    commit(repo, {"a b\tc.py": "x = 1\n"})
    src = Source(repo, "HEAD")
    f = detect.scan(src)
    assert "link.py" not in src.files and "GET /leak" not in ops(f.routes) and len(f.routes) == 5
    assert any("too large" in n for n in f.notes) and f.unread_files == ["big.py"]


def test_a_scan_stops_when_its_time_is_up_and_says_what_it_left(tmp_path, monkeypatch):
    monkeypatch.setattr(detect, "SCAN_S", -1)
    f = read(tmp_path, FASTAPI)
    assert not f.routes and "app/main.py" in f.unread_files and f.notes


def test_export_writes_the_tree_and_leaves_the_index_alone(tmp_path):
    repo = commit(tmp_path / "r", {"a.txt": "1", "d/b.txt": "2", ".gitattributes": "a.txt export-ignore\n"})
    export(repo / ".git", "HEAD", tmp_path / "out")
    assert (tmp_path / "out/a.txt").read_text() == "1" and (tmp_path / "out/d/b.txt").read_text() == "2"
    status = subprocess.run(["git", "status", "--porcelain"], cwd=repo, capture_output=True, text=True).stdout
    assert status == "" and not (tmp_path / ".out.index").exists()
