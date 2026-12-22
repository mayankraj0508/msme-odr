"""Illustrative negotiations. Scores measure interest split symmetry only."""

from decimal import ROUND_HALF_UP, Decimal

from app.schemas import DisputeAnalysisResponse, DisputeAnalyzeRequest, SettlementOption
from app.services.rag import retrieve_rules

DISCLAIMER = (
    "This is a draft discussion aid, not legal advice or a Council award. "
    "The score measures the split of interest only. It does not determine legal entitlement, "
    "the value of delayed cash, willingness to pay or the probability of recovery. "
    "Any concessions require agreement and legal review."
)


def _paise(amount: float) -> int:
    return int(Decimal(str(amount)) * 100)


def _rupees(paise: int) -> float:
    return float(Decimal(paise) / 100)


def _round_ratio(numerator: int, denominator: int) -> int:
    return int((Decimal(numerator) / denominator).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def _score(paid: int, accrued: int) -> int:
    if not accrued:
        return 100
    waived = accrued - paid
    return _round_ratio(100 * (accrued - abs(paid - waived)), accrued)


def _schedule(total: int, count: int) -> str:
    base, extra = divmod(total, count)
    if not base:
        raise ValueError(
            f"Choose at most {total} instalment(s) so each payment is at least one paisa."
        )
    if count == 1:
        return f"One payment of INR {_rupees(total):.2f} on day 30 after agreement."
    split = f"{count} payments of INR {_rupees(base):.2f}"
    if extra:
        split = (
            f"First {extra} at INR {_rupees(base + 1):.2f} each, "
            f"then {count - extra} at INR {_rupees(base):.2f} each"
        )
    return f"{split}. Every 30 days from day 30 to day {30 * count} after agreement."


def analyze_settlement(request: DisputeAnalyzeRequest) -> DisputeAnalysisResponse:
    breakdown = request.interest_breakdown
    principal = _paise(breakdown.principal)
    accrued = _paise(breakdown.accrued_interest)
    if not principal and breakdown.remaining_balance:
        raise ValueError(
            "The entire remaining balance is disputed. Reconcile the disputed amount "
            "before comparing proposals or making an interest-only claim."
        )
    if not principal and not accrued:
        raise ValueError(
            "The invoice is settled. No unpaid principal or interest remains to claim."
        )
    days = breakdown.days_overdue

    def offer(
        identifier: str,
        title: str,
        strategy: str,
        paid: int,
        payments: int,
        timeline: int,
        schedule: str,
        reason: str,
    ) -> SettlementOption:
        base, extra = divmod(principal + paid, payments)
        return SettlementOption(
            installments_paise=[]
            if identifier == "msefc-samadhaan"
            else [base + int(i < extra) for i in range(payments)],
            id=identifier,
            title=title,
            strategy=strategy,
            principal_payable=_rupees(principal),
            interest_payable=_rupees(paid),
            interest_forgone=_rupees(accrued - paid),
            total_payable=_rupees(principal + paid),
            installment_count=payments,
            estimated_timeline_days=timeline,
            schedule=schedule,
            fairness_score=_score(paid, accrued),
            rationale=(
                f"{reason} Of INR {_rupees(accrued):.2f} estimated interest, "
                f"INR {_rupees(paid):.2f} is included and INR {_rupees(accrued - paid):.2f} forgone."
            ),
        )

    half = _round_ratio(accrued, 2)
    deferred = _round_ratio(accrued * 2, 3)
    count = min(request.installments, principal + deferred)
    options = [
        offer(
            "fast-track-waiver",
            "Prompt payment",
            "fast_track_partial_interest_waiver",
            half,
            1,
            15,
            f"One payment of INR {_rupees(principal + half):.2f} within 15 days of agreement.",
            "Propose half the interest in exchange for prompt payment.",
        ),
        offer(
            "structured-installments",
            "Scheduled repayment",
            "structured_installment_plan",
            deferred,
            count,
            30 * count,
            _schedule(principal + deferred, count),
            "Propose two thirds of the interest in exchange for more time.",
        ),
        offer(
            "msefc-samadhaan",
            "Full claim for discussion",
            "statutory_section_16_escalation",
            accrued,
            1,
            90,
            "No agreed payment date. The 90-day reference period is for a decision, not payment.",
            "Retain all interest. If a dispute exists, consider a Section 18 reference to the MSEFC.",
        ),
    ]
    if not principal:
        for option in options:
            option.title += " · Interest only"
            option.rationale = (
                "Principal cleared. Verify that interest remains unpaid. " + option.rationale
            )
    if not days:
        options[-1].title = "Full principal preview"
        options[-1].schedule = "Payment is still within the permitted period."
        options[-1].rationale = "There is no overdue interest or current delayed-payment claim."
        options[-1].estimated_timeline_days = 0
    if breakdown.preview_only:
        # Retain the three API option IDs for preview clients without offering terms.
        for option in options:
            option.title = "Date review only"
            option.strategy = "preview_only"
            option.principal_payable = option.total_payable = 0
            option.installments_paise = []
            option.estimated_timeline_days = 0
            option.rationale = option.schedule = "Future date. Verify invoice and acceptance dates."
    # One statutory maximum credit window is a transparent age benchmark only.
    risk = "low" if days == 0 else "medium" if days <= 45 else "high"
    warning = " No delay yet. Do not present this as an overdue claim." if not days else ""
    if not principal:
        warning += (
            " Interest-only estimate. Principal cleared. Verify that interest remains unpaid."
        )
    if principal + deferred < 24:
        warning += f" At most {principal + deferred} payments of at least one paisa are possible."
    return DisputeAnalysisResponse(
        invoice_number=request.extracted_data.invoice_number,
        seller=request.extracted_data.seller,
        buyer=request.extracted_data.buyer,
        fairness_score=max(option.fairness_score for option in options),
        risk_level=risk,
        summary="Future date. Review dates before comparing offers."
        if breakdown.preview_only
        else (
            f"{days} days overdue. Delay band is {risk} (low at zero, medium at 1–45 days, high thereafter)."
            f"{warning} The score measures how evenly the estimated interest is split. "
            "Each offer keeps the remaining undisputed principal. Score = 100 × (1 − absolute difference between "
            "interest included and forgone / accrued interest), rounded to a whole number. "
            "If interest is zero, all splits score 100. Terms are examples, not statutory discounts. "
            "Party statements do not change amounts or scores."
        ),
        settlement_options=options,
        cited_rules=retrieve_rules(
            "Section 15 payment acceptance Section 16 interest monthly rests Section 18 conciliation "
            + (
                "written agreement"
                if request.extracted_data.has_written_agreement
                else "appointed day"
            )
        ),
        disclaimer=DISCLAIMER,
    )
