"""Knowledge base (RAG): documents the operator uploads, chunked, embedded and stored, then retrieved to give the
PM, TPM and Lead background on a ticket (product docs, glossaries, past decisions).

    upload -> extract text -> mask personal data (guardrails) -> chunk -> embed -> vector store (SQLite)
    ticket text -> embed -> cosine top-k over the chunks -> `knowledge` input on the agent call

* Extraction: .md .txt .rst .csv .json .yaml .log .html (stdlib), .docx (stdlib zip + XML), .pdf (needs `pypdf`).
* Chunking: heading and paragraph aware. A chunk carries its heading path ("Billing > Refunds") so a fragment keeps its
  context, is at most `chunk_chars` long, and overlaps the previous one by `overlap_chars` so an idea cut at a boundary
  is still whole in one of the two.
* Embedding: `hash` (default) is a local, deterministic feature-hashing embedder over words, word pairs and character
  trigrams. It has no network call and no spend, which fits the fake-harness default, and finds lexical overlap, not
  synonyms. The `Embedder` protocol is the seam for a model-backed embedder; the store records which embedder made
  each vector and `reindex` re-embeds everything after a change.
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
import re
import sqlite3
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import dataclass
from typing import Protocol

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
    id: str
    dim: int

    def embed(self, texts: list[str]) -> list[list[float]]: ...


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


def make_embedder(name: str, dim: int = 512) -> Embedder:
    if name == "hash":
        return HashEmbedder(dim)
    raise ValueError(f"unknown embedder {name!r}; available: hash")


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

    def as_input(self) -> dict:
        return {"source": self.source, "section": self.heading, "text": self.text, "score": round(self.score, 3)}


def migrate(con: sqlite3.Connection) -> None:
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


class Store:
    def __init__(self, con: sqlite3.Connection, embedder: Embedder, spec, guard_spec=None, clock=None):
        """`spec` is config.RagSpec; `guard_spec` is config.GuardrailSpec (None: documents are stored unmasked)."""
        import time

        self.con, self.embedder, self.spec, self.guard = con, embedder, spec, guard_spec
        self.clock = clock or time.time
        migrate(con)

    # ---- write

    def add(self, name: str, data: bytes, uploaded_by: str = "") -> dict:
        """Extract, mask, chunk, embed and store one document. Returns its row; `duplicate` is true when the same
        content was already uploaded (nothing is stored twice)."""
        name = re.sub(r"[^\w.\- ]+", "_", name.strip().rsplit("/", 1)[-1])[:120] or "document"
        text = extract_text(name, data)
        sha = hashlib.sha256(text.encode()).hexdigest()
        dup = self.con.execute("SELECT id FROM kb_docs WHERE sha256 = ?", (sha,)).fetchone()
        if dup:
            return {**self.get(dup["id"]), "duplicate": True}
        counts: dict[str, int] = {}
        if self.guard is not None and self.guard.enabled and self.guard.mask_documents:
            m = Masker(self.guard.kinds, self.guard.allow)
            text = m.mask(text)
            counts = m.report.counts
        chunks = chunk_text(text, self.spec.chunk_chars, self.spec.overlap_chars)
        if not chunks:
            raise KnowledgeError(f"{name} produced no chunks")
        vecs = self.embedder.embed([c.embed_text for c in chunks])
        self.con.execute("BEGIN IMMEDIATE")
        try:
            cur = self.con.execute(
                "INSERT INTO kb_docs (name, sha256, chars, chunks, embedder, masked_json, uploaded_by, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (name, sha, len(text), len(chunks), self.embedder.id, json.dumps(counts), uploaded_by, self.clock()),
            )
            doc = cur.lastrowid
            self.con.executemany(
                "INSERT INTO kb_chunks (doc, ord, heading, text, vec) VALUES (?, ?, ?, ?, ?)",
                [(doc, c.ord, c.heading, c.text, _pack(v)) for c, v in zip(chunks, vecs, strict=True)],
            )
            self.con.execute("COMMIT")
        except BaseException:
            self.con.execute("ROLLBACK")
            raise
        return {**self.get(doc), "duplicate": False}

    def remove(self, doc: int) -> bool:
        self.con.execute("BEGIN IMMEDIATE")
        try:
            self.con.execute("DELETE FROM kb_chunks WHERE doc = ?", (doc,))
            n = self.con.execute("DELETE FROM kb_docs WHERE id = ?", (doc,)).rowcount
            self.con.execute("COMMIT")
        except BaseException:
            self.con.execute("ROLLBACK")
            raise
        return bool(n)

    def reindex(self) -> int:
        """Re-embed every stored chunk with the current embedder (after changing `rag.embedder` or its dimension)."""
        rows = self.con.execute("SELECT id, heading, text FROM kb_chunks ORDER BY id").fetchall()
        texts = [f"{r['heading']}\n{r['text']}" if r["heading"] else r["text"] for r in rows]
        vecs = self.embedder.embed(texts) if texts else []
        self.con.execute("BEGIN IMMEDIATE")
        try:
            self.con.executemany(
                "UPDATE kb_chunks SET vec = ? WHERE id = ?",
                [(_pack(v), r["id"]) for v, r in zip(vecs, rows, strict=True)],
            )
            self.con.execute("UPDATE kb_docs SET embedder = ?", (self.embedder.id,))
            self.con.execute("COMMIT")
        except BaseException:
            self.con.execute("ROLLBACK")
            raise
        return len(rows)

    # ---- read

    def get(self, doc: int) -> dict:
        r = self.con.execute("SELECT * FROM kb_docs WHERE id = ?", (doc,)).fetchone()
        if r is None:
            raise KeyError(f"no document {doc}")
        d = dict(r)
        d["masked"] = json.loads(d.pop("masked_json") or "{}")
        return d

    def docs(self) -> list[dict]:
        return [self.get(r["id"]) for r in self.con.execute("SELECT id FROM kb_docs ORDER BY id DESC")]

    def stale(self) -> bool:
        """Some vectors were made by another embedder than the configured one: search would compare unlike things."""
        return bool(
            self.con.execute("SELECT 1 FROM kb_docs WHERE embedder != ? LIMIT 1", (self.embedder.id,)).fetchone()
        )

    def count(self) -> int:
        return self.con.execute("SELECT COUNT(*) FROM kb_chunks").fetchone()[0]

    def search(self, query: str, k: int | None = None, min_score: float | None = None) -> list[Hit]:
        k = self.spec.top_k if k is None else k
        floor = self.spec.min_score if min_score is None else min_score
        if not query.strip() or not self.count() or self.stale():
            return []
        q = self.embedder.embed([query])[0]
        scored: list[tuple[float, sqlite3.Row]] = []
        for r in self.con.execute(
            "SELECT c.id, c.doc, c.heading, c.text, c.vec, d.name FROM kb_chunks c JOIN kb_docs d ON d.id = c.doc"
        ):
            v = _unpack(r["vec"])
            if len(v) != len(q):
                continue
            s = sum(a * b for a, b in zip(q, v, strict=True))  # both unit length: the dot product is the cosine
            if s >= floor:
                scored.append((s, r))
        scored.sort(key=lambda x: -x[0])
        return [Hit(r["doc"], r["name"], r["heading"], r["text"], s) for s, r in scored[:k]]
