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
        (pdf(INVOICE, locked=True), 422, "password"),
        (pdf(INVOICE, pages=21), 422, "20 pages"),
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
    conflict = upload(pdf(INVOICE + "\nInvoice Date: 2026-05-04")).json()
    assert conflict["interest_breakdown"] is None
    assert conflict["extracted_data"]["invoice_date"] is None
    assert any("Conflicting" in note for note in conflict["extracted_data"]["extraction_notes"])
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


@pytest.mark.parametrize(
    "text",
    [
        "Total: 123",
        INVOICE.replace("2026-05-01", "31/02/2026"),
        INVOICE.replace("Invoice Date:", "Other:"),
    ],
)
def test_recover_incomplete_invoice_without_reupload(text):
    response = upload(pdf(text))
    assert response.status_code == 200
    result = response.json()
    invoice = result["extracted_data"]
    assert invoice["amount"] > 0
    assert result["interest_breakdown"] is None
    assert any("acceptance" in note for note in invoice["extraction_notes"])
    assert client.post("/review-case", json=invoice).status_code == 422
    invoice.update(seller="A & Co", buyer="Buyer Ltd", acceptance_date="2026-05-01")
    reviewed = client.post("/review-case", json=invoice)
    assert reviewed.status_code == 200
    case = {"extracted_data": invoice, "interest_breakdown": reviewed.json()}
    analysis = client.post("/analyze-dispute", json=case).json()
    assert len(analysis["settlement_options"]) == 3
    for option in analysis["settlement_options"]:
        notice = client.post(
            "/generate-notice",
            json={
                **case,
                "analysis": analysis,
                "selected_option_id": option["id"],
            },
        ).json()
        assert notice["selected_option_id"] == option["id"]
        assert "2026-05-01" in notice["body"]
        assert "not an award" in notice["body"]
        assert "Interest forgone" in notice["body"]


@pytest.mark.parametrize(
    "row",
    [
        "Invoice Amount: Rs. 2,50,000.50",
        "Principal Amount: INR 250000.50",
        "Grand Total: 2,50,000.5",
        "Invoice Total: 250,000.50",
        "Net Payable: Rs 2,50,000.50/-",
        "Invoice\nAmount:\nINR\n2,50,\n000.50",
        "Grand Total (INR)\n2,50,000.50",
    ],
)
def test_pdf_amount_layouts(row):
    response = upload(pdf("Invoice Date: 01-05-2026\nHSN/SAC: 998313\nCGST: INR 99,000\n" + row))
    assert response.status_code == 200
    assert response.json()["interest_breakdown"]["principal"] == 250000.50


def test_embedded_rupee_glyph_and_registration_hints():
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_htmlbox(
            page.rect,
            """Supplier Name: Mithila Works<br>
            GSTIN: 10ABCDE1234F1Z5<br>Udyam: UDYAM-BR-05-0012345<br>
            Bill To:<br>Kalinga Supplies Pvt Ltd<br>GSTIN/UIN: 21AABCK1234F1Z5<br>
            Date of Invoice: 1st May 2026<br>Due Date: 15-Jun-2026<br>
            Deemed Acceptance Date: 02/05/2026<br>Written Agreement: Yes<br>
            Total: ₹1,23,45,678.90""",
        )
        assert "₹" in page.get_text()
        response = upload(doc.tobytes())
    assert response.status_code == 200
    data = response.json()["extracted_data"]
    assert (data["seller"], data["buyer"]) == ("Mithila Works", "Kalinga Supplies Pvt Ltd")
    assert data["udyam_number"] == "UDYAM-BR-05-0012345"
    assert data["seller_gstin"] == "10ABCDE1234F1Z5"
    assert data["buyer_gstin"] == "21AABCK1234F1Z5"
    assert data["amount"] == 12345678.90
    assert response.json()["interest_breakdown"]["payment_deadline"] == "2026-06-15"


