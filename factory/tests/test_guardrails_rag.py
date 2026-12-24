from __future__ import annotations

import base64
import json

import pytest
from fastapi.testclient import TestClient

from swfactory.config import GuardrailSpec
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


DOC = """# Billing

Customers are billed monthly. Invoices go out on the first of the month.

## Refunds

A refund is allowed within 30 days. Refunds go back to the original payment method.

## Disputes

A dispute freezes the invoice until it is resolved by the finance team.
"""


# ---------------------------------------------------------------- the knowledge reaches the agents


def test_retrieved_knowledge_is_an_input_to_pm_and_tpm_and_is_masked(knows, line):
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


def test_console_upload_list_search_delete(knows, api):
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


def test_console_upload_rejects_bad_files_and_needs_the_write_headers(knows, api, factory_root):
    ok = lambda name, b64: api.post("/api/knowledge", json={"name": name, "content_b64": b64})  # noqa: E731
    assert ok("x.exe", base64.b64encode(b"MZ").decode()).status_code == 400
    assert ok("x.md", "***not base64***").status_code == 400
    from swf_knowledge import documents

    assert ok("x.md", "A" * (documents.MAX_BYTES * 2)).status_code == 413
    bare = TestClient(create_app(factory_root))
    assert bare.post("/api/knowledge", json={"name": "a.md", "content_b64": ""}).status_code == 403
    assert bare.delete("/api/knowledge/1").status_code == 403


def test_guardrail_preview_endpoint(api):
    r = api.post("/api/guardrails/preview", json={"text": "write to bob@x.com"}).json()
    assert r == {"enabled": True, "masked": "write to [EMAIL_1]", "counts": {"email": 1}}
