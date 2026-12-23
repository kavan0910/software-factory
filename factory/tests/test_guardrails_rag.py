from __future__ import annotations

import base64
import io
import json
import zipfile

import pytest
from fastapi.testclient import TestClient

from swfactory import db, rag
from swfactory.config import GuardrailSpec, RagSpec
from swfactory.console.app import create_app
from swfactory.guardrails import Masker, mask_inputs
from swfactory.service import Operator

# ---------------------------------------------------------------- guardrails


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("mail jane.doe+x@example.co.uk now", "email"),
        ("call +1 (415) 555-0132 today", "phone"),
        ("call 415-555-0132", "phone"),
        ("call +447911123456", "phone"),
        ("ssn 123-45-6789", "ssn"),
        ("card 4111 1111 1111 1111", "credit_card"),
        ("card 4111-1111-1111-1111", "credit_card"),
        ("iban GB82 WEST 1234 5698 7654 32", "iban"),
        ("from 203.0.113.42 only", "ip"),
        ("DOB: 04/12/1988", "dob"),
        ("born on 4 March 1990", "dob"),
        ("clone https://bob:hunter22@git.example.com/x.git", "url_credentials"),
        ("password = s3cretPass!", "secret"),
        ("key AKIAABCDEFGHIJKLMNOP", "secret"),
        ("My name is Priya Raman and I", "name"),
        ("Dr. Alvarez said", "name"),
        ("ship to 221 Baker Street, Apt 4", "address"),
    ],
)
def test_each_kind_of_personal_data_is_masked(text, kind):
    m = Masker()
    out = m.mask(text)
    assert f"[{kind.upper()}_1]" in out, out
    assert m.report.counts.get(kind) == 1


@pytest.mark.parametrize(
    "text",
    [
        "FACT-12 depends on FACT-13",
        "Export at 1800000000.0 seconds, port 8787, version 2.14.4",
        "Released 2026-12-15 at 10:30:00",
        "Call 127.0.0.1 or 0.0.0.0 locally",
        "A card number that fails the check: 4111 1111 1111 1112",
        "name: string and Name the field",
        "The password policy needs 12 characters",
        "id 123456789012 and total 1,234,567.89",
    ],
)
def test_ordinary_text_is_left_alone(text):
    assert Masker().mask(text) == text


def test_the_same_value_gets_the_same_placeholder_and_different_values_differ():
    m = Masker()
    out = m.mask("a@x.com wrote to b@x.com, then A@X.com again")
    assert out == "[EMAIL_1] wrote to [EMAIL_2], then [EMAIL_1] again"
    assert m.report.counts == {"email": 3}


def test_a_name_cue_is_kept_and_only_the_name_is_masked():
    assert Masker().mask("My name is Priya Raman.") == "My name is [NAME_1]."


def test_allow_list_and_kind_selection():
    m = Masker(kinds=["email"], allow=[r"noreply@example\.com"])
    assert m.mask("noreply@example.com and bob@example.com 415-555-0132") == (
        "noreply@example.com and [EMAIL_1] 415-555-0132"
    )
    with pytest.raises(ValueError):
        Masker(kinds=["nope"])
    with pytest.raises(ValueError):
        GuardrailSpec(kinds=["nope"])


def test_nested_inputs_are_masked_but_code_carrying_keys_are_not():
    spec = GuardrailSpec()
    inputs = {
        "ticket": {"title": "Email bob@x.com", "n": 3},
        "answers": ["call 415-555-0132"],
        "files": {"a.py": 'EMAIL = "bob@x.com"'},
        "diff": "+ bob@x.com",
    }
    out, report = mask_inputs(inputs, spec)
    assert out["ticket"] == {"title": "Email [EMAIL_1]", "n": 3}
    assert out["answers"] == ["call [PHONE_1]"]
    assert out["files"] == inputs["files"] and out["diff"] == inputs["diff"]
    assert report.counts == {"email": 1, "phone": 1}
    assert inputs["ticket"]["title"] == "Email bob@x.com"  # the caller's data is not mutated
    off, rep = mask_inputs(inputs, GuardrailSpec(enabled=False))
    assert off is inputs and rep.total == 0


