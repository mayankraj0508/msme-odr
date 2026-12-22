"""Financial and drafting invariants across the public case workflow."""

import json
from datetime import date

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas import InvoiceData
from app.services.interest import calculate_interest

client = TestClient(app)
BASE = {
    "seller": "A Works",
    "buyer": "B Ltd",
    "invoice_number": "IN/24/01",
    "invoice_date": "2024-01-16",
    "amount": 10000,
    "bank_rate_percent": 4,
}


def upload(rows):
    with pymupdf.open() as doc:
        doc.new_page().insert_text(
            (30, 50), "Supplier: A\nBuyer: B\nInvoice Date: 16/01/2024\n" + rows
        )
        return client.post("/upload-case", files={"file": ("invoice.pdf", doc.tobytes())})


def case_at(**changes):
    invoice = InvoiceData(**{**BASE, **changes})
    breakdown = calculate_interest(invoice, date(2024, 3, 31))
    return {
        "extracted_data": invoice.model_dump(mode="json"),
        "interest_breakdown": breakdown.model_dump(mode="json"),
    }


def compare(case):
    return client.post("/analyze-dispute", json=case).raise_for_status().json()


@pytest.mark.parametrize(
    "row",
    [
        "Net Payable: INR 0",
        "Amount Payable: 0.00",
        "Net\nPayable\nRs.\n0.00/-",
        "Balance Due: nil",
        "Payment status: Paid",
        "Fully settled",
        "Amount paid: INR 1000",
        "Net Payable: INR 0.00 (Paid in full)",
        "Outstanding balance: 0.00",
    ],
)
def test_settled_total_blocks_upload(row):
    response = upload("Grand Total: INR 1000\n" + row)
    assert response.status_code == 422 and "settled" in response.json()["detail"]


@pytest.mark.parametrize("fmt", ["markdown", "text", "json"])
def test_balance_is_never_labelled_gross(fmt):
    result = upload("Grand Total: INR 1000\nBalance Due: INR 400").raise_for_status().json()
    case = {k: result[k] for k in ("extracted_data", "interest_breakdown")}
    assert case["interest_breakdown"]["amount_basis"] == "balance"
    body = (
        client.post("/generate-notice", json={**case, "analysis": compare(case), "format": fmt})
        .raise_for_status()
        .json()["body"]
    )
    if fmt == "json":
        assert json.loads(body)["invoice"]["amount_basis"] == "balance"
    else:
        assert "Reported balance: ₹400.00" in body and "Gross amount" not in body


@pytest.mark.parametrize("day", ["2024-01-17", "2024-01-31", "2024-02-01"])
def test_settled_without_interest_cannot_claim(day):
    case = case_at(payments=[{"date": day, "amount": 10000}])
    b = case["interest_breakdown"]
    assert b["days_overdue"] == b["total_payable"] == 0 and not b["ledger"]
    result = client.post("/analyze-dispute", json=case)
    assert result.status_code == 422 and "settled" in result.text
    result = client.post("/generate-notice", json={**case, "analysis": compare(case_at())})
    assert result.status_code == 422


@pytest.mark.parametrize("amount,interest", [(10000, 34.48), (2, 0.01)])
def test_clearance_caps_days_and_preserves_interest_only(amount, interest):
    case = case_at(amount=amount, payments=[{"date": "2024-02-11", "amount": amount}])
    b = case["interest_breakdown"]
    assert b["principal"] == 0 and b["accrued_interest"] == interest
    assert b["days_overdue"] == 10 and b["ledger"][-1]["end"] == "2024-02-10"
    analysis = compare(case)
    assert "Interest-only" in analysis["summary"]
    for o in analysis["settlement_options"]:
        assert o["total_payable"] == o["interest_payable"] > 0
        assert all(n >= 1 for n in o["installments_paise"])
        response = client.post(
            "/generate-notice",
            json={**case, "analysis": analysis, "selected_option_id": o["id"]},
        )
        assert "interest-only" in response.raise_for_status().json()["body"]