@pytest.mark.parametrize(
    "noise",
    [
        "HSN/SAC: 998314\nPin Code: 110020\nPhone: 9876543210",
        "GSTIN: 21AABCK1234F1Z5\nIGST Amount: INR 18,000\nTotal Tax: Rs. 18,000",
        "CGST @ 9%\nINR 9,000.00\nSGST @ 9%\nRs. 9,000",
        "Taxable Amount: 100000\nCGST\nAmount: 9000\nSGST\nTotal: 9000",
        "HSN/SAC | 998313 | CGST | INR 900.00",
        "Invoice Total: 0\nGST Amount: INR 450",
        "Invoice Amount: Rs. -10.50\nMobile: 9876543210",
    ],
)
def test_metadata_and_tax_only_pdf_has_no_principal(noise):
    result = upload(pdf("Invoice Date: 01-05-2026\n" + noise))
    assert result.status_code == 422
    assert "positive INR invoice amount" in result.json()["detail"]


def test_missing_names_allow_comparison_but_not_an_unaddressed_draft():
    result = upload(pdf("Invoice Date: 02/05/2026\nInvoice Total: INR 12,345.67")).json()
    case = {key: result[key] for key in ("extracted_data", "interest_breakdown")}
    analysis = client.post("/analyze-dispute", json=case)
    assert analysis.status_code == 200
    draft = client.post("/generate-notice", json={**case, "analysis": analysis.json()})
    assert draft.status_code == 422 and "supplier and buyer" in draft.json()["detail"]


def test_no_early_collection_request_or_implied_award():
    result = upload(pdf("Supplier: A\nBuyer: B\nInvoice Date: 01/01/2099\nTotal: INR 100")).json()
    case = {key: result[key] for key in ("extracted_data", "interest_breakdown")}
    analysis = client.post("/analyze-dispute", json=case).json()
    draft = client.post(
        "/generate-notice",
        json={
            **case,
            "analysis": analysis,
            "recipient_role": "msefc",
            "selected_option_id": "msefc-samadhaan",
        },
    ).json()
    assert "preview only" in draft["body"]
    assert "not an award" in draft["body"]
    assert "We request conciliation" not in draft["body"]


def test_party_mapping_from_pdf_through_every_notice():
    # The buyer occurs first, and each wrapped name begins with the opposite role.
    uploaded = upload(
        pdf(
            "Consignee (Ship To): Dispatch Depot\n"
            "Bill To:\nSupplier Logistics Ltd\n"
            "Supplier:\nBuyer Tools Ltd\n"
            "Invoice No: ROLE-01\nInvoice Date: 01-02-2025\nGrand Total: Rs. 1000"
        )
    ).json()
    case = {key: uploaded[key] for key in ("extracted_data", "interest_breakdown")}
    invoice = case["extracted_data"]
    assert invoice["seller"] == "Buyer Tools Ltd"
    assert invoice["buyer"] == "Supplier Logistics Ltd"
    analysis = client.post("/analyze-dispute", json=case).json()
    expectations = {
        "buyer": (
            "Conciliation notice under the MSMED Act, 2006 — ROLE-01 — Buyer Tools Ltd to Supplier Logistics Ltd",
            "Addressed to the buyer, Supplier Logistics Ltd, at the request of the supplier, Buyer Tools Ltd.",
        ),
        "seller": (
            "Draft conciliation proposal to the supplier — ROLE-01 — Buyer Tools Ltd",
            "To the supplier, Buyer Tools Ltd, regarding payment by Supplier Logistics Ltd.",
        ),
        "msefc": (
            "Draft MSEFC conciliation reference — ROLE-01 — Buyer Tools Ltd and Supplier Logistics Ltd",
            (
                "Prepared as a draft reference summary for the Micro and Small Enterprises Facilitation Council. "
                "Supplier: Buyer Tools Ltd. Buyer: Supplier Logistics Ltd. "
                "Filing on the MSME Samadhaan portal remains a separate step."
            ),
        ),
    }
    for role, (title, address) in expectations.items():
        for fmt in ("markdown", "text", "json"):
            result = client.post(
                "/generate-notice",
                json={
                    **case,
                    "analysis": analysis,
                    "recipient_role": role,
                    "format": fmt,
                },
            )
            assert result.status_code == 200, (role, fmt, result.text)
            notice = result.json()
            assert notice["subject"] == title
            assert "Dispatch Depot" not in notice["body"]
            if fmt == "json":
                packet = json.loads(notice["body"])
                assert packet["subject"] == title
                assert packet["addressee"].strip() == address
                assert packet["invoice"]["seller"] == "Buyer Tools Ltd"
                assert packet["invoice"]["buyer"] == "Supplier Logistics Ltd"
            else:
                lines = notice["body"].splitlines()
                assert lines[0] == ("# " if fmt == "markdown" else "") + title
                assert lines[4].strip() == address
                start = lines.index("## Invoice" if fmt == "markdown" else "INVOICE")
                assert lines[start + 2 : start + 4] == [
                    "- Supplier: Buyer Tools Ltd",
                    "- Buyer: Supplier Logistics Ltd",
                ]

    invoice["seller"], invoice["buyer"] = invoice["buyer"], invoice["seller"]
    stale = client.post("/generate-notice", json={**case, "analysis": analysis})
    assert stale.status_code == 422
    assert "Compare options again" in stale.json()["detail"]