def test_a_model_never_sees_personal_data_but_the_ticket_still_runs(line):
    key = line.ticket(
        title="Email receipts to customers",
        desc="Send to jane.doe@example.com, phone 415-555-0132. My name is Jane Doe.",
    )
    line.tick()
    pm = next(c for c in line.harness.calls if c.role == "pm" and c.stage == "clarify")
    blob = json.dumps(pm.inputs)
    assert "jane.doe@example.com" not in blob and "415-555-0132" not in blob and "Jane Doe" not in blob
    assert "[EMAIL_1]" in blob and "[PHONE_1]" in blob and "[NAME_1]" in blob
    ev = line.events("pii_masked")
    assert ev and json.loads(ev[0]["detail"])["email"] == 1
    assert "jane.doe" not in ev[0]["detail"]  # counts only, never values
    # the run record on disk is masked too
    rec = next((line.f.path(line.f.spec.paths.runs) / key / "pm").glob("*/input.json")).read_text()
    assert "jane.doe@example.com" not in rec
    # the creator's reply is masked on its way to the next agent call
    line.say(key, "1. Reach me at 415-555-0199\n2. b\n3. c")
    line.tick()
    later = [c for c in line.harness.calls if c.role == "pm" and c.stage == "spec"][-1]
    assert "415-555-0199" not in json.dumps(later.inputs)


def test_the_guardrail_can_be_turned_off(factory_root):
    import yaml
    from conftest import Line

    cfg = yaml.safe_load((factory_root / "factory.yaml").read_text())
    cfg["guardrails"] = {"enabled": False}
    (factory_root / "factory.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    ln = Line(factory_root)
    ln.ticket(desc="mail jane@example.com")
    ln.tick()
    pm = next(c for c in ln.harness.calls if c.role == "pm")
    assert "jane@example.com" in json.dumps(pm.inputs)


# ---------------------------------------------------------------- chunking


DOC = """# Billing

Customers are billed monthly. Invoices go out on the first of the month.

## Refunds

A refund is allowed within 30 days. Refunds go back to the original payment method.

## Disputes

A dispute freezes the invoice until it is resolved by the finance team.
"""


def test_chunks_follow_headings_and_keep_their_path():
    chunks = rag.chunk_text(DOC)
    assert [c.heading for c in chunks] == ["Billing", "Billing > Refunds", "Billing > Disputes"]
    assert "30 days" in chunks[1].text and "Refunds" in chunks[1].embed_text


def test_long_text_is_split_within_the_limit_with_overlap():
    para = " ".join(f"Sentence number {i} says something useful about the system." for i in range(80))
    chunks = rag.chunk_text(para, chunk_chars=400, overlap_chars=80)
    assert len(chunks) > 5
    assert all(len(c.text) <= 400 for c in chunks)
    assert [c.ord for c in chunks] == list(range(len(chunks)))
    words = chunks[2].text.split()[:4]
    assert " ".join(words) in chunks[1].text  # the overlap carries the end of the previous chunk forward
    assert rag.chunk_text("") == []


def test_a_word_longer_than_the_limit_still_terminates():
    chunks = rag.chunk_text("x" * 5000, chunk_chars=300, overlap_chars=0)
    assert chunks and all(len(c.text) <= 300 for c in chunks)
    with pytest.raises(ValueError):
        rag.chunk_text("a", chunk_chars=100)
    with pytest.raises(ValueError):
        RagSpec(chunk_chars=400, overlap_chars=300)


# ---------------------------------------------------------------- embedding and store


def test_embedding_is_deterministic_unit_length_and_ranks_related_text_higher():
    e = rag.HashEmbedder(256)
    a, b, c = e.embed(
        ["refund within thirty days", "refunds are allowed within thirty days", "kubernetes pod autoscaling"]
    )
    assert a == e.embed(["refund within thirty days"])[0]
    assert abs(sum(x * x for x in a) - 1) < 1e-6
    dot = lambda u, v: sum(x * y for x, y in zip(u, v, strict=True))  # noqa: E731
    assert dot(a, b) > 0.5 > dot(a, c)
    assert e.embed([""])[0] == [0.0] * 256


@pytest.fixture
def store():
    con = db.connect(":memory:")
    con.execute("INSERT INTO projects (id, name, created_at) VALUES ('p', 'P', 1)")
    return rag.Store(con, rag.make_embedder("hash", 512), RagSpec(), GuardrailSpec())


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
    other = rag.Store(store.con, rag.HashEmbedder(128), RagSpec(dim=128))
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
        ("big.txt", b"x" * (rag.MAX_BYTES + 1), "limit"),
    ]:
        with pytest.raises(rag.KnowledgeError, match=msg):
            store.add(name, data, project="p")


