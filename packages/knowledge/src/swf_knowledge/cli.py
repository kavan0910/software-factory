"""`knowledge ...`: this part alone, on one machine, with no factory.

    knowledge init                                   # writes knowledge.yaml: name your projects and their repos there
    knowledge kb add docs/*.md --project shop        # documents; `kb search`, `kb list`, `kb space`, `kb sync`, ...
    knowledge map --project shop --refresh           # what the repos serve, and who calls whom
    knowledge decision add --project shop ...        # what the team decided, and what is only temporary
    knowledge mcp --project shop                     # all of it for an editor or a coding agent (stdio)
    knowledge records component --project shop       # as records, for other tools

Everything is in one folder (`--home`, or KNOWLEDGE_HOME, or .knowledge here)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import yaml
from pydantic import BaseModel, ValidationError
from swf_records import dump
from swf_records.parts import Project, Repo

from . import confluence, decisions, export, kb_cli, tables
from .ops import KnowledgeOps
from .part import Knowledge
from .settings import Settings, Strict

FILE = "knowledge.yaml"
START = """# What `knowledge` looks after. Each project sees its own repos and documents, and nothing of another's.
projects:
  default:
    name: My project
    repos: {}
      # api: https://github.com/acme/api           # read from its main branch
      # web: { url: https://github.com/acme/web, branch: develop }

# rag: { embedder: fastembed }                     # search by meaning: install the `semantic` extra first
# confluence: { site: https://acme.atlassian.net, email: you@acme.example }   # token: KNOWLEDGE_CONFLUENCE_TOKEN
"""


class RepoAt(Strict):
    url: str
    branch: str = "main"


class ProjectIn(Strict):
    name: str = ""
    repos: dict[str, RepoAt | str] = {}


class File(Settings):
    projects: dict[str, ProjectIn] = {}

    def now(self) -> tuple[list[Project], list[Repo]]:
        repos: dict[str, Repo] = {}
        for pid, p in self.projects.items():
            for name, at in p.repos.items():
                at = RepoAt(url=at) if isinstance(at, str) else at
                r = Repo(name, at.url, at.branch)
                if repos.setdefault(name, r) != r:
                    raise ValueError(f"{FILE}: the repo {name} is given twice, and not the same way (see {pid})")
        return [Project(i, p.name or i, tuple(p.repos)) for i, p in self.projects.items()], list(repos.values())


class Local(KnowledgeOps):
    """The knowledge in one folder on this machine."""

    def __init__(self, home: Path, clock=time.time):
        self.home, self.file = home, self._read(home / FILE)
        self.knowledge = Knowledge(
            tables.connect(home / "knowledge.db"),
            self.file,
            stores=home / "maps",
            clock=clock,
            wiki=self._wiki,
            connected=lambda: bool(self.file.confluence.site and self.file.confluence.email),
        )
        self.know()

    @staticmethod
    def _read(path: Path) -> File:
        if not path.is_file():
            raise ValueError(f"there is no {path}: run `knowledge init`")
        try:
            return File.model_validate(yaml.safe_load(path.read_text()) or {})
        except (ValidationError, yaml.YAMLError) as e:
            raise ValueError(f"{path} can't be used: {e}") from None

    def know(self) -> None:
        """Read again each time: an MCP server runs for days, and a project taken out of the file must stop at once."""
        self.knowledge.know(lambda: self._read(self.home / FILE).now())

    def _wiki(self) -> confluence.Confluence | None:
        at, token = self.file.confluence, os.environ.get("KNOWLEDGE_CONFLUENCE_TOKEN", "")
        if not (at.site and at.email):
            return None
        if not token:
            raise confluence.ConfluenceError("there is no token in KNOWLEDGE_CONFLUENCE_TOKEN")
        return confluence.Confluence(at.site, at.email, token)

    def start_sync(self, project: str) -> None:
        self.knowledge.sync(project)


# ---- shared with `factory map` and `factory decision`


def show_map(part: Knowledge, project: str, *, refresh: bool, who: str | None, as_json: bool) -> int:
    if not part.con.execute("SELECT 1 FROM projects WHERE id = ?", (project,)).fetchone():
        raise ValueError(f"no project called {project}")
    if refresh:
        part.refresh(tables.repos_of(part.con, project))
    scope = part.scope(project)
    view = scope.who_uses(who) if who else scope.view()
    if who or as_json:
        print(json.dumps(view, indent=2))
        return 0
    for c in view["components"]:
        print(f"{c['repo']} ({c['kind'] or 'unknown kind'}, at {(c['sha'] or 'never read')[:12]}): {c['purpose']}")
        for r in c["routes"]:
            print(f"  {r['op']:<48} {r['source']}{'' if r['exact'] else ', address is a guess'}")
    for u in view["uses"]:
        if u["caller"] != u["provider"]:
            print(f"{u['caller']} -> {u['provider']}: {u['op']} ({u['source']})")
    for x in view["not_known"]:
        print(f"not known: {x}")
    return 0


def map_arguments(p: argparse.ArgumentParser) -> None:
    p.add_argument("--project", default="default")
    p.add_argument("--refresh", action="store_true", help="read the default branches now")
    p.add_argument("--who", metavar="ROUTE", help='who calls it, such as "GET /api/tasks/{id}"')
    p.add_argument("--json", action="store_true")


def decide(part: Knowledge, args, command: str) -> int:
    """Making a decision active, or ending one, is a person's act: this command is one."""
    con, now, d = part.con, part.clock(), decisions
    if args.dcmd == "add":
        made = d.propose(
            con, args.project, title=args.title, context=args.context, repo=args.repo or "", by=args.by, now=now,
            temporary=bool(args.target), target=args.target, review_by=args.review_by, review_when=args.review_when,
            paths=args.path, supersedes=args.supersedes,
        )  # fmt: skip
        print(f"decision {made['id']} proposed; make it active: {command} decision activate {made['id']}")
    elif args.dcmd == "activate":
        print(f"decision {d.activate(con, args.project, args.id, args.by, now)['id']} is active")
    elif args.dcmd == "retire":
        print(f"decision {d.retire(con, args.project, args.id, args.by, now, args.why)['id']} is retired")
    else:
        for x in d.listed(con, args.project, now):
            word = "active, OVERDUE" if x["overdue"] else x["status"]
            print(f"{x['id']:>4} {word:<16} {x['repo'] or 'every repo'}: {x['title']}")
            if x["temporary"]:
                print(f"     goal: {x['target']}")
    return 0


