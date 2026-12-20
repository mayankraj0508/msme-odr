"""Deterministic settlement options for a delayed-payment case.

The score, risk label, and three payment figures are plain Python. Interest is
not recalculated here: every rupee comes from the principal and accrued
interest already stored on the interest breakdown, rounded to paise.
"""

from __future__ import annotations

import re

from app.schemas import DisputeAnalysisResponse, DisputeAnalyzeRequest, SettlementOption
from app.services.rag import retrieve_rules

DISCLAIMER = (
    "This is a deterministic discussion aid. It does not recompute MSMED Act interest, "
    "does not look up the RBI bank rate for a particular period, and is not legal advice "
    "or a Micro and Small Enterprises Facilitation Council award. A waiver applies only "
    "if both sides agree. If they do not, the Section 16 claim remains the full accrued "
    "interest supplied in the breakdown."
)

_BUYER_STANCE_POINTS = {"cooperative": 10, "hostile": -15, "mixed": -4, "unknown": 0}
_SELLER_STANCE_POINTS = {"cooperative": 6, "hostile": -6, "mixed": -3, "unknown": 0}

_COOPERATIVE = (
    r"\bsettle(?:s|d|ment)?\b",
    r"\bagree(?:s|d)?\b",
    r"\baccept(?:s|ed)?\b",
    r"\bwill pay\b",
    r"\bready to pay\b",
    r"\binstal+ments?\b",
    r"\bnegotiat(?:e|ion|ing)\b",
    r"\bconciliat(?:e|ion|ing)\b",
    r"\bwaiv(?:e|er|ing)\b",
)
_HOSTILE = (
    r"\bdeny\b",
    r"\bdenies\b",
    r"\bdenied\b",
    r"\breject(?:s|ed)?\b",
    r"\brefus(?:e|es|ed|al)\b",
    r"\bnot liable\b",
    r"\bno liability\b",
    r"\bcounter-?claim\b",
    r"\bwill not pay\b",
    r"\bwon't pay\b",
    r"\bfraud\b",
    r"\bno settlement\b",
    r"\bwill not negotiate\b",
)
_BUYER_HOSTILE = _HOSTILE + (r"\bdefects?\b", r"\bquality\b")


def analyze_settlement(request: DisputeAnalyzeRequest) -> DisputeAnalysisResponse:
    """Score the case and return three settlement options plus cited rule sections."""
    principal = _paise(request.interest_breakdown.principal)
    accrued = _paise(max(0.0, request.interest_breakdown.accrued_interest))
    days = request.interest_breakdown.days_overdue
    agreement = request.extracted_data.has_written_agreement
    buyer_tone = _classify_stance(request.buyer_stance, role="buyer")
    seller_tone = _classify_stance(request.seller_stance, role="seller")
    installments = _installment_count(request.installments)

    score, score_notes = _fairness_score(days, agreement, buyer_tone, seller_tone)
    risk = _risk_level(score, days, agreement, buyer_tone)
    options = _options(principal, accrued, installments, request.extracted_data.currency)
    cited = retrieve_rules(_rule_query(request, principal, accrued), top_k=3)

    return DisputeAnalysisResponse(
        fairness_score=score,
        risk_level=risk,
        summary=_summary(request, score, risk, score_notes, buyer_tone, seller_tone, principal, accrued),
        settlement_options=options,
        cited_rules=cited,
        disclaimer=DISCLAIMER,
    )


def _fairness_score(
    days: int,
    has_written_agreement: bool,
    buyer_tone: str,
    seller_tone: str,
) -> tuple[int, list[str]]:
    points = 50
    notes = ["The score starts at 50."]
    if days <= 0:
        points -= 15
        notes.append("Minus 15 because the statutory payment date has not passed.")
    elif days <= 45:
        points += 8
        notes.append(f"Plus 8 because the invoice is {days} days overdue, within 45 days.")
    elif days <= 90:
        points += 14
        notes.append(f"Plus 14 because the invoice is {days} days overdue (46 to 90 days).")
    elif days <= 180:
        points += 18
        notes.append(f"Plus 18 because the invoice is {days} days overdue (91 to 180 days).")
    else:
        points += 22
        notes.append(f"Plus 22 because the invoice is {days} days overdue (more than 180 days).")

    if has_written_agreement:
        points += 10
        notes.append("Plus 10 because a written agreement is on record, so the Section 15 45-day cap applies.")
    else:
        points -= 8
        notes.append(
            "Minus 8 because no written agreement is on record. Section 15 then uses the 15-day rule, "
            "and the credit period is easier to argue about."
        )

    buyer_delta = _BUYER_STANCE_POINTS[buyer_tone]
    seller_delta = _SELLER_STANCE_POINTS[seller_tone]
    points += buyer_delta + seller_delta
    notes.append(_stance_note("Buyer", buyer_tone, buyer_delta))
    notes.append(_stance_note("Seller", seller_tone, seller_delta))
    return max(0, min(100, points)), notes


def _risk_level(score: int, days: int, has_written_agreement: bool, buyer_tone: str) -> str:
    if buyer_tone == "hostile" or days > 180 or score < 45 or (not has_written_agreement and days > 90):
        return "high"
    if days <= 0 and buyer_tone != "hostile":
        return "low"
    if score >= 75 and days <= 45 and buyer_tone != "hostile":
        return "low"
    if score >= 80 and buyer_tone == "cooperative" and days <= 120:
        return "low"
    return "medium"


