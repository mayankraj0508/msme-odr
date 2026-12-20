"""Day 3 flow: upload, analyse, then draft a notice. No network server required."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient

from app.main import app

SAMPLE = ROOT / "sample_overdue_invoice.pdf"
client = TestClient(app)


def _upload() -> dict:
    pdf_bytes = SAMPLE.read_bytes()
    response = client.post(
        "/upload-case",
        files={"file": ("sample_overdue_invoice.pdf", pdf_bytes, "application/pdf")},
    )
    print(f"STATUS POST /upload-case {response.status_code}")
    assert response.status_code == 200
    return response.json()


def _analyze(uploaded: dict, **extra) -> object:
    payload = {
        "extracted_data": uploaded["extracted_data"],
        "interest_breakdown": uploaded["interest_breakdown"],
    }
    payload.update(extra)
    return client.post("/analyze-dispute", json=payload)


def test_upload_analyze_generate_notice() -> None:
    uploaded = _upload()
    analyzed = _analyze(uploaded)
    print(f"STATUS POST /analyze-dispute {analyzed.status_code}")
    assert analyzed.status_code == 200
    analysis = analyzed.json()
    option_ids = [option["id"] for option in analysis["settlement_options"]]
    assert len(option_ids) == 3

    notice = client.post(
        "/generate-notice",
        json={
            "extracted_data": uploaded["extracted_data"],
            "interest_breakdown": uploaded["interest_breakdown"],
            "analysis": analysis,
        },
    )
    print(f"STATUS POST /generate-notice {notice.status_code}")
    assert notice.status_code == 200
    body = notice.json()
    invoice_number = uploaded["extracted_data"]["invoice_number"]
    assert body["case_id"] == invoice_number
    assert body["invoice_number"] == invoice_number
    assert body["selected_option_id"] in option_ids
    assert body["recipient_role"] == "buyer"
    assert body["format"] == "markdown"
    assert body["subject"]
    assert invoice_number in body["body"]
    assert uploaded["extracted_data"]["seller"] in body["body"]
    assert uploaded["extracted_data"]["buyer"] in body["body"]
    assert f"{uploaded['interest_breakdown']['principal']:.2f}" in body["body"]
    assert "not legal advice" in body["disclaimer"].lower()
    assert "not an award" in body["disclaimer"].lower()
    assert body["disclaimer"] in body["body"]
    assert body["cited_rules"]
    assert [rule["title"] for rule in body["cited_rules"]] == [
        rule["title"] for rule in analysis["cited_rules"]
    ]
    assert "Section 15" in body["body"]
    assert "Section 16" in body["body"]
    assert "Section 18" in body["body"]
    print(f"SELECTED {body['selected_option_id']}")

    chosen = option_ids[0]
    explicit = client.post(
        "/generate-notice",
        json={
            "extracted_data": uploaded["extracted_data"],
            "interest_breakdown": uploaded["interest_breakdown"],
            "analysis": analysis,
            "selected_option_id": chosen,
            "format": "text",
            "recipient_role": "msefc",
        },
    )
    print(f"STATUS POST /generate-notice selected_option_id={chosen} {explicit.status_code}")
    assert explicit.status_code == 200
    explicit_body = explicit.json()
    assert explicit_body["selected_option_id"] == chosen
    assert explicit_body["format"] == "text"
    assert explicit_body["recipient_role"] == "msefc"
    assert not explicit_body["body"].startswith("#")


def test_unknown_selected_option_id_is_rejected() -> None:
    uploaded = _upload()
    analyzed = _analyze(uploaded)
    print(f"STATUS POST /analyze-dispute {analyzed.status_code}")
    assert analyzed.status_code == 200
    notice = client.post(
        "/generate-notice",
        json={
            "extracted_data": uploaded["extracted_data"],
            "interest_breakdown": uploaded["interest_breakdown"],
            "analysis": analyzed.json(),
            "selected_option_id": "not-a-real-option",
        },
    )
    print(f"STATUS POST /generate-notice invalid selected_option_id {notice.status_code}")
    assert notice.status_code == 422
    assert "not-a-real-option" in notice.text
    assert "fast-track-waiver" in notice.text


def test_installments_zero_is_rejected() -> None:
    uploaded = _upload()
    analyzed = _analyze(uploaded, installments=0)
    print(f"STATUS POST /analyze-dispute installments=0 {analyzed.status_code}")
    assert analyzed.status_code == 422
    assert "installments" in analyzed.text


if __name__ == "__main__":
    test_upload_analyze_generate_notice()
    test_unknown_selected_option_id_is_rejected()
    test_installments_zero_is_rejected()
    print("PASS tests/test_day3_flow.py")
