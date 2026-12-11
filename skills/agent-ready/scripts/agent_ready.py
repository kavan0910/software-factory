#!/usr/bin/env python3
"""agent-ready: build and query a token-efficient, book-style index of a repo.

All index files live in <repo>/.factory/index/ and are written in TOON
(Token-Oriented Object Notation, tabular form). Python 3.9+, stdlib only.

Commands
  scan      <repo>                         full scan: manifest.toon + symbols.toon
  refresh   <repo>                         re-scan only changed files, mark stale checkpoints
  changed   <repo>                         list added/modified/deleted files since last scan
  lookup    <repo> <terms...> [--limit N]  search topics, checkpoints, symbols (cheap entry point)
  checkpoint <repo> --q Q --where FILE:L-L add a learned "question -> location" pair
  validate  <repo>                         check every file:line ref in INDEX/patterns/checkpoints
  stats     <repo>                         size + rough token count of each index file
"""
import argparse
import hashlib
import os
import re
import subprocess
import sys
from datetime import date

INDEX_DIR = os.path.join(".factory", "index")

SKIP_DIRS = {
    ".git", "node_modules", ".next", "dist", "build", "out", ".venv", "venv", "__pycache__",
    ".factory", "coverage", ".turbo", ".cache", "target", "vendor", ".idea", ".vscode",
    "graphify-out", ".pytest_cache", ".mypy_cache",
}
SKIP_EXT = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".ico", ".pdf", ".zip", ".gz", ".mp4",
    ".mov", ".woff", ".woff2", ".ttf", ".otf", ".lock", ".map", ".glb", ".gltf", ".bin",
    ".mp3", ".wav", ".db", ".sqlite", ".DS_Store",
}
SKIP_FILES = {"package-lock.json", "yarn.lock", "pnpm-lock.yaml", "poetry.lock", "uv.lock", "Cargo.lock"}

LANG = {
    ".py": "py", ".js": "js", ".jsx": "js", ".mjs": "js", ".cjs": "js", ".ts": "ts", ".tsx": "ts",
    ".go": "go", ".rb": "rb", ".java": "java", ".kt": "kt", ".rs": "rs", ".cs": "cs", ".php": "php",
    ".swift": "swift", ".md": "md", ".json": "json", ".yaml": "yaml", ".yml": "yaml",
    ".toml": "toml", ".sql": "sql", ".sh": "sh", ".css": "css", ".html": "html",
}

# Top-level (or one-level-nested for methods) symbol patterns per language.
SYM = {
    "py": [
        (re.compile(r"^(class)\s+([A-Za-z_]\w*)"), "class"),
        (re.compile(r"^(async\s+def|def)\s+([A-Za-z_]\w*)"), "fn"),
        (re.compile(r"^    (async\s+def|def)\s+([A-Za-z_]\w*)"), "method"),
    ],
    "js": [
        (re.compile(r"^(?:export\s+)?(?:default\s+)?(?:async\s+)?(function\*?)\s+([A-Za-z_$][\w$]*)"), "fn"),
        (re.compile(r"^(?:export\s+)?(?:default\s+)?(class)\s+([A-Za-z_$][\w$]*)"), "class"),
        (re.compile(r"^(?:export\s+)?(const|let)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*=>"), "fn"),
    ],
    "go": [
        (re.compile(r"^(func)\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)"), "fn"),
        (re.compile(r"^(type)\s+([A-Za-z_]\w*)"), "type"),
    ],
    "rb": [
        (re.compile(r"^\s*(class|module)\s+([A-Z]\w*)"), "class"),
        (re.compile(r"^\s*(def)\s+([a-z_]\w*[?!]?)"), "fn"),
    ],
    "rs": [
        (re.compile(r"^(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(fn)\s+([A-Za-z_]\w*)"), "fn"),
        (re.compile(r"^(?:pub(?:\([^)]*\))?\s+)?(struct|enum|trait)\s+([A-Za-z_]\w*)"), "type"),
    ],
    "java": [
        (re.compile(r"^\s*(?:public|private|protected)?\s*(?:abstract\s+|final\s+)?(class|interface|enum|record)\s+([A-Za-z_]\w*)"), "class"),
    ],
}
TS_EXTRA = [
    (re.compile(r"^(?:export\s+)?(?:declare\s+)?(interface|type|enum)\s+([A-Za-z_$][\w$]*)"), "type"),
]
SYM["ts"] = SYM["js"] + TS_EXTRA
SYM["kt"] = SYM["java"]
SYM["cs"] = SYM["java"]


