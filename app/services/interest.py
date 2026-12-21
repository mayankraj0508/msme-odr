"""Section 15 payment deadlines and an auditable Section 16 estimate."""

import calendar
import os
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

from dotenv import load_dotenv

from app.schemas import InterestBreakdown, InvoiceData

load_dotenv()
IST = timezone(timedelta(hours=5, minutes=30))
PAISA = Decimal("0.01")


def _bank_rate() -> Decimal:
    try:
        rate = Decimal(os.getenv("RBI_BANK_RATE_PERCENT", "6.75"))
        if rate.is_finite() and 0 < rate <= 100 and rate.as_tuple().exponent >= -6:
            return rate
    except InvalidOperation:
        pass
    raise RuntimeError("RBI_BANK_RATE_PERCENT must be in (0, 100] with at most 6 decimals.")


RBI_BANK_RATE_PERCENT = _bank_rate()


def _deadline(invoice: InvoiceData) -> tuple[date, str]:
    anchor = invoice.acceptance_date or invoice.invoice_date
    if anchor is None:
        raise ValueError("Supply an acceptance date or a readable invoice date.")
    source = (
        "Acceptance or deemed acceptance"
        if invoice.acceptance_date
        else "Invoice date proxy for acceptance"
    )
    if not invoice.has_written_agreement:
        return anchor + timedelta(days=15), (
            f"{source} {anchor}. No written terms confirmed. Use 15 days regardless of the printed due date."
        )
    cap = anchor + timedelta(days=45)
    if invoice.due_date is None:
        return cap, (
            f"{source} {anchor}. Written terms indicated but due date missing. "
            "Assuming the full 45-day cap for this estimate only. Verify the agreed date."
        )
    if invoice.due_date < anchor:
        raise ValueError("The written due date precedes acceptance. Check the dates.")
    return min(invoice.due_date, cap), (
        f"{source} {anchor}. Earlier of written due date {invoice.due_date} and 45-day cap {cap}."
    )


def _anniversary(anchor: date, offset: int) -> date:
    """Clamp to the target month end without changing the original anchor day."""
    year, month_index = divmod(anchor.year * 12 + anchor.month - 1 + offset, 12)
    month = month_index + 1
    return date(year, month, min(anchor.day, calendar.monthrange(year, month)[1]))


def calculate_interest(
    invoice: InvoiceData, reference_date: date | None = None
) -> InterestBreakdown:
    as_of = reference_date or datetime.now(IST).date()
    deadline, reason = _deadline(invoice)
    days = max(0, (as_of - deadline).days)
    months = remaining = 0
    period = 1
    if days:
        months = (as_of.year - deadline.year) * 12 + as_of.month - deadline.month
        if _anniversary(deadline, months) > as_of:
            months -= 1
        last = _anniversary(deadline, months)
        remaining = (as_of - last).days
        period = (_anniversary(deadline, months + 1) - last).days

    principal = Decimal(str(invoice.amount))
    annual = 3 * RBI_BANK_RATE_PERCENT
    with localcontext() as context:
        context.prec = 40
        rate = annual / 1200
        balance = principal * (1 + rate) ** months * (1 + rate * remaining / period)
        # The public API uses JSON numbers. Keep paise representable in browsers.
        if balance >= 10**13:
            raise ValueError(
                "Estimated balance is outside the supported range. Check dates and amount."
            )
        interest = (balance - principal).quantize(PAISA, rounding=ROUND_HALF_UP)
    partial = f"{remaining}/{period} of the next month" if remaining else "no partial month"
    return InterestBreakdown(
        principal=invoice.amount,
        payment_deadline=deadline,
        as_of=as_of,
        days_overdue=days,
        full_months=months,
        remaining_days=remaining,
        period_days=period if days else None,
        annual_interest_rate_percent=float(annual),
        accrued_interest=float(interest),
        total_payable=float(principal + interest),
        rule_applied=(
            f"Section 15. {reason} Pay by {deadline}. Section 16 interest starts {deadline + timedelta(days=1)} "
            f"if unpaid. As of {as_of} there are {days} overdue days. "
            f"Fixed illustrative bank rate {RBI_BANK_RATE_PERCENT}% × 3 = {annual}% annually. "
            f"Monthly rate = annual rate / 12. {months} calendar monthly rests, then simple interest for "
            f"{partial} on the rested balance. Rounded once to paise. Verify the rate for the actual period."
        ),
    )