def _options(
    principal: float,
    accrued: float,
    installments: int,
    currency: str,
) -> list[SettlementOption]:
    half_interest = _paise(accrued * 0.5)
    two_thirds_interest = _paise(accrued * (2.0 / 3.0))
    schedule_days = 30 * installments
    return [
        SettlementOption(
            id="fast-track-waiver",
            title="Fast-track: full principal and half the accrued interest",
            strategy="fast_track_partial_interest_waiver",
            principal_payable=principal,
            interest_payable=half_interest,
            total_payable=_paise(principal + half_interest),
            installment_count=1,
            estimated_timeline_days=15,
            rationale=(
                f"One payment of the full principal ({_money(principal, currency)}) plus half the "
                f"accrued interest ({_money(half_interest, currency)}). The other half "
                f"({_money(_paise(accrued - half_interest), currency)}) is a conciliation waiver "
                "in exchange for payment within 15 days. The waiver is not a new interest calculation. "
                "If the buyer does not pay, it falls away and the full accrued interest remains the claim."
            ),
        ),
        SettlementOption(
            id="structured-installments",
            title=f"Structured plan: full principal and two-thirds interest in {installments} instalments",
            strategy="structured_installment_plan",
            principal_payable=principal,
            interest_payable=two_thirds_interest,
            total_payable=_paise(principal + two_thirds_interest),
            installment_count=installments,
            estimated_timeline_days=schedule_days,
            rationale=(
                f"The full principal ({_money(principal, currency)}) plus two-thirds of the accrued "
                f"interest ({_money(two_thirds_interest, currency)}), paid in {installments} "
                f"instalments over {schedule_days} days. Interest is adjusted down from the supplied "
                "Section 16 figure because the buyer commits to a dated schedule. The monthly-rests "
                "formula is not run again."
            ),
        ),
        SettlementOption(
            id="msefc-samadhaan",
            title="MSEFC / Samadhaan: full Section 16 claim",
            strategy="statutory_section_16_escalation",
            principal_payable=principal,
            interest_payable=accrued,
            total_payable=_paise(principal + accrued),
            installment_count=1,
            estimated_timeline_days=90,
            rationale=(
                f"The full principal ({_money(principal, currency)}) plus the full accrued interest "
                f"supplied in the breakdown ({_money(accrued, currency)}). This is the Section 16 claim "
                "for a reference to the Micro and Small Enterprises Facilitation Council on the MSME "
                "Samadhaan portal. Section 18 requires the Council to decide a reference within 90 days "
                "of the reference. Use this path when the buyer will not take a waiver or a schedule."
            ),
        ),
    ]


def _summary(
    request: DisputeAnalyzeRequest,
    score: int,
    risk: str,
    notes: list[str],
    buyer_tone: str,
    seller_tone: str,
    principal: float,
    accrued: float,
) -> str:
    invoice = request.extracted_data
    reference = invoice.invoice_number or "the uploaded invoice"
    agreement = (
        "A written agreement is on record."
        if invoice.has_written_agreement
        else "No written agreement is on record."
    )
    joined = " ".join(notes)
    return (
        f"{invoice.seller} claims {_money(principal, invoice.currency)} principal from {invoice.buyer} "
        f"on {reference}, {request.interest_breakdown.days_overdue} days overdue. {agreement} "
        f"Buyer stance: {buyer_tone}. Seller stance: {seller_tone}. "
        f"Fairness score {score}/100. Settlement risk is {risk}. {joined} "
        f"All three options use only this principal and the supplied accrued interest of "
        f"{_money(accrued, invoice.currency)}."
    )


def _rule_query(request: DisputeAnalyzeRequest, principal: float, accrued: float) -> str:
    agreement = "written agreement" if request.extracted_data.has_written_agreement else "no written agreement"
    buyer = (request.buyer_stance or "not stated")[:200]
    seller = (request.seller_stance or "not stated")[:200]
    return (
        "MSMED Act settlement conciliation Samadhaan MSEFC section 15 section 16 "
        "section 17 section 18 compound interest monthly rests 45 day cap 15 day rule "
        f"{agreement} days overdue {request.interest_breakdown.days_overdue} "
        f"principal {principal:.2f} accrued interest {accrued:.2f} "
        f"buyer stance {buyer} seller stance {seller}"
    )


def _classify_stance(text: str | None, role: str) -> str:
    if text is None or not text.strip():
        return "unknown"
    lowered = text.lower()
    hostile_patterns = _BUYER_HOSTILE if role == "buyer" else _HOSTILE
    hostile = _matches(lowered, hostile_patterns)
    cooperative = _matches(lowered, _COOPERATIVE)
    if hostile and cooperative:
        return "mixed"
    if hostile:
        return "hostile"
    if cooperative:
        return "cooperative"
    return "unknown"


def _matches(text: str, patterns: tuple[str, ...]) -> bool:
    return any(re.search(pattern, text) for pattern in patterns)


def _stance_note(party: str, tone: str, delta: int) -> str:
    if tone == "unknown":
        return f"{party} stance was not supplied, so it changes the score by 0."
    sign = "Plus" if delta > 0 else "Minus"
    return f"{sign} {abs(delta)} because the {party.lower()} stance reads as {tone}."


def _installment_count(value: int) -> int:
    return min(24, max(1, int(value)))


def _paise(value: float) -> float:
    return round(float(value) + 0.0, 2)


def _money(amount: float, currency: str) -> str:
    return f"{amount:.2f} {currency}"
