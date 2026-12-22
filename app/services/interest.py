"""Section 15 payment deadlines and an auditable Section 16 estimate."""

import calendar
import os
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation, localcontext

from dotenv import load_dotenv

from app.schemas import InterestBreakdown, InterestRow, InvoiceData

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


RATE_WARNING = (
    "RBI bank rates can change over time. This estimate uses configured or user-supplied "
    "rates only. Verify historical rates and effective dates against RBI notifications."
)


def _validate_roles(invoice: InvoiceData) -> None:
    def key(value: str | None) -> str:
        return " ".join((value or "").casefold().split())

    seller, buyer = key(invoice.seller), key(invoice.buyer)
    if seller and seller == buyer:
        raise ValueError("Supplier and buyer must be different parties.")
    if invoice.confirmed_roles is not None:
        if not seller or not buyer or invoice.confirmed_roles != invoice.parties:
            raise ValueError("Party details changed. Confirm both roles again.")
    elif invoice.extracted_roles:
        original = invoice.extracted_roles
        if (seller and seller == key(original.buyer)) or (buyer and buyer == key(original.seller)):
            raise ValueError(
                "A party changed sides. Confirm the supplier and buyer before continuing."
            )


def calculate_interest(
    invoice: InvoiceData, reference_date: date | None = None
) -> InterestBreakdown:
    """Dated credits affect principal at the start of the day. Only anniversaries compound."""
    _validate_roles(invoice)
    as_of = reference_date or datetime.now(IST).date()
    deadline, reason = _deadline(invoice)
    preview_only = any(
        day and day > as_of for day in (invoice.invoice_date, invoice.acceptance_date)
    )
    payments = sorted(invoice.payments, key=lambda p: (p.date, p.kind, p.amount))
    rates = sorted(invoice.rate_periods, key=lambda r: r.effective_from)
    starts = [r.effective_from for r in rates]
    if len(set(starts)) != len(starts):
        raise ValueError("Use only one bank rate per effective date.")
    if any(day > as_of for day in starts) or any(p.date > as_of for p in payments):
        raise ValueError(
            "Payments, credits and rate changes cannot be later than the estimate date."
        )
    if len({(p.date, p.kind, p.amount) for p in payments}) != len(payments):
        raise ValueError(
            "Duplicate payment or credit with the same date, type and amount. "
            "Remove the duplicate or combine separate matching entries into one total."
        )
    is_balance = invoice.amount_basis == "balance"
    if payments and is_balance:
        raise ValueError(
            "Enter the original gross invoice amount before subtracting payments or credits."
        )

    gross = Decimal(str(invoice.amount))
    disputed = Decimal(str(invoice.disputed_amount))
    paid = sum(Decimal(str(p.amount)) for p in payments if p.kind == "payment")
    credits = sum(Decimal(str(p.amount)) for p in payments if p.kind == "credit")
    balance = gross - paid - credits
    net = balance - disputed
    if net < 0:
        raise ValueError(
            "Payments, credit notes and disputed amount together exceed the invoice total."
        )

    def rate_at(day: date) -> tuple[Decimal, str]:
        index = bisect_right(starts, day) - 1
        if index >= 0:
            return Decimal(str(rates[index].bank_rate_percent)), "dated override"
        if invoice.bank_rate_percent is not None:
            return Decimal(str(invoice.bank_rate_percent)), "user override"
        return RBI_BANK_RATE_PERCENT, "configured"

    annual = rate_at(as_of)[0] * 3
    # Every adjustment is positive and effective at the start of its date.
    # When the last one clears principal, its day earns no interest.
    through = as_of
    if preview_only:
        through = deadline
    elif not net:
        through = payments[-1].date - timedelta(days=1) if payments else deadline
    days = max(0, (through - deadline).days)
    ledger = []
    months = remaining = 0
    period = None
    rested = accrued = Decimal(0)
    start = deadline + timedelta(days=1)
    boundaries = set(starts) | {payment.date for payment in payments}
    with localcontext() as context:
        context.prec = 40
        while start <= through:
            anniversary = _anniversary(deadline, months + 1)
            period = (anniversary - start).days + 1
            end = min(anniversary, through)
            cuts = sorted(day for day in boundaries if start < day <= end)
            for stop in [*cuts, end + timedelta(days=1)]:
                principal = (
                    gross
                    - disputed
                    - sum(Decimal(str(p.amount)) for p in payments if p.date <= start)
                )
                bank, source = rate_at(start)
                duration = (stop - start).days
                charge = (
                    (principal + rested) * 3 * bank * duration / (1200 * period)
                    if principal
                    else Decimal(0)
                )
                accrued += charge
                if principal + accrued >= 10**13:
                    raise ValueError(
                        "Estimated balance is outside the supported range. Check dates and amount."
                    )
                ledger.append(
                    InterestRow(
                        start=start,
                        end=stop - timedelta(days=1),
                        days=duration,
                        month_days=period,
                        principal=float(principal),
                        rested_interest=float(rested),
                        bank_rate_percent=float(bank),
                        source=source,
                        interest=float(charge),
                        monthly_rest=stop > anniversary,
                    )
                )
                start = stop
            if end == anniversary:
                months += 1
                rested = accrued
                period = (_anniversary(deadline, months + 1) - end).days
            else:
                remaining = (end - _anniversary(deadline, months)).days
        interest = accrued.quantize(PAISA, rounding=ROUND_HALF_UP)
    return InterestBreakdown(
        invoice_number=invoice.invoice_number,
        preview_only=preview_only,
        amount_basis=invoice.amount_basis,
        invoice_amount=invoice.amount,
        remaining_balance=float(balance),
        principal=float(net),
        payments_total=float(paid),
        credits_total=float(credits),
        disputed_amount=invoice.disputed_amount,
        configured_bank_rate_percent=float(RBI_BANK_RATE_PERCENT),
        bank_rate_override=invoice.bank_rate_percent,
        rate_periods=rates,
        rate_warning=RATE_WARNING,
        ledger=ledger,
        payments=payments,
        roles=invoice.parties,
        roles_confirmed=invoice.confirmed_roles is not None,
        identifier_checks=invoice.checks,
        payment_deadline=deadline,
        as_of=as_of,
        days_overdue=days,
        full_months=months,
        remaining_days=remaining,
        period_days=period,
        annual_interest_rate_percent=float(annual),
        accrued_interest=float(interest),
        total_payable=0 if preview_only else float(net + interest),
        rule_applied="Future invoice or acceptance date. Check dates before making any proposal."
        if preview_only
        else (
            f"Section 15. {reason} Pay by {deadline}. Section 16 runs from {deadline + timedelta(days=1)} "
            f"if unpaid. As of {as_of}, {days} overdue days with unpaid principal. "
            f"{'Reported balance used throughout' if is_balance else 'Gross invoice'} "
            f"INR {gross:.2f} less payments "
            f"{paid:.2f}, credits {credits:.2f} and disputed {disputed:.2f} leaves {net:.2f}. "
            "Exclude disputed principal throughout. Apply payments and credits at the start of their date. "
            f"Annual rate at estimate date = 3 × {rate_at(as_of)[0]}% = {annual}% ({rate_at(as_of)[1]}). "
            f"{months} calendar monthly rests and {remaining} additional days. "
            "Each segment uses the outstanding principal plus previously rested interest, "
            "times the segment's annual rate divided by 12, prorated by days in the rest period. "
            "Accrual stops on full principal clearance. Round once to paise. " + RATE_WARNING
        ),
    )
