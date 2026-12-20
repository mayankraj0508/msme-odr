"""Deterministic MSMED Act interest estimate.

Section 16 requires compound interest with monthly rests at three times the
RBI bank rate. No language model is used for the arithmetic.

The last permissible payment date follows Section 15:
- No written agreement: invoice date plus 15 days (the appointed day is the next day).
- Written agreement: the agreed due date, capped at invoice date plus 45 days.

days_overdue is the number of days from that date to the reference date
(today, unless a test passes reference_date). Zero or negative means the
payment date has not passed, so accrued interest is 0.

Monthly rests use a 30-day month. Completed months are compounded. Leftover
days earn simple interest on the rested balance:

    monthly_rate = (3 * RBI_BANK_RATE_PERCENT) / 100 / 12
    balance = principal * (1 + monthly_rate) ** full_months
    balance += balance * monthly_rate * (remainder_days / 30)
    accrued_interest = balance - principal
"""

from __future__ import annotations

import os
from datetime import date, timedelta

from dotenv import load_dotenv

from app.schemas import InterestBreakdown, InvoiceData

load_dotenv()

RBI_BANK_RATE_PERCENT = float(os.getenv("RBI_BANK_RATE_PERCENT", "6.75"))
MSMED_RATE_MULTIPLIER = 3
DAYS_PER_MONTH = 30


def calculate_interest(
    invoice: InvoiceData,
    reference_date: date | None = None,
) -> InterestBreakdown:
    """Return principal, days overdue, and Section 16 interest as of reference_date."""
    as_of = reference_date or date.today()
    annual_rate = MSMED_RATE_MULTIPLIER * RBI_BANK_RATE_PERCENT
    principal = _money(invoice.amount)
    payment_date, section_15 = _last_permissible_payment_date(invoice)

    if payment_date is None:
        rule = (
            f"{section_15} "
            f"Section 16: compound interest with monthly rests at {MSMED_RATE_MULTIPLIER} "
            f"times the configured RBI bank rate "
            f"({_fmt_rate(RBI_BANK_RATE_PERCENT)}% x {_fmt_rate(MSMED_RATE_MULTIPLIER)} "
            f"= {_fmt_rate(annual_rate)}% per annum) cannot be counted because no "
            "invoice date or due date was found. Accrued interest is 0."
        )
        return _breakdown(principal, 0, annual_rate, 0.0, rule)

    days_overdue = (as_of - payment_date).days
    if days_overdue <= 0:
        rule = (
            f"{section_15} "
            f"Section 16: compound interest with monthly rests would run at "
            f"{_fmt_rate(annual_rate)}% per annum "
            f"({MSMED_RATE_MULTIPLIER} x configured RBI bank rate "
            f"{_fmt_rate(RBI_BANK_RATE_PERCENT)}%), from the day after "
            f"{payment_date.isoformat()}. Reference date {as_of.isoformat()} is not "
            "after that payment date, so days overdue is 0 and accrued interest is 0."
        )
        return _breakdown(principal, 0, annual_rate, 0.0, rule)

    interest = _compound_monthly(principal, annual_rate, days_overdue)
    full_months, remainder_days = divmod(days_overdue, DAYS_PER_MONTH)
    rule = (
        f"{section_15} "
        f"Section 16: annual rate = {MSMED_RATE_MULTIPLIER} x configured RBI bank rate "
        f"({_fmt_rate(RBI_BANK_RATE_PERCENT)}% x {MSMED_RATE_MULTIPLIER} = "
        f"{_fmt_rate(annual_rate)}% per annum), compounded with monthly rests. "
        f"Reference date {as_of.isoformat()}; last permissible payment date "
        f"{payment_date.isoformat()}; {days_overdue} days overdue. "
        f"Estimate: {full_months} completed {DAYS_PER_MONTH}-day month(s) compounded at "
        f"monthly rate {_fmt_rate(annual_rate)}/12, then simple interest for "
        f"{remainder_days} leftover day(s) on the rested balance. "
        "Rounded to paise. This is a standard statutory estimate, not a Council award."
    )
    return _breakdown(principal, days_overdue, annual_rate, interest, rule)


def _last_permissible_payment_date(invoice: InvoiceData) -> tuple[date | None, str]:
    """Return the Section 15 date interest is counted from, plus the rule note."""
    invoice_date = invoice.invoice_date
    due_date = invoice.due_date
    acceptance = (
        f"Invoice date {invoice_date.isoformat()} is used as the proxy for the day of "
        "acceptance or deemed acceptance."
        if invoice_date
        else "No invoice date was found, so the acceptance-day proxy is unavailable."
    )

    if invoice.has_written_agreement:
        return _agreed_payment_date(invoice_date, due_date, acceptance)
    return _statutory_fifteen_day_date(invoice_date, due_date, acceptance)


