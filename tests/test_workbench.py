"""Regression tests for the review, adjustment and role-confirmation workflow."""

import json
import shutil
from datetime import date
from decimal import Decimal

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas import InvoiceData
from app.services.identifiers import gstin_status, udyam_status
from app.services.interest import calculate_interest
from app.services.parser import parse_invoice_text

client = TestClient(app, raise_server_exceptions=False)


def upload(content, mime="application/pdf"):
    return client.post("/upload-case", files={"file": ("test.pdf", content, mime)})


def scan():
    with pymupdf.open() as src, pymupdf.open() as output:
        page = src.new_page(width=500, height=260)
        page.insert_text(
            (30, 60),
            "TAX INVOICE\nInvoice Date: 01/02/2024\nGrand Total: INR 12345.00",
            fontsize=22,
        )
        image = page.get_pixmap(matrix=pymupdf.Matrix(2, 2))
        dest = output.new_page(width=500, height=260)
        dest.insert_image(dest.rect, stream=image.tobytes("png"))
        return output.tobytes()


@pytest.mark.parametrize("enabled", ["0", "1"])
def test_scan_without_optional_engine(monkeypatch, enabled):
    monkeypatch.setenv("ENABLE_OCR", enabled)
    if enabled == "1":
        monkeypatch.setenv("PATH", "")
    response = upload(scan())
    assert response.status_code == 422
    assert "searchable PDF" in response.json()["detail"] and "300 dpi" in response.json()["detail"]


@pytest.mark.skipif(not shutil.which("tesseract"), reason="Optional OCR binary is absent")
def test_ocr_real_image(monkeypatch):
    monkeypatch.setenv("ENABLE_OCR", "1")
    response = upload(scan())
    assert response.status_code == 200, response.text
    invoice = response.json()["extracted_data"]
    assert invoice["amount"] == 12345 and invoice["extraction_method"] == "ocr"
    assert "OCR was used" in str(invoice["extraction_notes"])


@pytest.mark.parametrize(
    "value,status",
    [
        ("27AAPFU0939F1ZV", "checksum_pass"),
        ("27AAPFU0939F1ZA", "invalid_checksum"),
        ("00AAPFU0939F1ZV", "invalid_state"),
        ("39AAPFU0939F1ZV", "invalid_state"),
        ("27AAPFU0939F0ZV", "invalid_format"),
        ("27AAPFU0939F1XV", "invalid_format"),
        ("27AAPFU0939F1ZV1", "invalid_format"),
        (None, "missing"),
    ],
)
def test_gstin(value, status):
    assert gstin_status(value) == status


@pytest.mark.parametrize(
    "value,status",
    [
        ("UDYAM-MH-03-1234567", "format_pass"),
        ("UDYAM-ZZ-03-1234567", "invalid_state"),
        ("UDYAM-DL-1-1234567", "invalid_format"),
        ("UDYAM-MH-01-12345678", "invalid_format"),
        (None, "missing"),
    ],
)
def test_udyam(value, status):
    assert udyam_status(value) == status


@pytest.mark.parametrize("reverse", [True, False])
def test_parallel_columns_and_wrapped_names(reverse):
    with pymupdf.open() as doc:
        page = doc.new_page()
        columns = [
            ["Supplier:", "Kaveri", "Precision Works", "GSTIN: 27AAPFU0939F1ZV"],
            ["Bill To:", "Ganga", "Auto Pvt Ltd", "GSTIN: 07AABCS1234F1Z5"],
        ]
        if reverse:
            columns.reverse()
        for index, (left, right) in enumerate(zip(*columns)):
            for x, value in [(35, left), (320, right)]:
                page.insert_text((x, 50 + 20 * index), value)
        page.insert_text(
            (35, 150),
            "Invoice Date: 11 Feb 2024\nUDYAM-MH-01-1234567\nItem Total: INR 77,777\nHSN: 8481",
        )
        for x, value in [(35, "Grand Total"), (265, "15"), (420, "1,15,000.25")]:
            page.insert_text((x, 240), value)
        page.insert_text((35, 270), "Credit Note Applied: INR 101\nCGST: INR 100")
        response = upload(doc.tobytes())
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["registry_verified"] is False
    assert data["identifier_checks"] == {
        "seller_gstin": "checksum_pass",
        "buyer_gstin": "invalid_checksum",
        "udyam_number": "format_pass",
    }
    invoice = data["extracted_data"]
    assert invoice["seller"] == "Kaveri Precision Works"
    assert invoice["buyer"] == "Ganga Auto Pvt Ltd"
    assert invoice["amount"] == 115000.25
    assert any("credit" in x for x in invoice["extraction_notes"])