def test_ambiguous_party_columns_require_review():
    data = upload(pdf("Seller:\nBuyer:\nNorth Works\nSouth Ltd\nTotal: 1000")).json()[
        "extracted_data"
    ]
    assert data["seller"] is None and data["buyer"] is None
    assert any("names" in note for note in data["extraction_notes"])


def test_conflicting_billing_labels_do_not_choose_first_name():
    result = upload(
        pdf("Supplier: North Works\nBuyer: East Co\nBill To: West Ltd\nTotal: 1200")
    ).json()["extracted_data"]
    assert result["seller"] == "North Works"
    assert result["buyer"] is None
    assert any("names" in note for note in result["extraction_notes"])


@pytest.mark.parametrize("written,deadline", [(False, "2026-05-16"), (True, "2026-06-15")])
def test_scheduled_draft_is_bilingual_and_distinguishes_the_offer(written, deadline):
    invoice = upload(pdf(INVOICE)).json()["extracted_data"]
    invoice["has_written_agreement"] = written
    breakdown = client.post("/review-case", json=invoice).raise_for_status().json()
    assert breakdown["payment_deadline"] == deadline
    case = {"extracted_data": invoice, "interest_breakdown": breakdown}
    analysis = client.post("/analyze-dispute", json=case).raise_for_status().json()
    request = {**case, "analysis": analysis, "selected_option_id": "structured-installments"}
    draft = client.post("/generate-notice", json=request).raise_for_status().json()
    body = draft["body"]
    assert "## Scheduled repayment · ₹" in body and "₹2,50,000.00" in body
    if breakdown["days_overdue"]:
        assert "3 किस्तों में" in draft["language"]["hi_case"]
    assert "₹" in draft["language"]["hi_case"]
    assert "INR" not in draft["language"]["hi_case"]
    assert deadline in body and "invoice date used as a proxy" in body
    assert "Prompt payment" not in body and "Full claim for discussion" not in body
    assert "Strategy:" not in body and "`" not in body
    assert draft["disclaimer"] in body and analysis["disclaimer"] in body
    assert "No government registry" in body and "RBI" in body
    packet = json.loads(
        client.post("/generate-notice", json={**request, "format": "json"}).json()["body"]
    )
    assert packet["invoice"]["amount"] == "250000.00 INR"
    assert len(packet["other_options"]) == 2 and packet["calculation_audit"] == breakdown
    assert packet["language"] == draft["language"]


@pytest.mark.parametrize(
    "value,expected",
    [
        (0.01, "₹0.01"),
        (900, "₹900.00"),
        (1200, "₹1,200.00"),
        (268305.29, "₹2,68,305.29"),
        (12345678.90, "₹1,23,45,678.90"),
    ],
)
def test_notice_amount_grouping(value, expected):
    from app.services.notice import _rupees

    assert _rupees(value) == expected
