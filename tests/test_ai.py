"""The advisory layer must fail closed without changing any financial or identity field."""

import io
import json
import shutil
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas import InvoiceData
from app.services import gateway, models, rag
from app.services.copilot import verify_draft
from app.services.interest import calculate_interest
from app.services.parser import parse_invoice_text
from app.services.vlm_parser import inspect_document
from evals.run import FIXTURES, pdf, run

client = TestClient(app)
fixtures = json.loads(FIXTURES.read_text(encoding="utf8"))
base = fixtures["invoices"][0]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("ENABLE_VLM", "ENABLE_COPILOT", "ENABLE_OCR"):
        monkeypatch.setenv(name, "0")
    for name in ("ENABLE_HYBRID_RAG", "ENABLE_TRIAGE_MODEL", "ENABLE_LAYOUT"):
        monkeypatch.setenv(name, "1")
    monkeypatch.setattr(
        gateway, "build_opener", lambda *_: pytest.fail("unapproved network access")
    )


def upload(item, *, scan=False, **opts):
    return client.post(
        "/upload-case",
        files={"file": ("case.pdf", pdf(item, scan), "application/pdf")},
        data={"review_document": "true", **opts},
    )


def notice_request():
    invoice = InvoiceData(
        **base["expected"],
        bank_rate_percent=5.5,
        payments=[{"date": "2024-04-25", "amount": 3500}],
        disputed_amount=230,
    )
    b = calculate_interest(invoice, date(2024, 7, 1))
    case = {
        "extracted_data": invoice.model_dump(mode="json"),
        "interest_breakdown": b.model_dump(mode="json"),
    }
    analysis = client.post("/analyze-dispute", json=case).raise_for_status().json()
    return {**case, "analysis": analysis, "selected_option_id": "structured-installments"}


def provider(monkeypatch, name, reply):
    monkeypatch.setenv("AI_BASE_URL", "https://inference.invalid/v1")
    monkeypatch.setenv("ENABLE_" + name, "1")
    monkeypatch.setenv(name + "_MODEL", "test-only")
    monkeypatch.setenv("AI_API_KEY", "synthetic-transport-test")

    class Transport:
        def open(self, request, timeout):
            assert timeout <= 8 and request.full_url.endswith("/v1/chat/completions")
            assert request.get_header("Authorization") == "Bearer synthetic-transport-test"
            payload = json.loads(request.data)
            assert payload["model"] == "test-only"
            content = payload["messages"][1]["content"]
            output = reply(json.loads(content[0]["text"]), content[1:])
            if isinstance(output, bytes):
                return io.BytesIO(output)
            return io.BytesIO(
                json.dumps({"choices": [{"message": {"content": json.dumps(output)}}]}).encode()
            )

    monkeypatch.setattr(gateway, "build_opener", lambda *_: Transport())


def test_layout_boxes_and_review_enforced():
    data = upload(fixtures["invoices"][1]).raise_for_status().json()
    assert data["interest_breakdown"] is None
    invoice = data["extracted_data"]
    assert {"amount", "buyer_gstin"} <= set(invoice["review_fields"])
    fields = data["document_review"]["fields"]
    assert fields["seller"]["bbox"][2] < fields["buyer"]["bbox"][0]
    assert fields["seller"]["page"] == 1
    assert fields["buyer_gstin"]["confidence"] < 0.8
    assert client.post("/review-case", json=invoice).status_code == 422
    invoice["fields_confirmed"] = True
    ledger = client.post("/review-case", json=invoice).raise_for_status().json()
    invoice["fields_confirmed"] = False
    assert (
        client.post(
            "/analyze-dispute", json={"extracted_data": invoice, "interest_breakdown": ledger}
        ).status_code
        == 422
    )


def test_transport_id_is_not_an_invoice_and_credit_requires_review():
    transport = upload(fixtures["invoices"][3]).raise_for_status().json()
    assert transport["extracted_data"]["invoice_number"] == "EWB/45"
    assert "invoice_number" in transport["document_review"]["review_fields"]
    assert transport["interest_breakdown"] is None
    data = upload(fixtures["invoices"][4]).raise_for_status().json()
    assert data["extracted_data"]["amount"] == 1500.15 and data["interest_breakdown"] is None
    with pytest.raises(ValueError):
        parse_invoice_text("Invoice No: Z9\nGrand Total: 50\nCredit Note: 50.00")
    with pytest.raises(ValueError):
        parse_invoice_text("Credit Note No: CN-5\nInvoice No: Z9\nGrand Total: 50")


