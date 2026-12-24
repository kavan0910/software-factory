"""`knowledge kb ...` and `factory kb ...`: the documents, from the command line. Whoever runs this owns the machine,
so there is no role to check, but a search still names one project: it shows what that project's agents would get, and
nothing else."""

from __future__ import annotations

import sys
from pathlib import Path

from . import documents


def register(sub, ops) -> None:
    """`ops(args)` gives an ops.KnowledgeOps."""
    kb = sub.add_parser("kb", help="the knowledge base: each project's documents, retrieved for its agents")
    k = kb.add_subparsers(dest="kcmd", required=True)
    project = {"metavar": "ID", "help": "the project (not needed when there is only one)"}
    a = k.add_parser("add", help="upload documents to a project (personal data is masked first)")
    a.add_argument("files", nargs="+")
    a.add_argument("--project", **project)
    a.add_argument("--shared", action="store_true", help="every project gets them")
    ls = k.add_parser("list", help="every document, or what one project gets")
    ls.add_argument("--project", metavar="ID")
    s = k.add_parser("search", help="what a project's agents would be given for this text")
    s.add_argument("query")
    s.add_argument("-k", type=int)
    s.add_argument("--project", **project)
    k.add_parser("rm").add_argument("doc", type=int)
    g = k.add_parser("assign", help="say whose a document is, or give it to every project")
    g.add_argument("doc", type=int)
    g.add_argument("--project", metavar="ID")
    share = g.add_mutually_exclusive_group()
    share.add_argument("--share", dest="shared", action="store_true", default=None)
    share.add_argument("--unshare", dest="shared", action="store_false")
    r = k.add_parser("reindex", help="re-embed after changing rag.embedder or rag.dim")
    r.add_argument("--project", metavar="ID", help="only this project's documents (default: all)")
    sp = k.add_parser("space", help="a project's Confluence space: show it, set it (KEY) or take it away (--off)")
    sp.add_argument("key", nargs="?")
    sp.add_argument("--off", action="store_true")
    sp.add_argument("--project", **project)
    sy = k.add_parser("sync", help="read the linked Confluence spaces now")
    sy.add_argument("--project", metavar="ID", help="only this project's space (default: every linked one)")
    kb.set_defaults(fn=lambda args: run(ops(args), args))


def run(ops, args) -> int:
    try:
        return COMMANDS[args.kcmd](ops, args)
    except ValueError as e:  # no such project, several to choose from, or no local model
        print(f"kb: {e}", file=sys.stderr)
        return 2


def _done(r: dict, text: str) -> int:
    print(text if r["ok"] else r["error"])
    return 0 if r["ok"] else 1


def _add(ops, args) -> int:
    rc = 0
    for path in args.files:
        p = Path(path)
        if not p.is_file():
            print(f"{path}: not a file")
            rc = 1
            continue
        r = ops.kb_add(p.name, p.read_bytes(), by="cli", project=args.project, shared=args.shared)
        if not r["ok"]:
            print(f"{path}: {r['error']}")
            rc = 1
            continue
        masked = ", ".join(f"{n} {k}" for k, n in r["masked"].items()) or "none"
        note = f"already in {r['project']}" if r["duplicate"] else f"{r['chunks']} chunks in {r['project']}"
        print(f"#{r['id']} {r['name']}: {note}; personal data masked: {masked}")
    return rc


def _list(ops, args) -> int:
    r = ops.kb_list(args.project or documents.EVERYTHING)
    print(
        f"embedder {r['embedder']}, {len(r['docs'])} documents, {r['chunks']} chunks"
        + ("  (STALE: run `factory kb reindex`)" if r["stale"] else "")
    )
    for d in r["docs"]:
        whose = "UNASSIGNED" if d["unassigned"] else (d["project"] or "-") + (" (shared)" if d["shared"] else "")
        print(f"  #{d['id']:<3} {whose:<20} {d['name']:<40} {d['chunks']:>4} chunks  {d['chars']:>7} chars  {d['url']}")
    if any(d["unassigned"] for d in r["docs"]):
        print("Nobody is served an UNASSIGNED document: `factory kb assign N --project ID` says whose it is.")
    return 0


def _search(ops, args) -> int:
    for h in ops.kb_search(args.query, args.k, project=args.project)["hits"]:
        print(f"{h['score']:.3f}  {h['source']}" + (f" > {h['section']}" if h["section"] else ""))
        print("   " + h["text"][:300].replace("\n", " "))
        if h.get("url"):
            print("   " + h["url"])
    return 0


def _rm(ops, args) -> int:
    return _done(ops.kb_remove(args.doc, by="cli"), f"#{args.doc} removed")


def _assign(ops, args) -> int:
    if args.project is None and args.shared is None:
        raise ValueError("say --project ID, --share or --unshare")
    r = ops.kb_assign(args.doc, args.project, args.shared, by="cli")
    shared = ", shared with every project" if r.get("shared") else ""
    return _done(r, f"#{args.doc}: project {r.get('project') or 'none'}{shared}")


def _reindex(ops, args) -> int:
    r = ops.kb_reindex(args.project or documents.EVERYTHING, by="cli")
    rc = _done(r, f"{r['chunks']} chunks embedded again with {ops.kb().embedder.id}")
    print("A console or runner that was on while factory.yaml changed still uses the old settings: restart it.")
    return rc


def _space(ops, args) -> int:
    if args.key or args.off:
        r = ops.kb_link(None if args.off else args.key, args.project, by="cli")
        if not r["ok"]:
            return _done(r, "")
    v = ops.kb_space(args.project)
    if not v["space"]:
        print("no Confluence space")
    else:
        print(f"space {v['space']}: {v['status']}{', ' + v['detail'] if v['detail'] else ''}")
    if not v["connected"]:
        print("Confluence is not connected yet: Settings > Integrations in the console, or confluence: in factory.yaml")
    return 0


def _sync(ops, args) -> int:
    linked = [r["project"] for r in ops.knowledge.con.execute("SELECT project FROM kb_spaces ORDER BY project")]
    wanted = [ops.kb_project(args.project)] if args.project else linked
    if not wanted:
        print("no project has a Confluence space yet: `factory kb space KEY --project ID`")
    rc = 0
    for p in wanted:
        r = ops.kb_sync(p)
        said = ", ".join(f"{n} {k}" for k, n in r["counts"].items())
        print(f"{p}: {r['status']}" + (f" ({said})" if said else "") + (f": {r['detail']}" if r["detail"] else ""))
        rc = rc or (0 if r["ok"] else 1)
    return rc


COMMANDS = {
    **{"add": _add, "list": _list, "search": _search, "rm": _rm, "assign": _assign, "reindex": _reindex},
    **{"space": _space, "sync": _sync},
}