# ---------------------------------------------------------------- TOON I/O

_NEEDS_QUOTE = re.compile(r'[,:"\\\[\]{}\n\r\t]|^\s|\s$|^-|^$')
_LOOKS_LITERAL = re.compile(r"^(true|false|null|-?\d+(\.\d+)?([eE][+-]?\d+)?)$")


def tq(v):
    """Quote a scalar for a comma-delimited TOON row only when required."""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    s = "" if v is None else str(v)
    if _NEEDS_QUOTE.search(s) or _LOOKS_LITERAL.match(s):
        return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'
    return s


def toon_table(name, fields, rows):
    out = ["%s[%d]{%s}:" % (name, len(rows), ",".join(fields))]
    for r in rows:
        out.append("  " + ",".join(tq(r.get(f, "")) for f in fields))
    return "\n".join(out)


def _split_row(line):
    vals, cur, q, i = [], [], False, 0
    while i < len(line):
        c = line[i]
        if q:
            if c == "\\" and i + 1 < len(line):
                nxt = line[i + 1]
                cur.append({"n": "\n", "t": "\t"}.get(nxt, nxt))
                i += 2
                continue
            if c == '"':
                q = False
            else:
                cur.append(c)
        elif c == '"':
            q = True
        elif c == ",":
            vals.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    vals.append("".join(cur))
    return vals


_HDR = re.compile(r"^([A-Za-z_][\w.-]*)\[(\d+)\]\{([^}]*)\}:\s*$")


def toon_read(path):
    """Parse the tabular arrays in a TOON file -> {name: [row dicts]}. Other lines ignored."""
    tables, cur = {}, None
    if not os.path.exists(path):
        return tables
    with open(path, encoding="utf-8") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            m = _HDR.match(line)
            if m:
                cur = (m.group(1), m.group(3).split(","))
                tables[cur[0]] = []
                continue
            if cur and line.startswith("  ") and line.strip():
                vals = _split_row(line[2:])
                tables[cur[0]].append(dict(zip(cur[1], vals)))
            elif not line.startswith("  "):
                cur = None
    return tables


# ---------------------------------------------------------------- scanning

def git(repo, *args):
    try:
        return subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True,
                              check=True).stdout.strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def list_files(repo):
    out = git(repo, "ls-files", "--cached", "--others", "--exclude-standard")
    if out:
        files = out.splitlines()
    else:
        files = []
        for root, dirs, names in os.walk(repo):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            for n in names:
                files.append(os.path.relpath(os.path.join(root, n), repo))
    keep = []
    for f in files:
        parts = f.split("/")
        if any(p in SKIP_DIRS for p in parts[:-1]):
            continue
        name = parts[-1]
        ext = os.path.splitext(name)[1].lower()
        if name in SKIP_FILES or ext in SKIP_EXT or name.startswith(".env"):
            continue
        full = os.path.join(repo, f)
        if not os.path.isfile(full) or os.path.getsize(full) > 512 * 1024:
            continue
        keep.append(f)
    return sorted(keep)


def file_info(repo, rel):
    with open(os.path.join(repo, rel), "rb") as fh:
        data = fh.read()
    if b"\0" in data[:4096]:
        return None
    text = data.decode("utf-8", errors="replace")
    lang = LANG.get(os.path.splitext(rel)[1].lower(), "other")
    return {
        "path": rel,
        "hash": hashlib.sha1(data).hexdigest()[:10],
        "lines": text.count("\n") + (0 if text.endswith("\n") or not text else 1),
        "lang": lang,
    }, text