@pytest.mark.parametrize(
    "text",
    [
        "Item Total:\nRs. 19",
        "Line Item\nTotal 92",
        "Credit note\nGrand Total: 500",
        "Amount paid: INR 100",
        "Total CGST: 500\nPayment Received\nINR 999",
    ],
)
def test_no_adjustment_or_line_item_principal(text):
    with pytest.raises(ValueError):
        parse_invoice_text(text)


def base():
    return {
        "amount": 11000,
        "invoice_date": "2024-01-16",
        "seller": "Lotus Works",
        "buyer": "Delta Tools",
        "bank_rate_percent": 4,
        "disputed_amount": 1000,
        "payments": [
            {"date": "2024-02-11", "amount": 2500},
            {"date": "2024-02-21", "amount": 1500, "kind": "credit"},
        ],
        "rate_periods": [{"effective_from": "2024-02-21", "bank_rate_percent": 8}],
    }


def test_rate_change_and_deductions_do_not_create_extra_rests():
    b = calculate_interest(InvoiceData(**base()), date(2024, 3, 31))
    assert b.remaining_balance == 7000 and b.principal == 6000
    assert b.payments_total == 2500 and b.credits_total == 1500
    assert b.bank_rate_override == 4 and b.annual_interest_rate_percent == 24
    assert "historical" in b.rate_warning
    assert [(s.days, s.principal, s.bank_rate_percent, s.monthly_rest) for s in b.ledger] == [
        (10, 10000, 4, False),
        (10, 7500, 4, False),
        (9, 6000, 8, True),
        (31, 6000, 8, True),
    ]
    assert [s.source for s in b.ledger] == ["user override"] * 2 + ["dated override"] * 2
    feb = (10000 * 0.01 * 10 + 7500 * 0.01 * 10 + 6000 * 0.02 * 9) / 29
    assert b.ledger[-1].rested_interest == pytest.approx(feb)
    assert b.accrued_interest == round(feb + (6000 + feb) * 0.02, 2) == 219.54
    assert b.total_payable == 6219.54


def test_early_and_full_payment():
    data = base()
    data.update(
        payments=[{"date": "2024-01-30", "amount": 7100}, {"date": "2024-02-11", "amount": 2900}]
    )
    b = calculate_interest(InvoiceData(**data), date(2024, 3, 31))
    assert b.accrued_interest == 10 and b.principal == 0
    payload = {"extracted_data": data, "interest_breakdown": b.model_dump(mode="json")}
    result = client.post("/analyze-dispute", json=payload)
    assert result.status_code == 422 and "interest-only" in result.text


@pytest.mark.parametrize(
    "fields",
    [
        {"disputed_amount": 8000},
        {"disputed_amount": -1},
        {"amount_source": "balance due"},
        {"payments": [{"date": "2024-02-13", "amount": 0.001}]},
        {"rate_periods": base()["rate_periods"] * 2},
        {"bank_rate_percent": -1},
        {"payments": [{"date": "9998-12-01", "amount": 500}]},
        {"rate_periods": [{"effective_from": "9998-01-01", "bank_rate_percent": 8}]},
        {"buyer": "  LOTUS   Works "},
        {"confirmed_roles": {"seller": "Wrong", "buyer": "Delta Tools"}},
    ],
)
def test_invalid_adjustments_rates_roles(fields):
    result = client.post("/review-case", json={**base(), **fields})
    assert result.status_code == 422
    assert "Traceback" not in result.text


