"""Knowledge base (RAG): each project's documents, chunked, embedded and stored, then retrieved to give the PM, TPM
and Lead background on a ticket (product docs, glossaries, past decisions).

    upload or wiki page -> extract text -> mask personal data (guardrails) -> chunk -> embed -> vector store (SQLite)
    ticket text -> embed -> cosine top-k over its project's chunks -> `knowledge` input on the agent call

* Projects: a document belongs to one project, and only that project's tickets and people get it. An admin can mark one
  `shared`, which every project gets. A document in no project and not shared is `unassigned` and served to nobody.
  Every read names its scope: `Store.search` has no default project, so a caller that forgets it fails instead of
  searching everything. Rules on who may do what are in console/knowledge_routes.py.
* Extraction: .md .txt .rst .csv .json .yaml .log .html (stdlib), .docx (stdlib zip + XML), .pdf (needs `pypdf`).
* Chunking: heading and paragraph aware. A chunk carries its heading path ("Billing > Refunds") so a fragment keeps its
  context, is at most `chunk_chars` long, and overlaps the previous one by `overlap_chars` so an idea cut at a boundary
  is still whole in one of the two.
* Embedding: `hash` (default) is a local, deterministic feature-hashing embedder over words, word pairs and character
  trigrams. It has no network call and no spend, which fits the fake-harness default, and finds shared words, not
  meaning. `fastembed` finds meaning with a small local model (embedding.py). The store records which embedder made
  each vector: a document made by another one is `stale` and left out of the search until `reindex`.
* Vector store: the factory's SQLite file. Vectors are float32 blobs searched by brute-force cosine, which is exact and
  fine up to tens of thousands of chunks; past that, swap `Store.search` for an ANN index.
* Retrieved text is masked again by the guardrail on the way into the agent call, and sources are cited by name.
"""

from __future__ import annotations

import array
import contextlib
import hashlib
import html.parser
import io
import json
import math
import operator
import re
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from . import embedding
from .db import transaction
from .guardrails import Masker

TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".csv", ".json", ".yaml", ".yml", ".log", ".html", ".htm"}
SUPPORTED = sorted(TEXT_SUFFIXES | {".docx", ".pdf"})
MAX_BYTES = 5_000_000


class KnowledgeError(ValueError):
    """A document that can't be used; the message says why, for the operator."""


# ---------------------------------------------------------------------------------------------- extraction


