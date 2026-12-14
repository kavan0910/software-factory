"""Lessons (layer 01, learning Loop 2): what one ticket teaches the next.

The Lead's retro writes candidate lessons as `pending`. A lesson goes `live` when the operator approves it or after it
has helped `live_after_helped` tickets, and is `retired` when it has been served `retire_after_unhelpful` times
without ever helping. Agents get the top-k most similar lessons for the creator, repo and work type, at most
`max_tokens` in all; pending lessons are served on trial (at most `trial_per_call`) so they can prove themselves.

Similarity is cosine over embeddings stored in SQLite. The default embedder is local feature hashing (no model
download, deterministic, fine at POC scale); `lessons.embedder: fastembed` switches to BAAI/bge-small via fastembed
when it is installed. At tens of thousands of lessons, sqlite-vec replaces the Python scan.
"""

from __future__ import annotations

import hashlib
import math
import re
import sqlite3
import struct
from typing import Protocol

from .config import LessonsSpec

DIM = 256


class Embedder(Protocol):
    def embed(self, text: str) -> list[float]: ...


class HashEmbedder:
    """Signed feature hashing of words and word pairs, L2-normalised."""

    def embed(self, text: str) -> list[float]:
        words = re.findall(r"[a-z0-9]+", text.lower())
        feats = words + [f"{a}_{b}" for a, b in zip(words, words[1:], strict=False)]
        v = [0.0] * DIM
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "big")
            v[h % DIM] += 1.0 if (h >> 63) & 1 else -1.0
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / n for x in v]


class FastEmbedder:  # pragma: no cover - optional dependency
    def __init__(self, model: str = "BAAI/bge-small-en-v1.5"):
        from fastembed import TextEmbedding

        self.m = TextEmbedding(model)

    def embed(self, text: str) -> list[float]:
        return [float(x) for x in next(iter(self.m.embed([text])))]


def make_embedder(spec: LessonsSpec) -> Embedder:
    return FastEmbedder() if spec.embedder == "fastembed" else HashEmbedder()


def _pack(v: list[float]) -> bytes:
    return struct.pack(f"{len(v)}f", *v)


def _unpack(b: bytes) -> list[float]:
    return list(struct.unpack(f"{len(b) // 4}f", b))


def cosine(a: list[float], b: list[float]) -> float:
    if len(a) != len(b):
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True))