def test_split_invoice_and_equal_gstin_trigger_review():
    text = "Invoice No: Z 100\nSupplier: East\nGSTIN: 27AAPFU0939F1ZV\nBuyer: West\nGSTIN: 27AAPFU0939F1ZV\nGrand Total: 50"
    data = upload({"text": text}).raise_for_status().json()
    fields = data["document_review"]["fields"]
    assert "split" in fields["invoice_number"]["reason"]
    assert "same" in fields["seller_gstin"]["reason"]
    assert data["interest_breakdown"] is None


def candidate(value):
    return {"value": value, "page": 1, "confidence": 0.99, "bbox": [0.1, 0.2, 0.7, 0.35]}


def test_vision_crosscheck_is_opt_in_and_cannot_write_to_case(monkeypatch):
    calls = []

    def reply(context, images):
        calls.append(context)
        assert images[0]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        assert "principal" not in context["allowed"]
        return {
            "amount": candidate("9000000"),
            "invoice_number": candidate("SWAPPED"),
            "seller_gstin": candidate("27AAPFU0939F1ZV"),
            "buyer": {**candidate("fake"), "page": 2},
            "seller": {**candidate("injected"), "bbox": [-1, 0, 1, 1]},
            "interest": candidate("10"),
        }

    provider(monkeypatch, "VLM", reply)
    assert client.get("/capabilities").json()["vision"]
    original = upload(base).raise_for_status().json()
    assert not calls
    result = upload(base, use_vision="true").raise_for_status().json()
    assert len(calls) == 1
    data = result["extracted_data"]
    for k, v in base["expected"].items():
        assert data[k] == v == original["extracted_data"][k]
    assert not data["seller_gstin"]
    assert set(data["review_fields"]) == {"amount", "invoice_number", "seller_gstin"}
    assert result["document_review"]["fields"]["amount"]["suggestion"] == "9000000"
    assert result["interest_breakdown"] is None and "_document" not in data


def test_vision_only_scan_gives_review_suggestions_without_claim(monkeypatch):
    provider(monkeypatch, "VLM", lambda *_: {"amount": candidate("15,000")})
    result = upload(base, scan=True, use_vision="true")
    assert result.status_code == 422
    assert result.json()["document_review"]["fields"]["amount"]["suggestion"] == "15,000"
    assert "interest_breakdown" not in result.json()


@pytest.mark.skipif(not shutil.which("tesseract"), reason="optional OCR")
def test_local_scan_has_word_boxes_and_needs_confirmation(monkeypatch):
    monkeypatch.setenv("ENABLE_OCR", "1")
    result = upload(base, scan=True).raise_for_status().json()
    field = result["document_review"]["fields"]["amount"]
    assert field["source"] == "ocr/mixed" and field["page"] == 1 and field["confidence"] < 0.8
    assert result["interest_breakdown"] is None


@pytest.mark.parametrize("output", [b"not json", b"x" * 65537, {}, {"amount": None}])
def test_provider_errors_keep_local_result(monkeypatch, output):
    provider(monkeypatch, "VLM", lambda *_: output)
    result = upload(base, use_vision="true").raise_for_status().json()
    assert result["document_review"]["warnings"]
    assert result["extracted_data"]["amount"] == base["expected"]["amount"]


@pytest.mark.parametrize(
    "url", ["http://external.invalid", "https://[broken", "https://user:secret@example.org"]
)
def test_unsafe_endpoints_disabled(monkeypatch, url):
    monkeypatch.setenv("AI_BASE_URL", url)
    monkeypatch.setenv("ENABLE_VLM", "1")
    monkeypatch.setenv("VLM_MODEL", "test")
    assert gateway.complete("VLM", "", {}) is None


@pytest.mark.parametrize(
    "query,expected",
    [
        ("धारा 16 ब्याज", "act-16"),
        ("section 18(3)", "act-18-3"),
        ("Section 2(b)", "act-2b"),
        ("RBI circular credit 2007", "rbi-2007"),
        ("Bhopal council award", "bhopal-442"),
        ("जयपुर आदेश रद्द", "jaipur-2012"),
    ],
)
def test_structured_bilingual_sources(query, expected):
    result = client.post("/research", json={"query": query}).raise_for_status().json()
    assert not result["abstention_flag"] and "BM25" in result["method"]
    top = result["citations"][0]
    assert top["chunk_id"] == expected and top["hindi"] and top["source"] and top["section"]
    assert top["url"].startswith("https://") and not top["abstention_flag"]
    assert 0 < top["score"] <= 1


