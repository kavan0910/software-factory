"""The document store: chunks, vectors, masking, and that one project's documents never reach another."""

from __future__ import annotations

import io
import json
import zipfile

import pytest
from swf_knowledge import documents, tables
from swf_knowledge.settings import Guardrails, Rag
from swf_records.parts import Project

ALPHA = b"# Refunds\n\nCustomers of Alpha may ask for a refund within 30 days of the invoice."
BETA = b"# Refunds\n\nCustomers of Beta may ask for a refund within 90 days of the invoice. Codename BLUEFIN."
QUERY = "how many days do customers have to ask for a refund of an invoice"


def knows(con, **born) -> None:
    """Tell the store which projects there are now, and when each was made."""
    tables.know(con, lambda: ([Project(p, p, (), at) for p, at in born.items()], []))


@pytest.fixture
def store():
    con = tables.connect(":memory:")
    knows(con, p=1, alpha=1, beta=1)
    return documents.Store(con, documents.make_embedder("hash", 512), Rag(), Guardrails())


# ---------------------------------------------------------------- chunking


DOC = """# Billing

Customers are billed monthly. Invoices go out on the first of the month.

## Refunds

A refund is allowed within 30 days. Refunds go back to the original payment method.

## Disputes

A dispute freezes the invoice until it is resolved by the finance team.
"""


def test_chunks_follow_headings_and_keep_their_path():
    chunks = documents.chunk_text(DOC)
    assert [c.heading for c in chunks] == ["Billing", "Billing > Refunds", "Billing > Disputes"]
    assert "30 days" in chunks[1].text and "Refunds" in chunks[1].embed_text


def test_long_text_is_split_within_the_limit_with_overlap():
    para = " ".join(f"Sentence number {i} says something useful about the system." for i in range(80))
    chunks = documents.chunk_text(para, chunk_chars=400, overlap_chars=80)
    assert len(chunks) > 5
    assert all(len(c.text) <= 400 for c in chunks)
    assert [c.ord for c in chunks] == list(range(len(chunks)))
    words = chunks[2].text.split()[:4]
    assert " ".join(words) in chunks[1].text  # the overlap carries the end of the previous chunk forward
    assert documents.chunk_text("") == []


def test_a_word_longer_than_the_limit_still_terminates():
    chunks = documents.chunk_text("x" * 5000, chunk_chars=300, overlap_chars=0)
    assert chunks and all(len(c.text) <= 300 for c in chunks)
    with pytest.raises(ValueError):
        documents.chunk_text("a", chunk_chars=100)
    with pytest.raises(ValueError):
        Rag(chunk_chars=400, overlap_chars=300)


# ---------------------------------------------------------------- embedding and store


def test_embedding_is_deterministic_unit_length_and_ranks_related_text_higher():
    e = documents.HashEmbedder(256)
    a, b, c = e.embed(
        ["refund within thirty days", "refunds are allowed within thirty days", "kubernetes pod autoscaling"]
    )
    assert a == e.embed(["refund within thirty days"])[0]
    assert abs(sum(x * x for x in a) - 1) < 1e-6
    dot = lambda u, v: sum(x * y for x, y in zip(u, v, strict=True))  # noqa: E731
    assert dot(a, b) > 0.5 > dot(a, c)
    assert e.embed([""])[0] == [0.0] * 256


def test_upload_chunk_embed_store_and_retrieve(store):
    doc = store.add("billing.md", DOC.encode(), project="p")
    assert doc["chunks"] == 3 and not doc["duplicate"] and doc["embedder"] == "hash-512"
    store.add("ops.txt", b"Deploys happen on Tuesday. Rollbacks are automatic when the canary fails.", project="p")
    hits = store.search("how long do customers have to ask for a refund?", project="p")
    assert hits[0].source == "billing.md" and hits[0].heading == "Billing > Refunds"
    assert store.search("canary rollback deploy", project="p")[0].source == "ops.txt"
    assert store.search("zebra quantum", project="p") == []  # nothing close enough: no filler context
    assert store.search("", project="p") == []


def test_same_content_is_stored_once_and_removal_drops_the_chunks(store):
    first = store.add("a.md", DOC.encode(), project="p")
    again = store.add("renamed.md", DOC.encode(), project="p")
    assert again["duplicate"] and again["id"] == first["id"] and len(store.docs("p")) == 1
    assert store.remove(first["id"]) and store.count("p") == 0 and not store.remove(first["id"])
    assert store.search("refund", project="p") == []


def test_uploaded_documents_are_masked_before_they_are_stored(store):
    text = b"# Support\n\nEscalate to Dr. Alvarez at alvarez@corp.com or 415-555-0132."
    doc = store.add("contacts.md", text, project="p")
    assert doc["masked"] == {"name": 1, "email": 1, "phone": 1}
    stored = " ".join(r["text"] for r in store.con.execute("SELECT text FROM kb_chunks"))
    assert "alvarez" not in stored.lower() and "555-0132" not in stored
    assert "[EMAIL_1]" in stored


def test_reindex_and_a_stale_index_is_not_searched(store):
    store.add("billing.md", DOC.encode(), project="p")
    other = documents.Store(store.con, documents.HashEmbedder(128), Rag(dim=128))
    assert other.stale("p") and other.search("refund", project="p") == []  # unlike vectors are never compared
    assert other.reindex("p") == 3 and not other.stale("p")
    assert other.search("refund 30 days", project="p")[0].heading == "Billing > Refunds"


