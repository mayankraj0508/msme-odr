"""Boundary cases fixed to a known rate and an explicit reference date."""

from datetime import date
from decimal import Decimal

import pytest

from app.schemas import DisputeAnalyzeRequest, InvoiceData
from app.services import interest
from app.services.interest import calculate_interest
from app.services.parser import parse_invoice_text
from app.services.settlement import analyze_settlement


@pytest.fixture(autouse=True)
def fixed_rate(monkeypatch):
    monkeypatch.setattr(interest, "RBI_BANK_RATE_PERCENT", Decimal(4))


def invoice(**fields):
    return InvoiceData(
        seller="Supplier", buyer="Buyer", invoice_date=date(2024, 1, 16), amount=10000, **fields
    )


@pytest.mark.parametrize(
    "at,days,months,amount",
    [
        ("2024-01-30", 0, 0, 0),
        ("2024-01-31", 0, 0, 0),
        ("2024-02-01", 1, 0, 3.45),
        ("2024-02-29", 29, 1, 100),
        ("2024-03-01", 30, 1, 103.26),
        ("2024-03-31", 60, 2, 201),
    ],
)
def test_calendar_rests(at, days, months, amount):
    result = calculate_interest(invoice(due_date=date(2024, 5, 1)), date.fromisoformat(at))
    assert result.payment_deadline == date(2024, 1, 31)
    assert result.annual_interest_rate_percent == 12
    assert (result.days_overdue, result.full_months, result.accrued_interest) == (
        days,
        months,
        amount,
    )
    assert result.total_payable == 10000 + amount


@pytest.mark.parametrize(
    "due,expected",
    [
        (date(2024, 2, 9), date(2024, 2, 9)),
        (date(2024, 4, 1), date(2024, 3, 17)),
        (None, date(2024, 3, 17)),
    ],
)
def test_agreed_date(due, expected):
    case = invoice(acceptance_date=date(2024, 2, 1), has_written_agreement=True, due_date=due)
    result = calculate_interest(case, date(2024, 4, 1))
    assert result.payment_deadline == expected
    if due is None:
        assert "Assuming" in result.rule_applied


def test_reversed_terms():
    with pytest.raises(ValueError, match="precedes"):
        calculate_interest(invoice(has_written_agreement=True, due_date=date(2024, 1, 1)))


def test_score_split_schedule_and_rounding():
    case = invoice()
    breakdown = calculate_interest(case, date(2024, 3, 31))
    request = DisputeAnalyzeRequest(
        extracted_data=case, interest_breakdown=breakdown, installments=3
    )
    analysis = analyze_settlement(request)
    fast, structured, full = analysis.settlement_options
    assert [o.fairness_score for o in analysis.settlement_options] == [100, 67, 0]
    assert [fast.total_payable, structured.total_payable, full.total_payable] == [
        10100.50,
        10134,
        10201,
    ]
    assert "3378.00" in structured.schedule
    request.seller_stance = "hostile"
    assert analyze_settlement(request) == analysis
    case.amount = 101
    request.interest_breakdown = calculate_interest(case, date(2024, 2, 29))
    fast, structured, full = analyze_settlement(request).settlement_options
    assert fast.interest_payable == 0.51
    assert "First 3" not in structured.schedule
    assert "33.89" in structured.schedule
    request.interest_breakdown = calculate_interest(case, date(2024, 1, 31))
    analysis = analyze_settlement(request)
    assert all(o.fairness_score == 100 for o in analysis.settlement_options)
    assert (
        "First 2 at INR 33.67 each, then 1 at INR 33.66" in analysis.settlement_options[1].schedule
    )


@pytest.mark.parametrize(
    "value", ["-100", "1,2,3", "0", "1.234", "USD 123", "100\nBalance Due: 80"]
)
def test_invalid_amounts(value):
    with pytest.raises(ValueError):
        parse_invoice_text(f"Supplier: A\nBuyer: B\nInvoice Date: 12/05/2026\nTotal: {value}")