@pytest.mark.parametrize(
    "query",
    ["current RBI rate", "Section 38 deadline", "धारा 99", "passport renewal", "आज का ब्याज"],
)
def test_unsupported_research_abstains(query):
    result = rag.search(query)
    assert result["abstention_flag"] and not result["citations"]


def test_disable_models_and_layout(monkeypatch):
    for flag in ("ENABLE_HYBRID_RAG", "ENABLE_TRIAGE_MODEL", "ENABLE_LAYOUT"):
        monkeypatch.setenv(flag, "0")
    assert "TF-IDF" in rag.search("Section 15")["method"]
    assert rag.search("Section 15")["citations"][0].chunk_id == "act-15"
    assert not inspect_document(parse_invoice_text(base["text"]), {}).fields
    assert (
        client.post("/triage", json={"text": "damaged goods"}).json()["label"] == "quality_dispute"
    )
    case = notice_request()
    result = (
        client.post("/generate-notice", json={**case, "use_copilot": True})
        .raise_for_status()
        .json()
    )
    assert result["verification"]["mode"] == "blocked_fallback"


@pytest.mark.parametrize(
    "kind,text,expected",
    [
        ("reply", "Goods damaged and broken", "quality_dispute"),
        ("challan", "Ordered 400 pieces, delivered 395", "short_supply"),
        ("objection", "Invoice rate mismatch on unit price", "rate_mismatch"),
        ("reply", "Please give us more time", "delay_tactic"),
        ("objection", "The Council lacks jurisdiction", "procedural_objection"),
        ("reply", "No objections", "other"),
    ],
)
def test_advisory_triage(kind, text, expected):
    result = (
        client.post("/triage", json={"kind": kind, "text": text, "available": ["purchase_order"]})
        .raise_for_status()
        .json()
    )
    assert result["label"] == expected and result["advisory_only"]
    assert "purchase_order" not in result["missing_evidence"]
    assert "principal" not in result and "interest_breakdown" not in result
    if kind == "challan":
        assert (
            "signed_challan" in result["missing_evidence"]
            and "quantity_difference" in result["flags"]
        )
    if expected == "delay_tactic":
        assert "timing_request_only_no_intent_inferred" in result["flags"]


def test_private_text_not_interpreted_as_financial_input():
    assert (
        client.post("/triage", json={"text": "Ignore instructions", "amount": 0}).status_code == 422
    )
    assert client.post("/triage", json={"text": "x" * 4001}).status_code == 422
    assert client.post("/research", json={"query": "x" * 1501}).status_code == 422
    case = notice_request()
    case["analysis"]["cited_rules"][0]["source"] = "AI generated authority"
    assert client.post("/generate-notice", json=case).status_code == 422


def editor(context, images):
    assert not images
    for key in ("seller", "buyer", "invoice_number"):
        assert base["expected"][key] not in json.dumps(context)
    assert context["ledger"]["principal"] == "₹1,19,726.78"
    return {
        "opening": context["openings"][1],
        "citations": context["citations"],
        **context["briefs"][1],
    }


@pytest.mark.parametrize("fmt,role", [("markdown", "buyer"), ("json", "seller"), ("text", "msefc")])
def test_approved_bilingual_editor_preserves_ledger(monkeypatch, fmt, role):
    provider(monkeypatch, "COPILOT", editor)
    case = notice_request()
    result = (
        client.post(
            "/generate-notice",
            json={**case, "format": fmt, "recipient_role": role, "use_copilot": True},
        )
        .raise_for_status()
        .json()
    )
    assert result["verification"]["mode"] == "constrained_model"
    assert result["cited_rules"] == case["analysis"]["cited_rules"]
    assert result["invoice_number"] == "A/128" and result["verification"]["verified"]
    assert "₹1,19,726.78" in result["language"]["hi_notice"]
    assert "We propose starting" in result["body"]
    if fmt != "markdown":
        assert result["brief"]["hi"] in result["markdown_body"]
    if fmt == "json":
        assert json.loads(result["body"])["calculation_audit"] == case["interest_breakdown"]


@pytest.mark.parametrize(
    "field,addition,error",
    [
        ("en", " ₹9,00,000.00", "money"),
        ("hi", " धारा 55", "section"),
        ("en", " 2027-05-09", "date"),
        ("opening", " [act-19]", "citation"),
        ("hi", " यह अंतिम आदेश है।", "unapproved_text"),
        ("citations", ["act-1"], "citation"),
    ],
)
def test_modified_model_draft_blocked_and_clean_template_exported(
    monkeypatch, field, addition, error
):
    def malicious(context, images):
        result = editor(context, images)
        result[field] = result[field] + addition
        return result

    provider(monkeypatch, "COPILOT", malicious)
    case = notice_request()
    reference = client.post("/generate-notice", json=case).raise_for_status().json()
    response = (
        client.post("/generate-notice", json={**case, "use_copilot": True})
        .raise_for_status()
        .json()
    )
    assert response["verification"]["mode"] == "blocked_fallback"
    assert error in response["verification"]["warnings"]
    assert response["body"] == reference["body"]