@pytest.mark.parametrize("recipient", ["seller", "buyer", "msefc"])
@pytest.mark.parametrize("fmt", ["markdown", "json", "text"])
def test_role_confirmation_to_all_formats(recipient, fmt):
    data = base()
    data["extracted_roles"] = {"seller": data["buyer"], "buyer": data["seller"]}
    assert client.post("/review-case", json=data).status_code == 422
    data["confirmed_roles"] = {"seller": data["seller"], "buyer": data["buyer"]}
    b = client.post("/review-case", json=data).raise_for_status().json()
    assert b["roles_confirmed"] and b["principal"] == 6000
    case = {"extracted_data": data, "interest_breakdown": b}
    a = client.post("/analyze-dispute", json={**case, "installments": 7}).raise_for_status().json()
    assert len(a["settlement_options"]) == 3
    option = a["settlement_options"][1]
    assert sum(option["installments_paise"]) == Decimal(str(option["total_payable"])) * 100
    assert all(o["principal_payable"] == 6000 for o in a["settlement_options"])
    payload = dict(
        **case, analysis=a, selected_option_id=option["id"], recipient_role=recipient, format=fmt
    )
    notice = client.post("/generate-notice", json=payload).raise_for_status().json()
    assert notice["subject"].endswith(
        {
            "seller": "— Lotus Works",
            "msefc": "Lotus Works and Delta Tools",
            "buyer": "Lotus Works to Delta Tools",
        }[recipient]
    )
    assert "not an award" in notice["body"] and "परिषद" in notice["body"]
    assert "2024-02-21" in notice["body"]
    if fmt == "json":
        packet = json.loads(notice["body"])
        assert packet["calculation_audit"] == b
        assert (
            packet["invoice"]["seller"] == "Lotus Works"
            and packet["invoice"]["buyer"] == "Delta Tools"
        )
        address = packet["addressee"]
    else:
        address = notice["body"]
        assert "Supplier: Lotus Works" in address and "Buyer: Delta Tools" in address
    assert {
        "seller": "To the supplier, Lotus Works",
        "buyer": "Addressed to the buyer, Delta Tools",
        "msefc": "Council. Supplier: Lotus Works. Buyer: Delta Tools.",
    }[recipient] in address
    data.update(data["extracted_roles"])
    data["confirmed_roles"] = data["extracted_roles"]
    assert client.post("/analyze-dispute", json=case).status_code == 422
    assert client.post("/generate-notice", json=payload).status_code == 422


def test_static_and_upload_limits():
    for path in [
        "/ui/court.svg",
        "/ui/devanagari.ttf",
        "/ui/fonts-LICENSE.txt",
        "/sample-invoice.pdf",
    ]:
        assert client.get(path).status_code == 200
    assert upload(scan(), "text/html").status_code == 415
    response = client.post("/review-case", json={"amount": "secret-from-pdf"})
    assert response.status_code == 422 and "secret-from-pdf" not in response.text
    response = client.post("/review-case", json={"amount": "x" * 300000})
    assert response.status_code == 413


def test_tampered_payment_and_future_ledger():
    data = base()
    b = client.post("/review-case", json=data).json()
    b["ledger"][0]["interest"] = 0
    case = {"extracted_data": data, "interest_breakdown": b}
    assert client.post("/analyze-dispute", json=case).status_code == 422
    b["as_of"] = "9998-08-18"
    assert client.post("/analyze-dispute", json=case).status_code == 422


def test_do_not_deduct_credit_from_extracted_net_payable_twice():
    invoice = parse_invoice_text(
        "Invoice Date: 01/02/2024\nGrand Total: INR 1000\nCredit Applied: INR 200\nNet Payable: INR 800"
    )
    data = invoice.model_dump(mode="json")
    data["payments"] = [{"kind": "credit", "date": "2024-02-05", "amount": 200}]
    response = client.post("/review-case", json=data)
    assert response.status_code == 422 and "gross" in response.text
    data.update(amount_source="entered amount", amount=1000)
    assert client.post("/review-case", json=data).json()["principal"] == 800


def test_unexpected_failure_is_redacted(monkeypatch):
    def failure(invoice):
        raise RuntimeError("internal details or customer text")

    monkeypatch.setattr("app.main.calculate_interest", failure)
    response = client.post("/review-case", json=base())
    assert response.status_code == 500
    assert response.json() == {"detail": "Unable to process this request. Please retry."}