def test_duplicate_adjustments_and_fully_disputed():
    entry = {"date": "2024-02-01", "amount": 100}
    duplicate = client.post("/review-case", json={**BASE, "payments": [entry, entry]})
    assert duplicate.status_code == 422 and "Duplicate" in duplicate.text
    case = case_at(payments=[entry, {**entry, "kind": "credit"}])
    assert case["interest_breakdown"]["principal"] == 9800
    disputed = client.post("/analyze-dispute", json=case_at(disputed_amount=10000))
    assert disputed.status_code == 422 and "entire remaining balance is disputed" in disputed.text


@pytest.mark.parametrize("old,new", [("A", "B"), ("A", None), (None, "B")])
def test_invoice_number_bound_through_draft(old, new):
    case = case_at(invoice_number=old)
    analysis = compare(case)
    case["extracted_data"]["invoice_number"] = new
    assert client.post("/analyze-dispute", json=case).status_code == 422
    for updated in (case, case_at(invoice_number=new)):
        response = client.post("/generate-notice", json={**updated, "analysis": analysis})
        assert response.status_code == 422 and "Invoice number changed" in response.text


@pytest.mark.parametrize(
    "invalid",
    [
        {"amount": True},
        {"disputed_amount": False},
        {"disputed_amout": 5},
        {"payments": [{"date": "2024-01-20", "amount": True}]},
        {"payments": [{"date": "2024-01-20", "amount": 100, "typo": "credit"}]},
        {"bank_rate_percent": True},
        {"invoice_date": "9999-12-31"},
        {"invoice_date": "1900-01-01"},
    ],
)
def test_reject_invalid_financial_inputs(invalid):
    response = client.post("/review-case", json={**BASE, **invalid})
    assert response.status_code == 422 and response.json()["detail"]


def test_strict_case_and_notice_inputs():
    case = case_at()
    analysis = compare(case)
    assert client.post("/analyze-dispute", json={**case, "instalments": 4}).status_code == 422
    assert (
        client.post(
            "/generate-notice",
            json={**case, "analysis": analysis, "recipent_role": "seller"},
        ).status_code
        == 422
    )
    case["interest_breakdown"]["payments_total"] = False
    assert client.post("/analyze-dispute", json=case).status_code == 422


@pytest.mark.parametrize("field", ["invoice_date", "acceptance_date"])
def test_future_dates_never_generate_payment_terms(field):
    case = case_at(**{field: "9998-12-31"})
    assert case["interest_breakdown"]["preview_only"]
    assert case["interest_breakdown"]["total_payable"] == 0
    analysis = compare(case)
    for option in analysis["settlement_options"]:
        assert not option["installments_paise"] and option["total_payable"] == 0
        result = client.post(
            "/generate-notice",
            json={**case, "analysis": analysis, "selected_option_id": option["id"]},
        )
        draft = result.raise_for_status().json()
        assert "Date review" in draft["subject"]
        assert "preview only" in draft["body"] and "payment of" not in draft["body"]


@pytest.mark.parametrize("fmt", ["text", "markdown"])
def test_first_effective_rate_in_notice(fmt):
    case = case_at(
        rate_periods=[
            {"effective_from": "2024-01-20", "bank_rate_percent": 5},
            {"effective_from": "2024-03-01", "bank_rate_percent": 7},
        ]
    )
    response = client.post(
        "/generate-notice", json={**case, "analysis": compare(case), "format": fmt}
    )
    body = response.raise_for_status().json()["body"]
    assert "Initial bank rate: 5.0%" in body and "Initial bank rate: 4.0%" not in body
    assert "2024-02-01" in body and "2024-03-01" in body


@pytest.mark.parametrize("fmt", ["text", "markdown", "json"])
def test_manual_bilingual_draft_and_grounding(fmt):
    case = case_at(amount=1234567.89, extraction_method="manual")
    analysis = compare(case)
    for option, timing in zip(
        analysis["settlement_options"], ["15 दिन", "3 किस्तों में", "तारीख तय नहीं"]
    ):
        response = client.post(
            "/generate-notice",
            json={
                **case,
                "analysis": analysis,
                "format": fmt,
                "selected_option_id": option["id"],
            },
        )
        notice = response.raise_for_status().json()
        hi = notice["language"]["hi_case"]
        assert "₹12,34,567.89" in hi and "INR" not in hi
        assert "खरीदार B Ltd" in hi and "आपूर्तिकर्ता A Works" in hi and timing in hi
        assert hi in notice["body"]
        assert "TF-IDF" in notice["body"] and "No LLM" in notice["body"]
