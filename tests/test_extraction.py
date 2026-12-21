"""Regression cases for Indian invoice text exported from PDF generators."""

from datetime import date
from decimal import Decimal

import pytest

from app.schemas import DisputeAnalyzeRequest
from app.services.interest import calculate_interest
from app.services.parser import parse_invoice_text
from app.services.settlement import analyze_settlement


@pytest.mark.parametrize(
    "label",
    [
        "Invoice Amount",
        "Principal Amount",
        "Total",
        "Grand Total",
        "Invoice Total",
        "Net Payable",
    ],
)
@pytest.mark.parametrize(
    "value",
    [
        "INR 1,23,45,678.90",
        "Rs. 12345678.9",
        "₹1,23,45,678.90",
        "12,345,678.90 INR",
        "Rs.\n1,23,\n45,678.90/-",
    ],
)
def test_amount_formats(label, value):
    invoice = parse_invoice_text(
        f"GSTIN: 10ABCDE1234F1Z5\nHSN/SAC: 998314\nCGST: Rs 10,000\n{label}:\n{value}\n"
        "SGST: 1,50,000\nPhone: 9855555555\nPIN: 800001"
    )
    assert invoice.amount == 12345678.90
    assert invoice.amount_source == label.lower()


@pytest.mark.parametrize(
    "raw",
    [
        "09-03-2025",
        "9/3/2025",
        "2025-03-09",
        "09.03.2025",
        "9th March 2025",
        "09-Mar-2025",
        "March 9, 2025",
        "09 MAR 2025",
        "9\nMarch 2025",
    ],
)
def test_date_formats(raw):
    invoice = parse_invoice_text(
        f"Invoice Date:\n{raw}\nPayment Due Date: {raw}\nDate of Deemed Acceptance: {raw}\nTotal: 123"
    )
    assert invoice.invoice_date == invoice.acceptance_date == invoice.due_date == date(2025, 3, 9)


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Amount: 120\nTaxable Value: 120\nCGST: 10\nSGST: 10\nGrand Total: 140", 140),
        ("Invoice Total: 100\nBalance Due: 80", 80),
        ("Total: Rs. 100\nNet Payable: 118.50", 118.50),
        ("Grand Total: Rs. 100.00\nPrincipal Amount: Rs. 80", 80),
        ("Total: 2,40,000 HSN: 9801", 240000),
        ("Amount in words: Only\nINR 25,000.01", 25000.01),
        ("Grand\nTotal\n₹\n9,99,999.99", 999999.99),
        ("Total 2 Nos. ₹1,18,000", 118000),
        ("Grand Total: invalid\nInvoice Amount: 20", 20),
    ],
)
def test_total_priority_and_fallback(text, expected):
    assert parse_invoice_text(text).amount == expected


def test_optional_metadata_and_multiple_numbers():
    result = parse_invoice_text(
        "Supplier: Maya GSTIN: 07AABCS1234F1Z5 Buyer: Beta\nBuyer GSTIN:\n21AABCK1234F1Z5\n"
        "Invoice No. INV/26-27.1\nTotal: 100\nBalance Due: 80"
    )
    assert result.seller == "Maya" and result.buyer == "Beta"
    assert result.seller_gstin == "07AABCS1234F1Z5" and result.buyer_gstin == "21AABCK1234F1Z5"
    assert result.invoice_number == "INV/26-27.1"
    assert result.amount == 80 and result.extraction_notes
    assert result.acceptance_date is None


def test_settlement_conserves_paise():
    case = parse_invoice_text("Total: INR 1,23,456.78\nInvoice Date: 13/09/2024")
    breakdown = calculate_interest(case, date(2025, 3, 31))
    request = DisputeAnalyzeRequest(
        extracted_data=case, interest_breakdown=breakdown, installments=7
    )
    analysis = analyze_settlement(request)
    assert analysis == analyze_settlement(request)
    for option in analysis.settlement_options:
        paid = Decimal(str(option.interest_payable))
        assert paid + Decimal(str(option.interest_forgone)) == Decimal(
            str(breakdown.accrued_interest)
        )
        assert paid + Decimal(str(case.amount)) == Decimal(str(option.total_payable))
    request.interest_breakdown = calculate_interest(case, date(2024, 9, 13))
    assert "preview" in analyze_settlement(request).settlement_options[-1].title


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Total: INR 1,18,000\nHSN/SAC\nTaxable Value\nCGST\nSGST\nTotal: 18,000", 118000),
        ("INR\n1,23,456.78", 123456.78),
        ("Grand Total: Rs. 2,50,000\n.75", 250000.75),
        ("Total Amount: 1,23,456.00\nPrincipal Amount: 95678.50", 95678.50),
    ],
)
def test_wrapped_rows_and_repeated_tax_table(text, expected):
    assert parse_invoice_text(text).amount == expected


@pytest.mark.parametrize(
    "text",
    [
        "CGST\nAmount:\nINR 123",
        "Total Tax\n₹123.00",
        "GSTIN: 07AABCS1234F1Z5",
        "HSN: 44079990\nPhone: 9123456789\nPIN: 800012\nCGST @ 9%: Rs 500",
    ],
)
def test_no_plausible_principal(text):
    with pytest.raises(ValueError, match="positive INR"):
        parse_invoice_text(text)


def test_wrapped_party_details_and_dates_on_one_row():
    invoice = parse_invoice_text(
        "Supplier (MSME): Mithila Packaging\nWorks\nUDYAM-BR-05-0012345\n"
        "Details of Receiver (Billed To):\nKalinga Supply\nPrivate Limited\n"
        "Invoice No: INV-2026-041 Date: 1 May 2026 Due Date: 15 June 2026\n"
        "Total: Rs. 1,00,000.00"
    )
    assert invoice.seller == "Mithila Packaging Works"
    assert invoice.buyer == "Kalinga Supply Private Limited"
    assert invoice.invoice_date == date(2026, 5, 1)
    assert invoice.due_date == date(2026, 6, 15)
