"""API error contracts and real text PDF round trip."""

import json

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.main import MAX_FILE, app

client = TestClient(app)
INVOICE = """Supplier: Mithila Packaging Works
Buyer: Kalinga Industrial Supply Pvt Ltd
Invoice No: INV-2026-041
Invoice Date: 2026-05-01
Due Date: 2026-06-15
Invoice Amount: INR 2,50,000.00
Written Agreement: Yes"""


def pdf(text, pages=1, locked=False):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((30, 50), text)
        for _ in range(1, pages):
            doc.new_page()
        if locked:
            return doc.tobytes(
                encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner", user_pw="reader"
            )
        return doc.tobytes()


def upload(content, name="invoice.pdf", **params):
    return client.post(
        "/upload-case", params=params, files={"file": (name, content, "application/pdf")}
    )


@pytest.mark.parametrize(
    "data,code,message",
    [
        (b"", 400, "empty"),
        (b"hello", 400, "PDF"),
        (b"%PDF-invalid", 422, "PDF"),
        (pdf(""), 422, "OCR"),
        (pdf("Tax invoice"), 422, "amount"),
        (pdf("Total: 123"), 422, "supplier"),
        (pdf(INVOICE, locked=True), 422, "password"),
        (pdf(INVOICE, pages=21), 422, "20 pages"),
        (pdf(INVOICE.replace("2026-05-01", "31/02/2026")), 422, "date"),
        (pdf(INVOICE.replace("Invoice Date:", "Other:")), 422, "acceptance"),
        (b"%PDF-" + b"x" * MAX_FILE, 413, "5 MiB"),
        (b"x" * (MAX_FILE + 65537), 413, "5 MiB"),
    ],
)
def test_rejected_upload(data, code, message):
    result = upload(data)
    assert result.status_code == code, result.text
    assert message in result.json()["detail"]


def test_wrong_multipart():
    assert upload(b"invalid", "a.txt").status_code == 400
    assert client.post("/upload-case").status_code == 422
    malformed = client.post(
        "/upload-case", headers={"Content-Type": "multipart/form-data"}, content=b"bad"
    )
    assert malformed.status_code == 400 and malformed.json()["detail"]


def test_acceptance_override_and_integrity():
    uploaded = upload(pdf(INVOICE), acceptance_date="2026-05-02").json()
    assert uploaded["extracted_data"]["amount"] == 250000
    assert uploaded["interest_breakdown"]["payment_deadline"] == "2026-06-15"
    assert uploaded["extracted_data"]["acceptance_date"] == "2026-05-02"
    case = {k: uploaded[k] for k in ("extracted_data", "interest_breakdown")}
    analysis = client.post("/analyze-dispute", json={**case, "installments": 24}).json()
    for role, fmt in [("buyer", "markdown"), ("seller", "json"), ("msefc", "text")]:
        result = client.post(
            "/generate-notice",
            json={
                **case,
                "analysis": analysis,
                "recipient_role": role,
                "format": fmt,
                "selected_option_id": "structured-installments",
            },
        )
        assert result.status_code == 200, result.text
        notice = result.json()
        assert notice["disclaimer"] in notice["body"]
        assert "INV-2026-041" in notice["body"]
        if fmt == "json":
            packet = json.loads(notice["body"])
            assert packet["selected_option"]["installment_count"] == 24
            assert packet["addressee"].startswith("To the supplier")
    analysis["settlement_options"][0]["total_payable"] += 1
    assert client.post("/generate-notice", json={**case, "analysis": analysis}).status_code == 422
    case["interest_breakdown"]["accrued_interest"] += 1
    assert client.post("/analyze-dispute", json=case).status_code == 422


def test_ambiguous_input_and_explicit_written_terms():
    assert upload(pdf(INVOICE + "\nInvoice No: INV-02")).status_code == 422
    assert upload(pdf(INVOICE + "\nInvoice Date: 2026-05-04")).status_code == 422
    implicit = pdf(INVOICE.replace("Written Agreement: Yes", "Acceptance Date: 02/05/2026"))
    result = upload(implicit).json()
    assert result["interest_breakdown"]["payment_deadline"] == "2026-05-17"
    result = upload(implicit, has_written_agreement=True).json()
    assert result["interest_breakdown"]["payment_deadline"] == "2026-06-15"


def test_reader_busy_and_unexpected_failure(monkeypatch):
    from app.services.parser import ReaderBusyError

    def busy(_):
        raise ReaderBusyError("Reader busy. Try again.")

    def failed(_):
        raise RuntimeError("private error detail")

    monkeypatch.setattr("app.main.parse_invoice_pdf", busy)
    response = upload(pdf(INVOICE))
    assert response.status_code == 503 and "busy" in response.json()["detail"]
    monkeypatch.setattr("app.main.parse_invoice_pdf", failed)
    with TestClient(app, raise_server_exceptions=False) as quiet:
        response = quiet.post("/upload-case", files={"file": ("test.pdf", pdf(INVOICE))})
        assert response.status_code == 500
        assert "private" not in response.json()["detail"]