def _agreed_payment_date(
    invoice_date: date | None,
    due_date: date | None,
    acceptance: str,
) -> tuple[date | None, str]:
    cap = invoice_date + timedelta(days=45) if invoice_date else None
    if due_date and cap and due_date > cap:
        note = (
            "Section 15: a written agreement is present, but the agreed due date "
            f"{due_date.isoformat()} is later than the 45-day statutory cap. "
            f"{acceptance} The cap binds, so the last permissible payment date is "
            f"{cap.isoformat()} (invoice date plus 45 days). Interest runs from the "
            "following day. A written credit period cannot exceed 45 days; without a "
            "written agreement the limit would instead be 15 days."
        )
        return cap, note
    if due_date and cap:
        note = (
            "Section 15: a written agreement is present and the agreed due date "
            f"{due_date.isoformat()} is within the 45-day statutory cap "
            f"(invoice date plus 45 days = {cap.isoformat()}). {acceptance} "
            "The last permissible payment date is the agreed due date. "
            "The 45-day cap would have replaced any later written due date. "
            "Without a written agreement, Section 15 would have limited the period to 15 days."
        )
        return due_date, note
    if due_date:
        note = (
            "Section 15: a written agreement is present. The agreed due date "
            f"{due_date.isoformat()} is used as the last permissible payment date. "
            f"{acceptance} The 45-day cap could not be measured without an invoice date. "
            "A written credit period cannot exceed 45 days from acceptance."
        )
        return due_date, note
    if cap:
        note = (
            "Section 15: a written agreement is present, but the invoice has no due date. "
            f"{acceptance} The last permissible payment date is set to the 45-day statutory "
            f"maximum, {cap.isoformat()}. Without a written agreement the limit would be 15 days."
        )
        return cap, note
    return None, (
        "Section 15: a written agreement was indicated, but neither an invoice date nor a "
        "due date was found, so the 45-day cap and the overdue count cannot be applied."
    )


def _statutory_fifteen_day_date(
    invoice_date: date | None,
    due_date: date | None,
    acceptance: str,
) -> tuple[date | None, str]:
    if invoice_date:
        statutory = invoice_date + timedelta(days=15)
        stated = ""
        if due_date and due_date != statutory:
            stated = (
                f" The stated due date {due_date.isoformat()} does not extend the period, "
                "because there is no written agreement."
            )
        note = (
            "Section 15: no written agreement, so the buyer must pay before the appointed day. "
            f"{acceptance} The last permissible payment date is {statutory.isoformat()} "
            "(invoice date plus 15 days). Interest under Section 16 runs from the appointed "
            "day, which is the next day. The 45-day cap is the maximum credit period only "
            f"when a written agreement sets one; it is not available here.{stated}"
        )
        return statutory, note
    if due_date:
        note = (
            "Section 15: no written agreement, and no invoice date was found, so the 15-day "
            f"appointed-day rule could not be measured. The stated due date {due_date.isoformat()} "
            "is used as a fallback payment date. The 45-day cap applies only to a written "
            "credit period and still cannot exceed 45 days from acceptance."
        )
        return due_date, note
    return None, (
        "Section 15: no written agreement, and neither an invoice date nor a due date was "
        "found. The 15-day rule and the 45-day written-agreement cap cannot be applied."
    )


def _compound_monthly(principal: float, annual_rate_percent: float, days: int) -> float:
    if days <= 0 or principal <= 0:
        return 0.0
    monthly_rate = (annual_rate_percent / 100.0) / 12.0
    full_months, remainder_days = divmod(days, DAYS_PER_MONTH)
    balance = principal * ((1.0 + monthly_rate) ** full_months)
    if remainder_days:
        balance += balance * monthly_rate * (remainder_days / DAYS_PER_MONTH)
    return _money(balance - principal)


def _breakdown(
    principal: float,
    days_overdue: int,
    annual_rate: float,
    interest: float,
    rule: str,
) -> InterestBreakdown:
    interest = _money(interest)
    return InterestBreakdown(
        principal=principal,
        days_overdue=days_overdue,
        annual_interest_rate_percent=annual_rate,
        accrued_interest=interest,
        total_payable=_money(principal + interest),
        rule_applied=rule,
    )


def _money(value: float) -> float:
    return round(value + 0.0, 2)


def _fmt_rate(value: float) -> str:
    text = f"{value:.2f}"
    if text.endswith("00"):
        return str(int(value))
    return text.rstrip("0").rstrip(".") if "." in text else text
