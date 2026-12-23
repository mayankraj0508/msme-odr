"""Supporting records can trigger review, never a new claim or adjustment."""

import json
from copy import deepcopy
from datetime import date

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.schemas import InvoiceData, ReconcileRequest
from app.services.interest import calculate_interest
from app.services.reconciliation import reconcile

client = TestClient(app)
# Synthetic identifiers with valid offline checksums.
PARTIES = {"seller_gstin": "27AAPFU0939F1ZV", "buyer_gstin": "29ABCDE1234F1ZW"}
NUMBER = "Z/009"
PAYMENT = {"amount": 200.11, "date": "2024-02-11", "kind": "payment"}
CREDIT = {"amount": 99.89, "date": "2024-02-12", "kind": "credit"}


def case(**changes):
    data = {
        "invoice_number": NUMBER,
        "invoice_date": "2024-01-15",
        "acceptance_date": "2024-01-17",
        "seller": "Quartz Works",
        "buyer": "Pine Stores",
        "amount": 2000.45,
        "disputed_amount": 100,
        "payments": [PAYMENT, CREDIT],
        "bank_rate_percent": 5,
        **PARTIES,
    }
    invoice = InvoiceData(**{**data, **changes})
    ledger = calculate_interest(invoice, date(2024, 4, 30))
    return {
        "extracted_data": invoice.model_dump(mode="json"),
        "interest_breakdown": ledger.model_dump(mode="json"),
    }


@pytest.fixture
def records():
    return {
        "invoice_number": NUMBER,
        "invoice_quantity": "6.5",
        "invoice_po_reference": "PO/44",
        "purchase_order": {
            "reference": "po/44",
            "date": "2024-01-05",
            "amount": 2000.45,
            "quantity": "6.50",
            **PARTIES,
        },
        "challans": [
            {
                "reference": ref,
                "date": day,
                "po_reference": "PO/44",
                "invoice_number": NUMBER,
                "amount": amount,
                "quantity": qty,
                **PARTIES,
            }
            for ref, day, amount, qty in [
                ("D1", "2024-01-12", 1200.25, "3.15"),
                ("D2", "2024-01-17", 800.2, "3.35"),
            ]
        ],
        "payment_ledger": [
            {**row, "reference": ref, "invoice_number": NUMBER}
            for ref, row in [("P1", PAYMENT), ("C1", CREDIT)]
        ],
    }


def compare(records, **changes):
    return (
        client.post("/reconcile", json={**case(**changes), "supporting_documents": records})
        .raise_for_status()
        .json()
    )


def codes(report):
    return {item["code"] for item in report["findings"]}


def test_partial_deliveries_match_gross_and_dated_entries_without_mutation(records):
    payload = ReconcileRequest(**case(), supporting_documents=records)
    original = payload.model_dump_json()
    report = reconcile(payload, payload.supporting_documents)
    assert report.status == "consistent" and report.confidence == "high"
    assert report.advisory_only and not (report.findings or report.missing_evidence)
    assert report.record_counts == {"purchase_order": 1, "challans": 2, "payment_ledger": 2}
    assert report == reconcile(payload, payload.supporting_documents)
    assert original == payload.model_dump_json()
    assert payload.interest_breakdown.principal == 1600.45


@pytest.mark.parametrize(
    "bucket,key,value,code",
    [
        ("purchase_order", "amount", "2000.46", "amount_mismatch"),
        ("purchase_order", "quantity", 7, "quantity_mismatch"),
        ("purchase_order", "date", "2024-02-01", "po_after_invoice"),
        ("purchase_order", "reference", "PO/45", "po_reference"),
        ("purchase_order", "seller_gstin", PARTIES["buyer_gstin"], "gstin_mismatch"),
        ("challans", "seller_gstin", "27AAPFU0939F1Z0", "invalid_gstin"),
        ("challans", "date", "2024-01-01", "delivery_before_order"),
        ("challans", "date", "2024-01-18", "delivery_after_acceptance"),
        ("challans", "quantity", "3.151", "quantity_mismatch"),
        ("challans", "amount", "1200.26", "amount_mismatch"),
        ("challans", "uncertain", True, "uncertain_input"),
        ("challans", "invoice_number", "Z/9", "invoice_reference"),
        ("payment_ledger", "date", "2024-01-05", "possible_advance"),
        ("payment_ledger", "date", "2024-05-01", "future_date"),
        ("payment_ledger", "kind", "credit", "posting_mismatch"),
        ("payment_ledger", "amount", "200.10", "amount_mismatch"),
    ],
)
def test_mismatch_prompts(records, bucket, key, value, code):
    row = records[bucket] if bucket == "purchase_order" else records[bucket][0]
    row[key] = value
    r = compare(records)
    assert r["status"] == "review" and r["confidence"] == "low"
    assert code in codes(r)
    assert all(
        item["field"] and item["prompt"] and item["expected"] != item["observed"]
        for item in r["findings"]
    )