class Lessons:
    def __init__(self, con: sqlite3.Connection, spec: LessonsSpec, embedder: Embedder | None = None):
        self.con, self.spec = con, spec
        self.emb = embedder or make_embedder(spec)

    # ---------------------------------------------------------------- writing

    def add(
        self,
        text: str,
        kind: str,
        now: float,
        *,
        creator: str | None = None,
        repo: str | None = None,
        work_type: str | None = None,
        question: str = "",
        answer: str = "",
        source_ticket: str | None = None,
        status: str = "pending",
        why: str = "",
    ) -> tuple[int, bool]:
        """Store a lesson unless a near-duplicate already exists in the same scope. Returns (id, created)."""
        v = self.emb.embed(f"{question} {answer} {text}")
        for r in self.con.execute(
            "SELECT id, embedding FROM lessons WHERE status != 'retired' AND kind = ? AND"
            " COALESCE(creator, '') = COALESCE(?, '') AND COALESCE(repo, '') = COALESCE(?, '')",
            (kind, creator, repo),
        ):
            if cosine(v, _unpack(r["embedding"])) >= 0.92:
                return r["id"], False
        cur = self.con.execute(
            "INSERT INTO lessons (text, kind, creator, repo, work_type, question, answer, source_ticket, status,"
            " embedding, why, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (text, kind, creator, repo, work_type, question, answer, source_ticket, status, _pack(v), why, now, now),
        )
        return cur.lastrowid, True

    def approve(self, lesson_id: int, by: str, now: float) -> None:
        """A person approves a lesson: live, and served to every creator's tickets (SEC-6)."""
        self.set_status(lesson_id, "live", f"approved by {by}", now)
        self.con.execute("UPDATE lessons SET approved_by = ? WHERE id = ?", (by, lesson_id))

    def set_status(self, lesson_id: int, status: str, why: str, now: float) -> None:
        if status not in ("pending", "live", "retired"):
            raise ValueError(f"unknown lesson status {status!r}")
        self.con.execute(
            "UPDATE lessons SET status = ?, why = ?, updated_at = ? WHERE id = ?", (status, why, now, lesson_id)
        )

    # ---------------------------------------------------------------- reading

    def _candidates(self, query: str, creator: str | None, repo: str | None, kinds: tuple[str, ...] | None):
        qv = self.emb.embed(query)
        rows = self.con.execute(
            # A factory-wide lesson (no creator) reaches other people's tickets only once a person approved it
            # (SEC-6): until then it serves only the creator whose ticket it came from, so a lesson learned from one
            # person's text can't steer everyone's agents.
            "SELECT * FROM lessons WHERE status IN ('live', 'pending') AND (repo IS NULL OR repo = ?)"
            " AND (creator = ? OR (creator IS NULL AND (approved_by IS NOT NULL"
            " OR (SELECT t.creator FROM tickets t WHERE t.key = lessons.source_ticket) IS ?)))",
            (repo, creator, creator),
        ).fetchall()
        out = []
        for r in rows:
            if kinds and r["kind"] not in kinds:
                continue
            sim = cosine(qv, _unpack(r["embedding"]))
            sim += 0.05 if r["creator"] and r["creator"] == creator else 0.0  # the same person's habits weigh more
            out.append((sim, r))
        return sorted(out, key=lambda x: -x[0])

    def retrieve(
        self,
        query: str,
        *,
        ticket: str,
        agent: str,
        now: float,
        creator: str | None = None,
        repo: str | None = None,
        kinds: tuple[str, ...] | None = None,
        min_similarity: float = 0.05,
    ) -> list[dict]:
        """The top-k lessons for this context, at most max_tokens (about 4 characters a token). Recorded as used."""
        budget = self.spec.max_tokens * 4
        trial = 0
        picked = []
        for sim, r in self._candidates(query, creator, repo, kinds):
            if len(picked) >= self.spec.top_k or sim < min_similarity:
                break
            if r["status"] == "pending":
                if trial >= self.spec.trial_per_call:
                    continue
                trial += 1
            if len(r["text"]) > budget:
                continue
            budget -= len(r["text"])
            picked.append({"id": r["id"], "text": r["text"], "status": r["status"], "kind": r["kind"]})
        for p in picked:
            fresh = self.con.execute(
                "INSERT OR IGNORE INTO lesson_uses (lesson_id, ticket, agent, at) VALUES (?, ?, ?, ?)",
                (p["id"], ticket, agent, now),
            ).rowcount
            if fresh:
                self.con.execute("UPDATE lessons SET used = used + 1 WHERE id = ?", (p["id"],))
        return picked

    def answer_for(self, question: str, creator: str, repo: str, min_similarity: float = 0.5) -> dict | None:
        """A past answer from this creator to a question like this one (evidence for a C2 assumption)."""
        for sim, r in self._candidates(question, creator, repo, ("clarify",)):
            if sim < min_similarity:
                break
            if r["answer"] and r["creator"] == creator:
                return {"id": r["id"], "answer": r["answer"], "similarity": round(sim, 2), "ticket": r["source_ticket"]}
        return None

    def mark_used(self, lesson_id: int, ticket: str, agent: str, now: float) -> None:
        fresh = self.con.execute(
            "INSERT OR IGNORE INTO lesson_uses (lesson_id, ticket, agent, at) VALUES (?, ?, ?, ?)",
            (lesson_id, ticket, agent, now),
        ).rowcount
        if fresh:
            self.con.execute("UPDATE lessons SET used = used + 1 WHERE id = ?", (lesson_id,))

    def used_on(self, ticket: str) -> list[int]:
        return [r[0] for r in self.con.execute("SELECT lesson_id FROM lesson_uses WHERE ticket = ?", (ticket,))]

    # ---------------------------------------------------------------- the gate

    def settle(self, ticket: str, helped_ids: set[int], now: float) -> dict:
        """After a ticket's retro: credit the lessons that helped, debit the rest, then promote or retire."""
        promoted, retired = [], []
        rows = self.con.execute(
            "SELECT lesson_id FROM lesson_uses WHERE ticket = ? AND settled = 0", (ticket,)
        ).fetchall()
        for (lid,) in rows:
            col = "helped" if lid in helped_ids else "unhelpful"
            self.con.execute(f"UPDATE lessons SET {col} = {col} + 1, updated_at = ? WHERE id = ?", (now, lid))
            self.con.execute("UPDATE lesson_uses SET settled = 1 WHERE lesson_id = ? AND ticket = ?", (lid, ticket))
            r = self.con.execute("SELECT * FROM lessons WHERE id = ?", (lid,)).fetchone()
            if r["status"] == "pending" and r["helped"] >= self.spec.live_after_helped:
                self.set_status(lid, "live", f"helped {r['helped']} tickets", now)
                promoted.append(lid)
            elif r["unhelpful"] >= self.spec.retire_after_unhelpful and (
                r["helped"] / (r["helped"] + r["unhelpful"]) < self.spec.retire_below_rate
            ):  # LRN-4: one early help no longer keeps a lesson forever
                self.set_status(lid, "retired", f"helped {r['helped']} of {r['helped'] + r['unhelpful']} tickets", now)
                retired.append(lid)
        return {"promoted": promoted, "retired": retired, "settled": len(rows)}

    def counts(self) -> dict[str, int]:
        rows = self.con.execute("SELECT status, COUNT(*) FROM lessons GROUP BY status").fetchall()
        return {r[0]: r[1] for r in rows}