def decision_arguments(de: argparse.ArgumentParser) -> None:
    de.add_argument("--project", default="default")
    de.add_argument("--by", default=os.environ.get("USER", "operator"))
    dsub = de.add_subparsers(dest="dcmd")
    dsub.add_parser("list")
    da = dsub.add_parser("add")
    da.add_argument("--title", required=True)
    da.add_argument("--context", required=True, help="what the code does today, and why")
    da.add_argument("--repo", help="only this repo (default: every repo of the project)")
    da.add_argument("--path", action="append", help="a glob in the repo, such as src/auth/** (may be given again)")
    da.add_argument("--target", default="", help="makes it temporary: the design that should replace it")
    da.add_argument("--review-by", default="", metavar="2027-03-31")
    da.add_argument("--review-when", default="", help="a condition to look at it again")
    da.add_argument("--supersedes", type=int, metavar="ID")
    dsub.add_parser("activate").add_argument("id", type=int)
    dr = dsub.add_parser("retire")
    dr.add_argument("id", type=int)
    dr.add_argument("--why", default="")


# ---- the command


def serve(home: Local, project: str) -> int:  # pragma: no cover - a stdio loop, started for real in the tests
    from .mcp import build_server

    build_server(home.knowledge, project, refresh=home.know).run("stdio")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="knowledge", description="What a team knows about its system")
    p.add_argument("--home", type=Path, default=Path(os.environ.get("KNOWLEDGE_HOME", ".knowledge")))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help=f"make the folder and a {FILE} to fill in")
    kb_cli.register(sub, lambda args: Local(args.home))
    m = sub.add_parser("map", help="what a project's repos serve, and who calls whom")
    map_arguments(m)
    m.set_defaults(
        fn=lambda a: show_map(Local(a.home).knowledge, a.project, refresh=a.refresh, who=a.who, as_json=a.json)
    )
    d = sub.add_parser("decision", help="what the team decided about the code, and temporary designs")
    decision_arguments(d)
    d.set_defaults(fn=lambda a: decide(Local(a.home).knowledge, a, "knowledge"))
    s = sub.add_parser("mcp", help="all of it for an MCP client (stdio)")
    s.add_argument("--project", default="default")
    s.set_defaults(fn=lambda a: serve(Local(a.home), a.project))
    r = sub.add_parser("records", help="the map or the decisions, as records other tools read")
    r.add_argument("kind", choices=["component", "decision"])
    r.add_argument("--project", default="default")
    r.set_defaults(fn=_records)
    args = p.parse_args(argv)
    try:
        return _init(args.home) if args.cmd == "init" else args.fn(args)
    except (decisions.DecisionError, ValueError) as e:
        print(f"knowledge: {e}", file=sys.stderr)
        return 2


def _init(home: Path) -> int:
    path = home / FILE
    if path.exists():
        raise ValueError(f"{path} is already there")
    home.mkdir(parents=True, exist_ok=True)
    path.write_text(START)
    # The team may want knowledge.yaml in git. What was read from documents and repos stays on this machine.
    (home / ".gitignore").write_text("knowledge.db*\nmaps/\n")
    print(f"{path}: name your projects and their repos in it, then `knowledge map --refresh`")
    return 0


def _records(args) -> int:
    k = Local(args.home).knowledge
    made: list[BaseModel] = (
        export.components(k.con, args.project)
        if args.kind == "component"
        else export.decisions(k.con, args.project, k.clock())
    )
    print(json.dumps([dump(r) for r in made], indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