@pytest.mark.parametrize(
    "bucket,reference,skip",
    [
        ("challans", " d1 ", "challans.quantity"),
        ("payment_ledger", " p1 ", "payment_ledger.payment_total"),
        ("payment_ledger", " po/44 ", "payment_ledger.credit_total"),
        ("challans", "z/009", "challans.amount"),
    ],
)
def test_duplicate_references_do_not_inflate_totals(records, bucket, reference, skip):
    records[bucket][1]["reference"] = reference
    report = compare(records)
    assert "duplicate_reference" in codes(report) and skip not in report["compared"]


def test_net_invoice_requires_gross_evidence(records):
    report = compare(records, amount_source="net payable", amount=1700.45, payments=[])
    assert "invoice.original_gross_amount" in report["missing_evidence"]
    assert "amount_mismatch" not in codes(report)
    assert not any("amount" in key or "total" in key for key in report["compared"])


def test_unknown_ledger_distinct_from_empty_and_partial(records):
    r = compare({"invoice_number": NUMBER})
    assert r["status"] == "incomplete"
    assert {"purchase_order", "delivery_challan", "payment_ledger"} <= set(r["missing_evidence"])
    records["payment_ledger"] = []
    assert "amount_mismatch" in codes(compare(records))
    assert compare(records, payments=[])["status"] == "consistent"
    records["payment_ledger"] = [{"reference": "P1"}]
    r = compare(records)
    assert "payment_ledger[1].amount" in r["missing_evidence"]
    assert "amount_mismatch" not in codes(r)


def test_dated_grouping_does_not_hide_date_or_kind_changes(records):
    payment = records["payment_ledger"][0]
    payment["amount"] = 150
    records["payment_ledger"].append({**payment, "reference": "P2", "amount": "50.11"})
    assert compare(records)["status"] == "consistent"
    payment["date"] = "2024-02-09"
    assert codes(compare(records)) == {"posting_mismatch"}


@pytest.mark.parametrize(
    "key,value",
    [
        ("amount", True),
        ("amount", "12.001"),
        ("quantity", False),
        ("quantity", -1),
        ("quantity", "3.0001"),
        ("date", True),
        ("date", "2024-02-30"),
        ("unknown", 1),
        ("uncertain", 1),
    ],
)
def test_strict_supporting_evidence(records, key, value):
    records["purchase_order"][key] = value
    assert (
        client.post("/reconcile", json={**case(), "supporting_documents": records}).status_code
        == 422
    )


@pytest.mark.parametrize(
    "changed", ["principal", "accrued_interest", "invoice_number", "supporting_id", "verdict"]
)
def test_ledger_identity_and_derived_fields_cannot_be_spoofed(records, changed):
    payload = {**case(), "supporting_documents": records}
    if changed == "supporting_id":
        records["invoice_number"] = "Z/010"
    elif changed == "verdict":
        payload["reconciliation"] = {"status": "consistent"}
    elif changed == "invoice_number":
        payload["extracted_data"][changed] = "other"
    else:
        payload["interest_breakdown"][changed] += 1
    assert client.post("/reconcile", json=payload).status_code == 422