# ---------------------------------------------------------------- the knowledge reaches the agents


def test_retrieved_knowledge_is_an_input_to_pm_and_tpm_and_is_masked(line):
    ops = Operator(line.f, con=line.con, tracker=line.tracker, clock=line.clock)
    r = ops.kb_add("billing.md", DOC.encode() + b"\nFinance contact: finance@corp.com\n")
    assert r["ok"]
    key = line.ticket(title="Allow customers to request a refund", desc="Refund an invoice within the allowed window.")
    line.tick()
    pm = next(c for c in line.harness.calls if c.role == "pm" and c.stage == "clarify")
    assert pm.inputs["knowledge"][0]["source"] == "billing.md"
    assert "30 days" in json.dumps(pm.inputs["knowledge"])
    assert "finance@corp.com" not in json.dumps(pm.inputs)
    dev_like = [c for c in line.harness.calls if c.role not in ("pm", "tpm", "lead")]
    assert all("knowledge" not in c.inputs for c in dev_like)
    used = line.events("knowledge_used")
    assert used and "billing.md" in used[0]["detail"]
    assert line.state(key)  # the ticket moved on as usual


def test_no_documents_means_no_knowledge_input(line):
    line.ticket()
    line.tick()
    assert all("knowledge" not in c.inputs for c in line.harness.calls)


# ---------------------------------------------------------------- console API


@pytest.fixture
def api(factory_root):
    c = TestClient(create_app(factory_root))
    c.get("/api/state")  # picks up the session cookie
    c.headers.update({"X-Factory": "1"})
    return c


def test_console_upload_list_search_delete(api):
    body = {"name": "billing.md", "content_b64": base64.b64encode(DOC.encode()).decode()}
    r = api.post("/api/knowledge", json=body)
    assert r.status_code == 200 and r.json()["chunks"] == 3
    listing = api.get("/api/knowledge").json()
    assert [d["name"] for d in listing["docs"]] == ["billing.md"] and ".docx" in listing["supported"]
    hits = api.post("/api/knowledge/search", json={"query": "refund within 30 days"}).json()["hits"]
    assert hits[0]["section"] == "Billing > Refunds"
    assert api.post("/api/knowledge/reindex").json()["chunks"] == 3
    doc = listing["docs"][0]["id"]
    assert api.delete(f"/api/knowledge/{doc}").status_code == 200
    assert api.delete(f"/api/knowledge/{doc}").status_code == 404


def test_console_upload_rejects_bad_files_and_needs_the_write_headers(api, factory_root):
    ok = lambda name, b64: api.post("/api/knowledge", json={"name": name, "content_b64": b64})  # noqa: E731
    assert ok("x.exe", base64.b64encode(b"MZ").decode()).status_code == 400
    assert ok("x.md", "***not base64***").status_code == 400
    assert ok("x.md", "A" * (rag.MAX_BYTES * 2)).status_code == 413
    bare = TestClient(create_app(factory_root))
    assert bare.post("/api/knowledge", json={"name": "a.md", "content_b64": ""}).status_code == 403
    assert bare.delete("/api/knowledge/1").status_code == 403


def test_guardrail_preview_endpoint(api):
    r = api.post("/api/guardrails/preview", json={"text": "write to bob@x.com"}).json()
    assert r == {"enabled": True, "masked": "write to [EMAIL_1]", "counts": {"email": 1}}