class _Text(html.parser.HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "section", "article", "pre"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        elif tag in self.BLOCK:
            self.parts.append("\n\n" if tag.startswith("h") or tag == "p" else "\n")
            if len(tag) == 2 and tag[0] == "h" and tag[1].isdigit():
                self.parts.append("#" * int(tag[1]) + " ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def _docx_text(data: bytes) -> str:
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            root = ET.fromstring(z.read("word/document.xml"))
    except (zipfile.BadZipFile, KeyError, ET.ParseError) as e:
        raise KnowledgeError(f"not a readable .docx file: {e}") from e
    paras = []
    for p in root.iter(f"{ns}p"):
        text = "".join(t.text or "" for t in p.iter(f"{ns}t"))
        style = p.find(f"{ns}pPr/{ns}pStyle")
        level = (style.get(f"{ns}val") or "") if style is not None else ""
        m = re.fullmatch(r"Heading ?(\d)", level)
        paras.append(("#" * int(m.group(1)) + " " + text) if m and text.strip() else text)
    return "\n\n".join(paras)


def _pdf_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader  # optional: not a dependency of the factory
    except ImportError as e:
        raise KnowledgeError("reading .pdf needs `pip install pypdf`; or upload the text as .md or .txt") from e
    try:
        return "\n\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(data)).pages)
    except Exception as e:  # pypdf raises many types on a damaged file
        raise KnowledgeError(f"could not read the PDF: {e}") from e


def extract_text(name: str, data: bytes) -> str:
    if len(data) > MAX_BYTES:
        raise KnowledgeError(f"{name} is {len(data) / 1e6:.1f} MB; the limit is {MAX_BYTES / 1e6:.0f} MB")
    suffix = "." + name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if suffix == ".docx":
        text = _docx_text(data)
    elif suffix == ".pdf":
        text = _pdf_text(data)
    elif suffix in TEXT_SUFFIXES:
        if b"\x00" in data[:4096]:
            raise KnowledgeError(f"{name} looks binary, not text")
        text = data.decode("utf-8", errors="replace")
        if suffix in (".html", ".htm"):
            p = _Text()
            p.feed(text)
            text = "".join(p.parts)
        elif suffix == ".json":
            with contextlib.suppress(ValueError):  # not valid JSON: index it as the plain text it is
                text = json.dumps(json.loads(text), indent=2)
    else:
        raise KnowledgeError(f"{name}: unsupported type; upload one of {', '.join(SUPPORTED)}")
    text = re.sub(r"[ \t]+\n", "\n", text.replace("\r\n", "\n"))
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise KnowledgeError(f"{name} has no text in it")
    return text


# ---------------------------------------------------------------------------------------------- chunking


@dataclass(frozen=True)
class Chunk:
    ord: int
    heading: str
    text: str

    @property
    def embed_text(self) -> str:
        return f"{self.heading}\n{self.text}" if self.heading else self.text


_HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")


def _sections(text: str) -> list[tuple[str, str]]:
    """(heading path, body) for each markdown-style section; text with no headings is one section."""
    stack: list[tuple[int, str]] = []
    out: list[tuple[str, list[str]]] = [("", [])]
    for line in text.split("\n"):
        m = _HEADING.match(line)
        if m:
            level = len(m.group(1))
            while stack and stack[-1][0] >= level:
                stack.pop()
            stack.append((level, m.group(2)))
            out.append((" > ".join(h for _, h in stack), []))
        else:
            out[-1][1].append(line)
    return [(h, "\n".join(b).strip()) for h, b in out if "\n".join(b).strip()]


def _split_long(piece: str, limit: int) -> list[str]:
    """A paragraph as units of at most `limit` characters: whole sentences, or word-boundary cuts for a sentence that
    is itself too long. The caller packs the units into chunks (and adds the overlap)."""
    if len(piece) <= limit:
        return [piece]
    out: list[str] = []
    for s in re.split(r"(?<=[.!?])\s+", piece):
        while len(s) > limit:
            cut = s.rfind(" ", 0, limit)
            cut = cut if cut > limit // 2 else limit
            out.append(s[:cut].strip())
            s = s[cut:].strip()
        if s:
            out.append(s)
    return out


def chunk_text(text: str, chunk_chars: int = 1200, overlap_chars: int = 150) -> list[Chunk]:
    if chunk_chars < 200:
        raise ValueError("chunk_chars must be at least 200")
    if not 0 <= overlap_chars < chunk_chars // 2:
        raise ValueError("overlap_chars must be 0 or more and under half of chunk_chars")
    chunks: list[Chunk] = []
    for heading, body in _sections(text):
        budget = max(100, chunk_chars - len(heading) - 1)
        pieces: list[tuple[str, str]] = []  # (unit, what joins it to the previous unit)
        for para in re.split(r"\n\s*\n", body):
            for i, unit in enumerate(_split_long(para.strip(), budget)):
                if unit:
                    pieces.append((unit, "\n\n" if i == 0 else " "))
        cur = ""
        for piece, sep in pieces:
            if cur and len(cur) + len(sep) + len(piece) > budget:
                chunks.append(Chunk(len(chunks), heading, cur))
                tail = cur[-overlap_chars:] if overlap_chars else ""
                tail = tail[tail.find(" ") + 1 :] if " " in tail else tail  # start on a word
                cur = f"{tail} {piece}" if tail and len(tail) + 1 + len(piece) <= budget else piece
            else:
                cur = f"{cur}{sep}{piece}" if cur else piece
        if cur:
            chunks.append(Chunk(len(chunks), heading, cur))
    return chunks


# ---------------------------------------------------------------------------------------------- embedding


class Embedder(Protocol):
    id: str  # stored with each document: vectors of two embedders are never compared
    dim: int
    floor: float  # the least score worth showing an agent; each embedder has its own scale

    def embed(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


_WORD = re.compile(r"[a-z0-9]+")
STOP = frozenset(
    {
        *("a", "an", "and", "are", "as", "at", "be", "but", "by", "for", "from", "has", "have", "i", "in", "is"),
        *("it", "its", "of", "on", "or", "so", "that", "the", "their", "there", "this", "to", "was", "we", "were"),
        *("what", "when", "which", "who", "will", "with", "you", "your"),
    }
)


def _stem(w: str) -> str:
    """Just enough to fold plurals and common verb endings together (refunds / refunded / refunding -> refund)."""
    for suffix, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if w.endswith(suffix) and len(w) - len(suffix) >= 4 and not w.endswith("ss"):
            return w[: -len(suffix)] + keep
    return w


class HashEmbedder:
    """Feature hashing: words, adjacent word pairs and character trigrams hashed into `dim` buckets with a sign, then
    sublinear term weights and L2 normalisation. Deterministic, dependency free, and the same input always gives the
    same vector, so a stored index stays valid across runs and machines."""

    floor = 0.12

    def __init__(self, dim: int = 512):
        self.dim = dim
        self.id = f"hash-{dim}"

    def _features(self, text: str) -> dict[str, float]:
        words = [_stem(w) for w in _WORD.findall(text.lower())]
        feats: dict[str, float] = {}

        def bump(f: str, w: float) -> None:
            feats[f] = feats.get(f, 0.0) + w

        content = [w for w in words if w not in STOP]
        for w in content:
            bump("w:" + w, 1.0)
            if len(w) > 4:  # character trigrams give typo and suffix tolerance (refund / refunds / refunded)
                padded = f"^{w}$"
                for i in range(len(padded) - 2):
                    bump("c:" + padded[i : i + 3], 0.3)
        for a, b in zip(content, content[1:], strict=False):
            bump(f"b:{a} {b}", 0.6)
        return feats

    def embed(self, texts: list[str]) -> list[list[float]]:
        out = []
        for text in texts:
            vec = [0.0] * self.dim
            for f, w in self._features(text).items():
                h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
                vec[h % self.dim] += (1.0 if (h >> 63) & 1 else -1.0) * (1.0 + math.log(w) if w > 1 else w)
            norm = math.sqrt(sum(x * x for x in vec))
            out.append([x / norm for x in vec] if norm else vec)
        return out


    def embed_query(self, text: str) -> list[float]:
        return self.embed([text])[0]


class MeaningEmbedder:
    """The local model (embedding.py). Nothing is loaded until a text is embedded, so listing documents works without
    it. Only indexing may download the model; a question reads what is already on this computer."""

    id = "fastembed-" + embedding.MODEL.rsplit("/", 1)[-1]
    dim = embedding.DIM
    # Measured on ten questions that share almost no words with the passage that answers them, and ten about something
    # else: the right passages scored 0.57 to 0.79, the best of the wrong ones 0.49 to 0.64. They overlap, so no floor
    # separates them; this one keeps every right one and lets some noise by, which the agents are told to ignore.
    floor = 0.56

    def embed(self, texts: list[str]) -> list[list[float]]:
        return embedding.embed(texts)

    def embed_query(self, text: str) -> list[float]:
        return embedding.embed([text], download=False)[0]


def make_embedder(name: str, dim: int = 512) -> Embedder:
    if name == "hash":
        return HashEmbedder(dim)
    if name == "fastembed":
        return MeaningEmbedder()
    raise ValueError(f"unknown embedder {name!r}; available: hash, fastembed")


def _pack(vec: list[float]) -> bytes:
    return array.array("f", vec).tobytes()


def _unpack(blob: bytes) -> array.array:
    a = array.array("f")
    a.frombytes(blob)
    return a


# ---------------------------------------------------------------------------------------------- the store


@dataclass
class Hit:
    doc: int
    source: str
    heading: str
    text: str
    score: float
    url: str = ""

    def as_input(self) -> dict:
        out = {"source": self.source, "section": self.heading, "text": self.text, "score": round(self.score, 3)}
        return {**out, "url": self.url} if self.url else out


def migrate(con: sqlite3.Connection) -> None:
    """Migration 3: the tables as they first were, with no projects. On a newer database it does nothing."""
    # Individual statements, not executescript(): that would COMMIT the migration's open transaction (db.migrate).
    con.execute(
        "CREATE TABLE IF NOT EXISTS kb_docs (id INTEGER PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE,"
        " chars INTEGER NOT NULL, chunks INTEGER NOT NULL, embedder TEXT NOT NULL,"
        " masked_json TEXT NOT NULL DEFAULT '{}', uploaded_by TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL)"
    )
    con.execute(
        "CREATE TABLE IF NOT EXISTS kb_chunks (id INTEGER PRIMARY KEY, doc INTEGER NOT NULL REFERENCES kb_docs(id),"
        " ord INTEGER NOT NULL, heading TEXT NOT NULL DEFAULT '', text TEXT NOT NULL, vec BLOB NOT NULL)"
    )
    con.execute("CREATE INDEX IF NOT EXISTS kb_chunks_doc ON kb_chunks(doc)")


# Migration 10. AUTOINCREMENT: a removed document's number is never given to another project's document, so an old page
# or a slow reindex can't act on the wrong one.
_DOCS = """CREATE TABLE kb_docs_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  project TEXT REFERENCES projects(id) ON DELETE SET NULL, -- NULL and not shared: unassigned, served to nobody
  shared INTEGER NOT NULL DEFAULT 0,                       -- 1: an admin gave it to every project
  source TEXT NOT NULL DEFAULT 'upload',                   -- upload | confluence
  external_id TEXT NOT NULL DEFAULT '',                    -- the wiki page's id
  version INTEGER NOT NULL DEFAULT 0,                      -- the wiki page's version when it was read
  url TEXT NOT NULL DEFAULT '',
  note TEXT NOT NULL DEFAULT '',                           -- why a wiki page has no passages
  name TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  chars INTEGER NOT NULL,
  chunks INTEGER NOT NULL,
  embedder TEXT NOT NULL,
  masked_json TEXT NOT NULL DEFAULT '{}',
  uploaded_by TEXT NOT NULL DEFAULT '',
  created_at REAL NOT NULL
)"""
_CHUNKS = """CREATE TABLE kb_chunks_new (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  doc INTEGER NOT NULL REFERENCES kb_docs_new(id) ON DELETE CASCADE,
  ord INTEGER NOT NULL,
  heading TEXT NOT NULL DEFAULT '',
  text TEXT NOT NULL,
  vec BLOB NOT NULL
)"""
_SPACES = """CREATE TABLE IF NOT EXISTS kb_spaces (
  project TEXT PRIMARY KEY REFERENCES projects(id) ON DELETE CASCADE,
  space TEXT NOT NULL,                      -- the Confluence space key
  added_by TEXT NOT NULL DEFAULT '',
  tried_at REAL,                            -- when a sync last started
  synced_at REAL,                           -- when one last read the whole space
  next_at REAL NOT NULL DEFAULT 0,          -- not before this
  asked INTEGER NOT NULL DEFAULT 0,         -- someone pressed "Sync now"
  status TEXT NOT NULL DEFAULT 'never',     -- never | running | ok | partial | error
  detail TEXT NOT NULL DEFAULT '',
  counts_json TEXT NOT NULL DEFAULT '{}'
)"""


def migrate_projects(con: sqlite3.Connection) -> None:
    """Migration 10: documents belong to projects. What was there goes to the only project, if there is exactly one;
    otherwise nobody can tell whose it is, so it is unassigned until an admin says. (With no project at all, the first
    start makes a `default` one and `projects.seed_default` puts them there, like the tickets.)

    The old table says the same text may exist once in the whole factory. SQLite can't drop that rule, so both tables
    are rebuilt. The transaction is already open, where foreign keys can't be switched off: the passages are moved
    first, so nothing points at the old documents when they go."""
    migrate(con)
    con.execute(_SPACES)
    if "project" not in {r[1] for r in con.execute("PRAGMA table_info(kb_docs)")}:
        old = "id, name, sha256, chars, chunks, embedder, masked_json, uploaded_by, created_at"
        owners = [r[0] for r in con.execute("SELECT id FROM projects LIMIT 2")]
        con.execute(_DOCS)
        con.execute(
            f"INSERT INTO kb_docs_new (project, {old}) SELECT ?, {old} FROM kb_docs",
            (owners[0] if len(owners) == 1 else None,),
        )
        con.execute(_CHUNKS)
        cols = "id, doc, ord, heading, text, vec"
        con.execute(f"INSERT INTO kb_chunks_new ({cols}) SELECT {cols} FROM kb_chunks")
        con.execute("DROP TABLE kb_chunks")
        con.execute("DROP TABLE kb_docs")
        con.execute("ALTER TABLE kb_docs_new RENAME TO kb_docs")  # the new passages follow the new name
        con.execute("ALTER TABLE kb_chunks_new RENAME TO kb_chunks")
    con.execute("CREATE INDEX IF NOT EXISTS kb_chunks_doc ON kb_chunks(doc)")
    con.execute("CREATE INDEX IF NOT EXISTS kb_docs_project ON kb_docs(project)")
    # The same text once per project; two wiki pages may say the same thing and are still two pages.
    con.execute("CREATE UNIQUE INDEX IF NOT EXISTS kb_docs_text ON kb_docs(project, sha256) WHERE source = 'upload'")
    con.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS kb_docs_page ON kb_docs(project, source, external_id)"
        " WHERE source != 'upload'"
    )


def adopt(con: sqlite3.Connection, project: str) -> None:
    """The first start made the first project: every document that was here is its."""
    con.execute("UPDATE kb_docs SET project = ? WHERE project IS NULL", (project,))


def release(con: sqlite3.Connection, project: str) -> None:
    """The project is about to be deleted. Its uploads become unassigned (the foreign key does that): a new project of
    the same name must not inherit them. Its wiki pages go: nothing would keep them up to date."""
    con.execute("DELETE FROM kb_docs WHERE project = ? AND source != 'upload'", (project,))


EVERYTHING = object()  # the scope of a person who looks after the whole factory; never used to answer a search


@dataclass
class _Ready:
    """A document's text, read, masked, cut and embedded: everything slow, done before the database is locked."""

    sha: str
    chars: int
    masked: dict
    chunks: list[Chunk]
    vecs: list[list[float]]
    name: str


class Store:
    def __init__(self, con: sqlite3.Connection, embedder: Embedder, spec, guard_spec=None, clock=None):
        """`spec` is config.RagSpec; `guard_spec` is config.GuardrailSpec (None: documents are stored unmasked)."""
        import time

        self.con, self.embedder, self.spec, self.guard = con, embedder, spec, guard_spec
        self.clock = clock or time.time

    @staticmethod
    def _where(project) -> tuple[str, list]:
        """The documents a project is served: its own and the shared ones. None (a ticket in no project) gets only the
        shared ones, never the unassigned."""
        if project is EVERYTHING:
            return "1", []
        if project is None:
            return "d.shared = 1", []
        if not isinstance(project, str) or not project:
            raise ValueError("say which project: its id, or None for the shared documents only")
        return "(d.project = ? OR d.shared = 1)", [project]

    # ---- write

    def _prepare(self, name: str, text: str, sha: str) -> _Ready:
        counts: dict[str, int] = {}
        if self.guard is not None and self.guard.enabled and self.guard.mask_documents:
            m = Masker(self.guard.kinds, self.guard.allow)
            text, name = m.mask(text), m.mask(name)
            counts = m.report.counts
        chunks = chunk_text(text, self.spec.chunk_chars, self.spec.overlap_chars)
        if not chunks:
            raise KnowledgeError(f"{name} produced no chunks")
        return _Ready(sha, len(text), counts, chunks, self.embedder.embed([c.embed_text for c in chunks]), name)

    def _write_chunks(self, doc: int, r: _Ready) -> None:
        self.con.executemany(
            "INSERT INTO kb_chunks (doc, ord, heading, text, vec) VALUES (?, ?, ?, ?, ?)",
            [(doc, c.ord, c.heading, c.text, _pack(v)) for c, v in zip(r.chunks, r.vecs, strict=True)],
        )

    def _same_text(self, project: str | None, sha: str) -> int | None:
        row = self.con.execute(
            "SELECT id FROM kb_docs WHERE source = 'upload' AND sha256 = ? AND project IS ?", (sha, project)
        ).fetchone()
        return row["id"] if row else None

    def add(self, name: str, data: bytes, *, project: str, uploaded_by: str = "", shared: bool = False) -> dict:
        """Extract, mask, chunk, embed and store one uploaded document in a project. Returns its row; `duplicate` is
        true when the project already has the same content (nothing is stored twice)."""
        if not isinstance(project, str) or not project:
            raise ValueError("say which project the document belongs to")
        name = re.sub(r"[^\w.\- ]+", "_", name.strip().rsplit("/", 1)[-1])[:120] or "document"
        text = extract_text(name, data)
        sha = hashlib.sha256(text.encode()).hexdigest()
        if (dup := self._same_text(project, sha)) is not None:
            return {**self.get(dup), "duplicate": True}
        r = self._prepare(name, text, sha)
        try:
            with transaction(self.con):
                doc = self.con.execute(
                    "INSERT INTO kb_docs (project, shared, name, sha256, chars, chunks, embedder, masked_json,"
                    " uploaded_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        *(project, int(shared), r.name, sha, r.chars, len(r.chunks), self.embedder.id),
                        *(json.dumps(r.masked), uploaded_by, self.clock()),
                    ),
                ).lastrowid
                self._write_chunks(doc, r)
        except sqlite3.IntegrityError:
            if (dup := self._same_text(project, sha)) is None:
                raise KnowledgeError(f"there is no project '{project}'") from None
            return {**self.get(dup), "duplicate": True}  # the same file, uploaded twice at once
        return {**self.get(doc), "duplicate": False}

    def put_page(
        self,
        project: str,
        source: str,
        external_id: str,
        version: int,
        name: str,
        url: str,
        html: bytes,
        *,
        still: Callable[[], bool] = lambda: True,
    ) -> dict | None:
        """Store or replace one wiki page. It keeps its row, so an admin's `shared` mark survives an edit. A page with
        no usable text keeps a row with no passages and the reason: its old passages must go, and the next sync must
        not read it again for nothing. `still` is asked once the database is locked: False (the space was unlinked
        while this page was being read) stores nothing and gives None."""
        name = " ".join(name.split())[:200] or "Untitled page"
        note, r = "", None
        try:
            text = extract_text("page.html", html)
            r = self._prepare(name, text, hashlib.sha256(text.encode()).hexdigest())
        except KnowledgeError:
            note = "too large to read" if len(html) > MAX_BYTES else "no text to read"
            name = self._mask_name(name)
        with transaction(self.con):
            if not still():
                return None
            values = (
                *(version, url, note, r.name if r else name, r.sha if r else "", r.chars if r else 0),
                *(len(r.chunks) if r else 0, self.embedder.id, json.dumps(r.masked if r else {}), self.clock()),
            )
            row = self.con.execute(
                "SELECT id FROM kb_docs WHERE project = ? AND source = ? AND external_id = ?",
                (project, source, external_id),
            ).fetchone()
            if row:
                doc = row["id"]
                self.con.execute("DELETE FROM kb_chunks WHERE doc = ?", (doc,))
                self.con.execute(
                    "UPDATE kb_docs SET version = ?, url = ?, note = ?, name = ?, sha256 = ?, chars = ?, chunks = ?,"
                    " embedder = ?, masked_json = ?, created_at = ? WHERE id = ?",
                    (*values, doc),
                )
            else:
                doc = self.con.execute(
                    "INSERT INTO kb_docs (version, url, note, name, sha256, chars, chunks, embedder, masked_json,"
                    " created_at, project, source, external_id, uploaded_by)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (*values, project, source, external_id, source),
                ).lastrowid
            if r:
                self._write_chunks(doc, r)
        return self.get(doc)

    def _mask_name(self, name: str) -> str:
        if self.guard is None or not (self.guard.enabled and self.guard.mask_documents):
            return name
        return Masker(self.guard.kinds, self.guard.allow).mask(name)

    def pages(self, project: str, source: str) -> dict[str, dict]:
        """The wiki pages a project holds, by their id in the wiki."""
        rows = self.con.execute(
            "SELECT id, external_id, version, url FROM kb_docs WHERE project = ? AND source = ?", (project, source)
        )
        return {r["external_id"]: dict(r) for r in rows}

    def assign(self, doc: int, *, project: str | None = None, shared: bool | None = None) -> dict:
        """Put an upload in a project, or give a document to every project (`shared`), or take that back."""
        d = self.get(doc)
        if project is not None and d["source"] != "upload" and project != d["project"]:
            raise KnowledgeError("a wiki page belongs to the project its space is linked to")
        try:
            self.con.execute(
                "UPDATE kb_docs SET project = COALESCE(?, project), shared = COALESCE(?, shared) WHERE id = ?",
                (project, None if shared is None else int(shared), doc),
            )
        except sqlite3.IntegrityError:
            if not self.con.execute("SELECT 1 FROM projects WHERE id = ?", (project,)).fetchone():
                raise KnowledgeError(f"there is no project '{project}'") from None
            raise KnowledgeError("that project already has a document with the same text") from None
        return self.get(doc)

    def remove(self, doc: int) -> bool:
        with transaction(self.con):
            self.con.execute("DELETE FROM kb_chunks WHERE doc = ?", (doc,))
            n = self.con.execute("DELETE FROM kb_docs WHERE id = ?", (doc,)).rowcount
        return bool(n)

    def reindex(self, project) -> int:
        """Re-embed the documents a project is served (EVERYTHING: all of them) with the current embedder, after
        changing `rag.embedder` or its dimension. One document at a time, so a stop half-way loses nothing."""
        where, args = self._where(project)
        total = 0
        for d in self.con.execute(f"SELECT d.id, d.sha256 FROM kb_docs d WHERE {where} ORDER BY d.id", args).fetchall():
            rows = self.con.execute("SELECT id, heading, text FROM kb_chunks WHERE doc = ? ORDER BY id", (d["id"],))
            chunks = [(r["id"], Chunk(0, r["heading"], r["text"]).embed_text) for r in rows]
            vecs = self.embedder.embed([t for _, t in chunks])
            with transaction(self.con):
                now = self.con.execute("SELECT sha256 FROM kb_docs WHERE id = ?", (d["id"],)).fetchone()
                if now is None or now["sha256"] != d["sha256"]:
                    continue  # removed or replaced meanwhile, by something that used the current embedder
                self.con.executemany(
                    "UPDATE kb_chunks SET vec = ? WHERE id = ?",
                    [(_pack(v), i) for v, (i, _) in zip(vecs, chunks, strict=True)],
                )
                self.con.execute("UPDATE kb_docs SET embedder = ? WHERE id = ?", (self.embedder.id, d["id"]))
            total += len(chunks)
        return total

    # ---- read

    def get(self, doc: int) -> dict:
        r = self.con.execute("SELECT * FROM kb_docs WHERE id = ?", (doc,)).fetchone()
        if r is None:
            raise KeyError(f"no document {doc}")
        return self._doc(r)

    @staticmethod
    def _doc(r: sqlite3.Row) -> dict:
        d = dict(r)
        d["masked"] = json.loads(d.pop("masked_json") or "{}")
        d["shared"] = bool(d["shared"])
        d["unassigned"] = d["project"] is None and not d["shared"]
        return d

    def docs(self, project) -> list[dict]:
        where, args = self._where(project)
        rows = self.con.execute(f"SELECT d.* FROM kb_docs d WHERE {where} ORDER BY d.id DESC", args)
        return [self._doc(r) for r in rows]

    def unassigned(self) -> list[dict]:
        """Documents no project is served, waiting for an admin to say whose they are."""
        rows = self.con.execute("SELECT * FROM kb_docs WHERE project IS NULL AND shared = 0 ORDER BY id DESC")
        return [self._doc(r) for r in rows]

    def stale(self, project) -> bool:
        """Some of the project's vectors were made by another embedder than the configured one: search leaves those
        documents out, because it would compare unlike things."""
        where, args = self._where(project)
        q = f"SELECT 1 FROM kb_docs d WHERE {where} AND d.chunks > 0 AND d.embedder != ? LIMIT 1"
        return bool(self.con.execute(q, (*args, self.embedder.id)).fetchone())

    def count(self, project) -> int:
        where, args = self._where(project)
        q = f"SELECT COUNT(*) FROM kb_chunks c JOIN kb_docs d ON d.id = c.doc WHERE {where}"
        return self.con.execute(q, args).fetchone()[0]

    def search(
        self, query: str, *, project: str | None, k: int | None = None, min_score: float | None = None
    ) -> list[Hit]:
        """The passages closest to `query` among the documents `project` is served. There is no way to search every
        project at once, and no default: leaving `project` out is an error."""
        if project is EVERYTHING:
            raise ValueError("a search is always for one project")
        where, args = self._where(project)
        k = self.spec.top_k if k is None else k
        floor = min_score if min_score is not None else self.spec.min_score
        floor = self.embedder.floor if floor is None else floor
        rows = self.con.execute(
            "SELECT c.id, c.doc, c.heading, c.text, c.vec, d.name, d.url FROM kb_chunks c JOIN kb_docs d"
            f" ON d.id = c.doc WHERE {where} AND d.embedder = ?",
            (*args, self.embedder.id),
        ).fetchall()
        if not query.strip() or not rows:
            return []
        q = self.embedder.embed_query(query)
        scored: list[tuple[float, sqlite3.Row]] = []
        for r in rows:
            v = _unpack(r["vec"])
            if len(v) != len(q):
                continue
            s = sum(map(operator.mul, q, v))  # both unit length: the dot product is the cosine
            if s >= floor:
                scored.append((s, r))
        scored.sort(key=lambda x: -x[0])
        return [Hit(r["doc"], r["name"], r["heading"], r["text"], s, r["url"]) for s, r in scored[:k]]