def _docx(paragraphs: list[tuple[str, str]]) -> bytes:
    body = "".join(
        f"<w:p>{f'<w:pPr><w:pStyle w:val="{s}"/></w:pPr>' if s else ''}<w:r><w:t>{t}</w:t></w:r></w:p>"
        for s, t in paragraphs
    )
    xml = f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body>{body}</w:body></w:document>'
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("word/document.xml", xml)
    return buf.getvalue()


def test_file_types_and_their_errors(store):
    word = _docx([("Heading1", "Exports"), ("", "Users can export CSV files of their tasks.")])
    d = store.add("spec.docx", word, project="p")
    assert store.search("export csv tasks", project="p")[0].heading == "Exports" and d["chunks"] == 1
    page = (
        b"<html><style>p{}</style><h1>Limits</h1><p>Rate limit is 100 requests per minute.</p>"
        b"<script>x()</script></html>"
    )
    store.add("limits.html", page, project="p")
    hit = store.search("rate limit requests per minute", project="p")[0]
    assert hit.heading == "Limits" and "script" not in hit.text and "x()" not in hit.text
    for name, data, msg in [
        ("a.exe", b"MZ", "unsupported"),
        ("a.md", b"", "no text"),
        ("a.txt", b"abc\x00def", "binary"),
        ("a.docx", b"not a zip", "docx"),
        ("a.pdf", b"%PDF-1.4", "pdf"),
        ("big.txt", b"x" * (documents.MAX_BYTES + 1), "limit"),
    ]:
        with pytest.raises(documents.KnowledgeError, match=msg):
            store.add(name, data, project="p")


# ---------------------------------------------------------------- whose documents they are


def found(store, project) -> str:
    return json.dumps([h.as_input() for h in store.search(QUERY, project=project, k=20, min_score=0)])


def test_a_search_sees_its_own_project_and_what_an_admin_shared(store):
    a = store.add("alpha.md", ALPHA, project="alpha")
    store.add("beta.md", BETA, project="beta")
    assert "30 days" in found(store, "alpha") and "BLUEFIN" not in found(store, "alpha")
    assert "BLUEFIN" in found(store, "beta") and "30 days" not in found(store, "beta")
    assert found(store, None) == "[]"  # a ticket in no project
    store.assign(a["id"], shared=True)
    assert "30 days" in found(store, "beta") and "30 days" in found(store, None)
    assert "BLUEFIN" not in found(store, None)
    store.assign(a["id"], shared=False)
    assert "30 days" not in found(store, "beta") and "30 days" in found(store, "alpha")


def test_a_caller_that_forgets_the_project_gets_an_error_not_everything(store):
    store.add("alpha.md", ALPHA, project="alpha")
    with pytest.raises(TypeError):
        store.search(QUERY)
    with pytest.raises(TypeError):
        store.docs()
    for nothing in ("", 0, documents.EVERYTHING):
        with pytest.raises(ValueError):
            store.search(QUERY, project=nothing)
    with pytest.raises(ValueError):
        store.add("x.md", b"text here", project=None)
    with pytest.raises(documents.KnowledgeError, match="no project"):
        store.add("x.md", b"text here", project="gamma")


def test_the_same_text_may_live_in_two_projects_but_once_in_each(store):
    one = store.add("a.md", ALPHA, project="alpha")
    two = store.add("b.md", ALPHA, project="beta")
    assert not two["duplicate"] and one["id"] != two["id"]
    assert store.add("again.md", ALPHA, project="beta")["id"] == two["id"]


def test_an_old_document_only_switches_itself_off(store):
    store.add("alpha.md", ALPHA, project="alpha")
    store.add("beta.md", BETA, project="beta")
    now = documents.Store(store.con, documents.HashEmbedder(128), Rag(dim=128))
    now.reindex("beta")
    assert now.stale("alpha") and not now.stale("beta")
    assert "BLUEFIN" in found(now, "beta") and found(now, "alpha") == "[]"
    now.add("new.md", b"# New\n\nA refund of an invoice takes two days.", project="alpha")
    assert "two days" in found(now, "alpha") and "30 days" not in found(now, "alpha")  # the rest still works
    assert now.reindex("alpha") == 2 and not now.stale("alpha") and "30 days" in found(now, "alpha")


def test_deleting_a_project_leaves_its_uploads_to_nobody(store):
    con = store.con
    d = store.add("alpha.md", ALPHA, project="alpha")
    store.put_page("alpha", "confluence", "7", 1, "Page", "https://x", b"<p>wiki words</p>")
    con.execute("INSERT INTO kb_spaces (project, space) VALUES ('alpha', 'ENG')")
    knows(con, p=1, beta=1)
    assert [x["id"] for x in store.unassigned()] == [d["id"]]  # the wiki page is gone
    assert con.execute("SELECT COUNT(*) FROM kb_spaces").fetchone()[0] == 0
    knows(con, p=1, alpha=2, beta=1)
    assert found(store, "alpha") == "[]"  # a new project of the same name inherits nothing
    assert store.add("new.md", BETA, project="alpha")["id"] == 3  # the wiki page's number, 2, is not given out again