def extract_symbols(rel, lang, text):
    pats = SYM.get(lang)
    if not pats:
        return []
    lines = text.splitlines()
    found = []
    for i, line in enumerate(lines, 1):
        for rx, kind in pats:
            m = rx.match(line)
            if m:
                found.append({"path": rel, "name": m.group(2), "kind": kind, "start": i})
                break
    for idx, s in enumerate(found):
        # hard ceiling: the next symbol at same-or-outer level, else EOF
        ceil = len(lines)
        for nxt in found[idx + 1:]:
            if s["kind"] == "method" or nxt["kind"] != "method":
                ceil = nxt["start"] - 1
                break
        if lang in ("py", "rb"):
            end = indent_end(lines, s["start"], ceil)
        else:
            end = brace_end(lines, s["start"], ceil)
        while end > s["start"] and not lines[end - 1].strip():
            end -= 1
        s["end"] = end
    return found


_STR = re.compile(r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`|//.*$')


def brace_end(lines, start, ceil):
    """End line of a C-style declaration starting at `start` (1-based).

    Primary signal is indentation (reliable for formatted code): the block ends at
    the first later line indented <= the declaration that starts with a closer.
    Falls back to bracket scanning when the declaration is a one-liner.
    """
    first = lines[start - 1]
    base = len(first) - len(first.lstrip())
    if _line_complete(first):
        return start
    last = start
    for i in range(start, ceil):
        line = lines[i]
        if not line.strip():
            continue
        ind = len(line) - len(line.lstrip())
        if ind <= base:
            if line.lstrip()[:1] not in "})]":
                return last
            tail = _STR.sub("", line).rstrip()
            if tail.endswith(("{", "(", "[", "=>", "=", ",")):  # `): T {` — signature continues
                last = i + 1
                continue
            return i + 1
        last = i + 1
    return last


def _line_complete(line):
    """True if a declaration line balances all brackets and doesn't continue."""
    code = _STR.sub("", line).rstrip()
    depth = sum(code.count(c) for c in "{([") - sum(code.count(c) for c in "})]")
    return depth == 0 and not code.endswith(("=>", "=", "(", ",", "|", "&", "?", ":", "<", "+", "{"))


def indent_end(lines, start, ceil):
    base = len(lines[start - 1]) - len(lines[start - 1].lstrip())
    end = start
    for i in range(start, ceil):
        line = lines[i]
        if not line.strip():
            continue
        if len(line) - len(line.lstrip()) <= base and not line.lstrip().startswith((")", "]", "}")):
            break
        end = i + 1
    return end


def idx_path(repo, name):
    return os.path.join(repo, INDEX_DIR, name)


def write(repo, name, body):
    os.makedirs(os.path.join(repo, INDEX_DIR), exist_ok=True)
    with open(idx_path(repo, name), "w", encoding="utf-8") as fh:
        fh.write(body.rstrip("\n") + "\n")


def save_scan(repo, files, symbols):
    commit = git(repo, "rev-parse", "--short", "HEAD") or "none"
    head = "# agent-ready manifest · generated %s · commit %s\n" % (date.today().isoformat(), commit)
    head += "meta{version,commit,files,symbols}:\n  1,%s,%d,%d\n" % (tq(commit), len(files), len(symbols))
    write(repo, "manifest.toon", head + toon_table("files", ["path", "hash", "lines", "lang"], files))
    write(repo, "symbols.toon", "# grep me; do not load whole\n" +
          toon_table("symbols", ["path", "name", "kind", "start", "end"], symbols))


def cmd_scan(repo):
    files, symbols = [], []
    for rel in list_files(repo):
        r = file_info(repo, rel)
        if not r:
            continue
        info, text = r
        files.append(info)
        symbols.extend(extract_symbols(rel, info["lang"], text))
    save_scan(repo, files, symbols)
    ensure_gitignore_note(repo)
    print("scanned %d files, %d symbols -> %s" % (len(files), len(symbols), INDEX_DIR))
    print("graphify: %s" % ("available" if which("graphify") else "not installed (optional)"))


def diff_manifest(repo):
    old = {r["path"]: r for r in toon_read(idx_path(repo, "manifest.toon")).get("files", [])}
    cur = {}
    texts = {}
    for rel in list_files(repo):
        r = file_info(repo, rel)
        if r:
            cur[rel] = r[0]
            texts[rel] = r[1]
    added = sorted(set(cur) - set(old))
    deleted = sorted(set(old) - set(cur))
    modified = sorted(p for p in set(cur) & set(old) if cur[p]["hash"] != old[p]["hash"])
    return old, cur, texts, added, modified, deleted


def cmd_changed(repo):
    if not os.path.exists(idx_path(repo, "manifest.toon")):
        sys.exit("no manifest yet: run scan first")
    _, _, _, a, m, d = diff_manifest(repo)
    for tag, lst in (("A", a), ("M", m), ("D", d)):
        for p in lst:
            print(tag, p)
    if not (a or m or d):
        print("index up to date")


def cmd_refresh(repo):
    if not os.path.exists(idx_path(repo, "manifest.toon")):
        return cmd_scan(repo)
    old, cur, texts, a, m, d = diff_manifest(repo)
    touched = set(a) | set(m) | set(d)
    syms = [s for s in toon_read(idx_path(repo, "symbols.toon")).get("symbols", [])
            if s["path"] not in touched]
    for p in sorted(set(a) | set(m)):
        syms.extend(extract_symbols(p, cur[p]["lang"], texts[p]))
    syms.sort(key=lambda s: (s["path"], int(s["start"])))
    save_scan(repo, [cur[p] for p in sorted(cur)], syms)
    stale = mark_stale(repo, touched)
    topics = [t["id"] for t in toon_read(idx_path(repo, "INDEX.toon")).get("topics", [])
              if touched & set(split_list(t.get("files", "")))]
    print("refreshed: %d added, %d modified, %d deleted" % (len(a), len(m), len(d)))
    print("checkpoints marked stale: %d" % stale)
    if topics:
        print("topics to re-check in INDEX.toon: " + ", ".join(topics))


def split_list(v):
    return [x.strip() for x in re.split(r"[;|]", v or "") if x.strip()]


def ref_file(ref):
    return ref.split(":")[0].strip()


def mark_stale(repo, touched):
    path = idx_path(repo, "checkpoints.toon")
    rows = toon_read(path).get("checkpoints", [])
    n = 0
    for r in rows:
        if r.get("stale") != "true" and ref_file(r.get("where", "")) in touched:
            r["stale"] = "true"
            n += 1
    if rows:
        write_checkpoints(repo, rows)
    return n


CP_FIELDS = ["q", "where", "commit", "stale"]


def write_checkpoints(repo, rows):
    write(repo, "checkpoints.toon", "# learned lookups: question -> exact location\n" +
          toon_table("checkpoints", CP_FIELDS, rows))


def cmd_checkpoint(repo, q, where):
    if not os.path.exists(os.path.join(repo, ref_file(where))):
        sys.exit("where: file not found: %s" % ref_file(where))
    rows = toon_read(idx_path(repo, "checkpoints.toon")).get("checkpoints", [])
    rows = [r for r in rows if r["q"].lower() != q.lower()]  # replace same question
    rows.append({"q": q, "where": where, "commit": git(repo, "rev-parse", "--short", "HEAD") or "none",
                 "stale": "false"})
    write_checkpoints(repo, rows)
    print("checkpoint saved (%d total)" % len(rows))


# ---------------------------------------------------------------- lookup

def tokens(s):
    return [t for t in re.split(r"[^a-z0-9]+", camel_split(s).lower()) if len(t) > 1]


def camel_split(s):
    return re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s)


def score(terms, text):
    tt = tokens(text)
    if not tt:
        return 0
    hit = 0
    for t in terms:
        if t in tt:
            hit += 2
        elif any(t in x for x in tt):
            hit += 1
    return hit


def cmd_lookup(repo, query, limit):
    terms = tokens(" ".join(query))
    if not terms:
        sys.exit("empty query")
    out = []
    for t in toon_read(idx_path(repo, "INDEX.toon")).get("topics", []):
        s = score(terms, " ".join(t.values()))
        if s:
            out.append((s + 3, "topic", "%s · %s → %s" % (t.get("id"), t.get("summary"), t.get("entry"))))
    for c in toon_read(idx_path(repo, "checkpoints.toon")).get("checkpoints", []):
        s = score(terms, c.get("q", ""))
        if s:
            tag = "checkpoint(stale)" if c.get("stale") == "true" else "checkpoint"
            out.append((s + (0 if c.get("stale") == "true" else 3), tag, "%s → %s" % (c["q"], c["where"])))
    for p in toon_read(idx_path(repo, "patterns.toon")).get("patterns", []):
        s = score(terms, " ".join(p.values()))
        if s:
            out.append((s, "pattern", "%s · %s (e.g. %s)" % (p.get("id"), p.get("rule"), p.get("examples"))))
    for s_ in toon_read(idx_path(repo, "symbols.toon")).get("symbols", []):
        s = score(terms, s_["name"]) * 2 + score(terms, s_["path"])
        if s:
            out.append((s, s_["kind"], "%s %s:%s-%s" % (s_["name"], s_["path"], s_["start"], s_["end"])))
    if not out:
        print("no index hit: fall back to graphify query, then grep. Add a checkpoint once found.")
        return
    out.sort(key=lambda x: -x[0])
    for _, kind, line in out[:limit]:
        print("%-12s %s" % (kind, line))


# ---------------------------------------------------------------- validate / stats

_REF = re.compile(r"([\w./@-]+\.[A-Za-z0-9]+):(\d+)(?:-(\d+))?")


def cmd_validate(repo):
    manifest = {r["path"]: int(r["lines"] or 0)
                for r in toon_read(idx_path(repo, "manifest.toon")).get("files", [])}
    bad = 0
    for name in ("INDEX.toon", "patterns.toon", "checkpoints.toon"):
        p = idx_path(repo, name)
        if not os.path.exists(p):
            print("missing  %s" % name)
            continue
        with open(p, encoding="utf-8") as fh:
            for ln, line in enumerate(fh, 1):
                for m in _REF.finditer(line):
                    f, a, b = m.group(1), int(m.group(2)), int(m.group(3) or m.group(2))
                    n = manifest.get(f)
                    if n is None and os.path.isfile(os.path.join(repo, f)):
                        n = sum(1 for _ in open(os.path.join(repo, f), errors="replace"))
                    if n is None:
                        print("%s:%d  no such file: %s" % (name, ln, f))
                        bad += 1
                    elif b > n or a > b:
                        print("%s:%d  bad range %s:%d-%d (file has %d lines)" % (name, ln, f, a, b, n))
                        bad += 1
    print("ok" if not bad else "%d bad refs" % bad)
    sys.exit(1 if bad else 0)


def cmd_stats(repo):
    d = os.path.join(repo, INDEX_DIR)
    if not os.path.isdir(d):
        sys.exit("no index")
    for n in sorted(os.listdir(d)):
        b = os.path.getsize(os.path.join(d, n))
        print("%-18s %7d bytes  ~%6d tokens" % (n, b, b // 4))


def which(cmd):
    for p in os.environ.get("PATH", "").split(os.pathsep):
        if os.access(os.path.join(p, cmd), os.X_OK):
            return True
    return False


def ensure_gitignore_note(repo):
    # The index is meant to be committed (it saves every future session tokens);
    # nothing to ignore. Kept as a hook point.
    return


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    for c in ("scan", "refresh", "changed", "validate", "stats"):
        sp.add_parser(c).add_argument("repo")
    lk = sp.add_parser("lookup")
    lk.add_argument("repo")
    lk.add_argument("terms", nargs="+")
    lk.add_argument("--limit", type=int, default=12)
    cp = sp.add_parser("checkpoint")
    cp.add_argument("repo")
    cp.add_argument("--q", required=True)
    cp.add_argument("--where", required=True)
    a = ap.parse_args()
    repo = os.path.abspath(a.repo)
    if a.cmd == "scan":
        cmd_scan(repo)
    elif a.cmd == "refresh":
        cmd_refresh(repo)
    elif a.cmd == "changed":
        cmd_changed(repo)
    elif a.cmd == "lookup":
        cmd_lookup(repo, a.terms, a.limit)
    elif a.cmd == "checkpoint":
        cmd_checkpoint(repo, a.q, a.where)
    elif a.cmd == "validate":
        cmd_validate(repo)
    elif a.cmd == "stats":
        cmd_stats(repo)


if __name__ == "__main__":
    main()