def test_mismatches_change_only_advisory_metadata_in_exports(records):
    data = case()
    analysis = client.post("/analyze-dispute", json=data).raise_for_status().json()
    records["challans"][1]["quantity"] = 7
    report = compare(records)
    original = deepcopy(data)
    for option in analysis["settlement_options"]:
        request = {**data, "analysis": analysis, "selected_option_id": option["id"]}
        for fmt in ("text", "markdown", "json"):
            raw = (
                client.post("/generate-notice", json={**request, "format": fmt})
                .raise_for_status()
                .json()
            )
            reviewed = (
                client.post(
                    "/generate-notice",
                    json={**request, "format": fmt, "supporting_documents": records},
                )
                .raise_for_status()
                .json()
            )
            assert reviewed["reconciliation"] == report
            if fmt == "json":
                packet = json.loads(reviewed["body"])
                assert packet.pop("reconciliation") == report
                assert packet == json.loads(raw["body"])
            else:
                assert reviewed["body"] == raw["body"]
            assert reviewed["brief"] == raw["brief"]
    assert data == original and client.post("/analyze-dispute", json=data).json() == analysis
    records["invoice_number"] = "Z/010"
    assert (
        client.post(
            "/generate-notice", json={**request, "supporting_documents": records}
        ).status_code
        == 422
    )
    assert (
        client.post("/generate-notice", json={**request, "reconciliation": report}).status_code
        == 422
    )


def test_csv_only_imports_supported_rows_with_exact_identifiers():
    text = (
        "\ufefftype,reference,date,quantity,amount,invoice_number\n"
        + 'challan,"A,07",2024-03-02,1.125,70.10,Z/009\ncredit,0001,2024-03-04,,5.00,Z/009'
    )
    records = client.post("/reconcile/import", json={"text": text}).raise_for_status().json()
    assert records[0]["quantity"] == "1.125" and records[0]["reference"] == "A,07"
    assert records[1]["reference"] == "0001" and records[1]["type"] == "credit"


@pytest.mark.parametrize(
    "csv",
    [
        "",
        "type,reference,reference\npo,X,Y",
        "type,reference\ninvoice,123",
        "type,reference,amount\npayment,22,3.456",
        "type,reference\npo,1\npo,2",
        "type,reference\nchallan,1,2",
        "type,reference\n" + ("credit,1\n" * 49),
        "type,reference,principal\npayment,1,3",
    ],
)
def test_csv_rejects_bad_rows_atomically(csv):
    assert client.post("/reconcile/import", json={"text": csv}).status_code == 422


def test_compare_party_ids_even_when_invoice_omits_one(records):
    records["challans"][0]["seller_gstin"] = PARTIES["buyer_gstin"]
    review = compare(records, seller_gstin=None)
    assert {"gstin_mismatch", "same_gstin"} <= codes(review)
    assert "invoice.seller_gstin" in review["missing_prompts"]
    assert set(review["missing_evidence"]) == set(review["missing_prompts"])


def test_unrelated_challan_and_payment_are_excluded(records):
    records["challans"][0]["invoice_number"] = "OTHER"
    records["payment_ledger"][1]["invoice_number"] = "OTHER"
    r = compare(records)
    assert codes(r) == {"invoice_reference"}
    assert "challans.quantity" not in r["compared"]
    assert "payment_ledger.credit_total" not in r["compared"]
    assert {"payment_ledger.confirm_complete_set", "challans.confirm_complete_set"} <= set(
        r["missing_prompts"]
    )


def test_private_references_never_pass_to_optional_editor(monkeypatch, records):
    from app.services import gateway

    record_ref = "PRIVATE-LEDGER-REF"
    records["payment_ledger"][0]["reference"] = record_ref
    calls = []

    def capture(name, prompt, context):
        calls.append(name)
        assert record_ref not in json.dumps(context) and "supporting_documents" not in context

    monkeypatch.setattr(gateway, "complete", capture)
    data = case()
    analysis = client.post("/analyze-dispute", json=data).raise_for_status().json()
    request = {**data, "analysis": analysis, "use_copilot": True, "supporting_documents": records}
    draft = client.post("/generate-notice", json=request).raise_for_status().json()
    assert calls == ["COPILOT"]
    assert record_ref not in draft["body"] and draft["reconciliation"]["advisory_only"]