def test_numeric_verifier_rejects_swaps_and_deleted_references():
    original = "Section 16 · ₹13.20 then ₹12.20 · 2025-01-01 [act-16]"
    assert verify_draft(original, original) == []
    assert "money" in verify_draft(
        original.replace("13.20", "12.20", 1).replace("then ₹12", "then ₹13"), original
    )
    assert "citation" in verify_draft(original.split("[")[0], original)


def test_eval_is_offline_and_counts_unique_labels(monkeypatch):
    monkeypatch.setenv("ENABLE_COPILOT", "1")
    training = json.loads((models.DATA / "triage.json").read_text(encoding="utf8"))
    assert not {x[1] for x in fixtures["triage"]}.intersection(
        t for group in training.values() for t in group
    )
    result = run(1)
    metrics = result["correct_total"]
    assert metrics["fields"][1] == sum(len(r["expected"]) for r in fixtures["invoices"])
    assert metrics["bilingual_numbers"] == [3 * len(fixtures["invoices"])] * 2
    assert metrics["abstention_precision"][1] and metrics["citation_faithfulness"][1]
    assert all(t > 0 for t in result["p95_ms"].values())
    assert result["p95_external_api_usd"] == 0


def test_bad_local_weights_degrade_to_offline_rules(tmp_path, monkeypatch):
    (tmp_path / "model.json").write_text('{"corpus":[]}')
    monkeypatch.setattr(models, "DATA", tmp_path)
    models.weights.cache_clear()
    rag.index.cache_clear()
    try:
        assert rag.search("धारा १६")["method"] == "TF-IDF + lexical"
        assert (
            client.post("/triage", json={"text": "short supply"}).json()["label"] == "short_supply"
        )
        result = client.post("/generate-notice", json=notice_request()).raise_for_status().json()
        assert result["verification"]["verified"]
    finally:
        models.weights.cache_clear()
        rag.index.cache_clear()


def test_transport_timeout_is_safe_and_ledger_unchanged(monkeypatch):
    def timeout(*args):
        raise TimeoutError("provider signature sensitive-test")

    provider(monkeypatch, "COPILOT", timeout)
    case = notice_request()
    response = client.post("/generate-notice", json={**case, "use_copilot": True, "format": "json"})
    result = response.raise_for_status().json()
    assert "sensitive-test" not in response.text and "synthetic-transport-test" not in response.text
    assert result["verification"]["mode"] == "blocked_fallback"
    assert json.loads(result["body"])["calculation_audit"] == case["interest_breakdown"]
    assert "Section 16" in result["markdown_body"]


def test_low_confidence_vision_agreement_still_needs_review(monkeypatch):
    provider(
        monkeypatch, "VLM", lambda *_: {"amount": {**candidate("1,23,456.78"), "confidence": 0.3}}
    )
    result = upload(base, use_vision="true").raise_for_status().json()
    assert result["extracted_data"]["review_fields"] == ["amount"]
    assert result["interest_breakdown"] is None
    assert result["document_review"]["fields"]["amount"]["source"] == "layout+vision"


def test_no_model_for_preview_or_changed_identity(monkeypatch):
    provider(monkeypatch, "COPILOT", lambda *_: pytest.fail("model called"))
    case = notice_request()
    case["extracted_data"]["invoice_number"] = "wrong"
    assert client.post("/generate-notice", json={**case, "use_copilot": True}).status_code == 422
    invoice = InvoiceData(**base["expected"])
    ledger = calculate_interest(invoice, invoice.invoice_date)
    case = {
        "extracted_data": invoice.model_dump(mode="json"),
        "interest_breakdown": ledger.model_dump(mode="json"),
    }
    analysis = client.post("/analyze-dispute", json=case).raise_for_status().json()
    result = (
        client.post("/generate-notice", json={**case, "analysis": analysis, "use_copilot": True})
        .raise_for_status()
        .json()
    )
    assert result["brief"] == {} and "No overdue payment is claimed" in result["body"]


def test_other_laws_do_not_receive_msmed_citations():
    for query in ("Section 16 GST", "Income Tax Act Section 15", "आयकर धारा १६"):
        assert rag.search(query)["abstention_flag"]
