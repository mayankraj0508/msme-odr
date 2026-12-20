"""Draft a conciliation notice from figures the caller already supplied.

Nothing in this module recalculates Section 16 interest or picks new rupee
amounts. The principal, accrued interest, and the three settlement options are
copied from the request. The only choice made here is which of those three
options to feature, and how to lay the supplied text out.
"""

from __future__ import annotations

import json
from datetime import date

from app.schemas import (
    DisputeAnalysisResponse,
    InvoiceData,
    NoticeGenerateRequest,
    NoticeGenerateResponse,
    RuleSnippet,
    SettlementOption,
)

DISCLAIMER = (
    "This is a draft conciliation notice and settlement summary. It is not legal advice, "
    "not a demand that creates a new liability, and not an award, order, or decree of a "
    "Micro and Small Enterprises Facilitation Council, arbitrator, or court. Every figure "
    "is copied from the invoice, the interest breakdown, and the settlement analysis "
    "supplied with the request. Interest was not recalculated. A settlement option is a "
    "discussion proposal only. It binds the parties only if they record an agreement. "
    "If they do not, the Section 16 claim remains the accrued interest in the supplied "
    "breakdown."
)

_FAST_TRACK = "fast-track-waiver"
_STRUCTURED = "structured-installments"
_MSEFC = "msefc-samadhaan"


class UnknownOptionError(ValueError):
    """Raised when selected_option_id is not one of the three supplied options."""


def build_notice(request: NoticeGenerateRequest) -> NoticeGenerateResponse:
    """Select one supplied settlement option and render the draft notice."""
    selected, explicit = _select_option(request)
    invoice = request.extracted_data
    case_id = invoice.invoice_number or "case-unnumbered"
    subject = _subject(request.recipient_role, invoice, case_id)
    selection_note = _selection_note(selected, request.analysis, explicit)
    packet = _packet(request, selected, case_id, subject, selection_note)
    body = _render(packet, request.format)
    return NoticeGenerateResponse(
        case_id=case_id,
        invoice_number=invoice.invoice_number,
        selected_option_id=selected.id,
        recipient_role=request.recipient_role,
        format=request.format,
        subject=subject,
        body=body,
        cited_rules=list(request.analysis.cited_rules),
        disclaimer=DISCLAIMER,
    )


def _select_option(request: NoticeGenerateRequest) -> tuple[SettlementOption, bool]:
    options = request.analysis.settlement_options
    if request.selected_option_id is None:
        return _highest_fit(options, request.analysis), False

    wanted = request.selected_option_id
    if wanted.strip() == "":
        raise UnknownOptionError(_unknown_message(wanted, options))
    for option in options:
        if option.id == wanted:
            return option, True
    raise UnknownOptionError(_unknown_message(wanted, options))


def _unknown_message(wanted: str, options: list[SettlementOption]) -> str:
    valid = ", ".join(option.id for option in options)
    shown = wanted if wanted.strip() else "(empty)"
    return f"Unknown selected_option_id '{shown}'. Valid ids: {valid}."


def _highest_fit(
    options: list[SettlementOption],
    analysis: DisputeAnalysisResponse,
) -> SettlementOption:
    ranked = sorted(
        enumerate(options),
        key=lambda pair: (_fit(pair[1], analysis), -pair[0]),
        reverse=True,
    )
    return ranked[0][1]


def _fit(option: SettlementOption, analysis: DisputeAnalysisResponse) -> int:
    """Rank a supplied option. Higher is a closer fit. No rupee amount is computed.

    fast-track-waiver: fairness score, plus 20 when risk is low and 5 when medium.
    structured-installments: 100 minus the distance from a fairness score of 60,
    plus 10 when risk is medium.
    msefc-samadhaan: 100 minus the fairness score, plus 25 when risk is high and
    8 when risk is medium.
    Any other id scores 0 and is used only when it is the sole option.
    """
    score = analysis.fairness_score
    risk = analysis.risk_level
    if option.id == _FAST_TRACK:
        bonus = {"low": 20, "medium": 5, "high": 0}[risk]
        return score + bonus
    if option.id == _STRUCTURED:
        bonus = 10 if risk == "medium" else 0
        return 100 - abs(score - 60) + bonus
    if option.id == _MSEFC:
        bonus = {"low": 0, "medium": 8, "high": 25}[risk]
        return (100 - score) + bonus
    return 0


def _selection_note(
    selected: SettlementOption,
    analysis: DisputeAnalysisResponse,
    explicit: bool,
) -> str:
    ranking = "; ".join(
        f"{option.id}={_fit(option, analysis)}" for option in analysis.settlement_options
    )
    default = _highest_fit(analysis.settlement_options, analysis)
    if explicit:
        return (
            f"The request selected {selected.id}. "
            f"Highest fit for fairness score {analysis.fairness_score}/100 and risk "
            f"{analysis.risk_level} would be {default.id} ({ranking}). "
            "Fit only ranks the three supplied options. It does not change any amount."
        )
    return (
        f"No selected_option_id was supplied. Highest fit for fairness score "
        f"{analysis.fairness_score}/100 and risk {analysis.risk_level} is {selected.id} "
        f"({ranking}). Fit only ranks the three supplied options. It does not change any amount."
    )


def _subject(role: str, invoice: InvoiceData, case_id: str) -> str:
    if role == "seller":
        return (
            f"Settlement summary for the supplier file — {case_id} — {invoice.seller}"
        )
    if role == "msefc":
        return (
            f"Draft MSEFC conciliation reference — {case_id} — "
            f"{invoice.seller} and {invoice.buyer}"
        )
    return (
        f"Conciliation notice under the MSMED Act, 2006 — {case_id} — "
        f"{invoice.seller} to {invoice.buyer}"
    )


def _packet(
    request: NoticeGenerateRequest,
    selected: SettlementOption,
    case_id: str,
    subject: str,
    selection_note: str,
) -> dict:
    invoice = request.extracted_data
    breakdown = request.interest_breakdown
    analysis = request.analysis
    currency = invoice.currency
    return {
        "subject": subject,
        "case_id": case_id,
        "invoice_number": invoice.invoice_number,
        "recipient_role": request.recipient_role,
        "addressee": _addressee(request.recipient_role, invoice),
        "statute": (
            "Draft prepared under Sections 15, 16, and 18 of the Micro, Small and "
            "Medium Enterprises Development Act, 2006. Section 15 is the payment date. "
            "Section 16 is the interest already calculated in the breakdown. Section 18 "
            "is the conciliation reference to the Micro and Small Enterprises Facilitation "
            "Council. This draft is the discussion paper for that conciliation. It is not "
            "the Council's decision."
        ),
        "invoice": {
            "seller": invoice.seller,
            "buyer": invoice.buyer,
            "invoice_number": _text(invoice.invoice_number),
            "invoice_date": _date_text(invoice.invoice_date),
            "due_date": _date_text(invoice.due_date),
            "amount": _money(invoice.amount, currency),
            "currency": currency,
            "has_written_agreement": invoice.has_written_agreement,
        },
        "interest_breakdown": {
            "principal": _money(breakdown.principal, currency),
            "days_overdue": breakdown.days_overdue,
            "annual_interest_rate_percent": breakdown.annual_interest_rate_percent,
            "accrued_interest": _money(breakdown.accrued_interest, currency),
            "total_payable": _money(breakdown.total_payable, currency),
            "rule_applied": breakdown.rule_applied,
        },
        "analysis": {
            "fairness_score": analysis.fairness_score,
            "risk_level": analysis.risk_level,
            "summary": analysis.summary,
            "analysis_disclaimer": analysis.disclaimer,
        },
        "selection_note": selection_note,
        "selected_option": _option_fields(selected, currency),
        "other_options": [
            _option_fields(option, currency)
            for option in analysis.settlement_options
            if option.id != selected.id
        ],
        "cited_rules": [_rule_fields(rule) for rule in analysis.cited_rules],
        "disclaimer": DISCLAIMER,
    }


def _option_fields(option: SettlementOption, currency: str) -> dict:
    return {
        "id": option.id,
        "title": option.title,
        "strategy": option.strategy,
        "principal_payable": _money(option.principal_payable, currency),
        "interest_payable": _money(option.interest_payable, currency),
        "total_payable": _money(option.total_payable, currency),
        "installment_count": option.installment_count,
        "estimated_timeline_days": option.estimated_timeline_days,
        "rationale": option.rationale,
    }


def _rule_fields(rule: RuleSnippet) -> dict:
    return {"title": rule.title, "content": rule.content, "score": rule.score}


def _addressee(role: str, invoice: InvoiceData) -> str:
    if role == "seller":
        return (
            f"Prepared for the supplier's own file. Supplier: {invoice.seller}. "
            f"Buyer named in the invoice: {invoice.buyer}."
        )
    if role == "msefc":
        return (
            "Prepared as a draft reference summary for the Micro and Small Enterprises "
            f"Facilitation Council. Supplier: {invoice.seller}. Buyer: {invoice.buyer}. "
            "Filing on the MSME Samadhaan portal remains a separate step."
        )
    return (
        f"Addressed to the buyer, {invoice.buyer}, at the request of the supplier, "
        f"{invoice.seller}."
    )


def _render(packet: dict, output_format: str) -> str:
    if output_format == "json":
        return json.dumps(packet, indent=2, ensure_ascii=False)
    if output_format == "text":
        return _render_text(packet)
    return _render_markdown(packet)


def _render_markdown(packet: dict) -> str:
    invoice = packet["invoice"]
    interest = packet["interest_breakdown"]
    analysis = packet["analysis"]
    selected = packet["selected_option"]
    lines = [
        f"# {packet['subject']}",
        "",
        "DRAFT — not an award and not legal advice.",
        "",
        packet["addressee"],
        "",
        packet["statute"],
        "",
        "## Case",
        "",
        f"- Case id: {packet['case_id']}",
        f"- Invoice number: {packet['invoice_number'] or 'not supplied'}",
        f"- Recipient role: {packet['recipient_role']}",
        "",
        "## Invoice",
        "",
        f"- Supplier: {invoice['seller']}",
        f"- Buyer: {invoice['buyer']}",
        f"- Invoice date: {invoice['invoice_date']}",
        f"- Due date on the invoice: {invoice['due_date']}",
        f"- Invoice amount: {invoice['amount']}",
        f"- Written agreement on record: {'yes' if invoice['has_written_agreement'] else 'no'}",
        "",
        "## Section 16 interest breakdown (copied, not recalculated)",
        "",
        f"- Principal: {interest['principal']}",
        f"- Days overdue: {interest['days_overdue']}",
        f"- Annual interest rate (percent): {interest['annual_interest_rate_percent']}",
        f"- Accrued interest: {interest['accrued_interest']}",
        f"- Total payable on the breakdown: {interest['total_payable']}",
        "",
        "Rule applied:",
        "",
        interest["rule_applied"],
        "",
        "## Settlement analysis (copied)",
        "",
        f"- Fairness score: {analysis['fairness_score']}/100",
        f"- Risk level: {analysis['risk_level']}",
        "",
        analysis["summary"],
        "",
        "## Selected settlement option",
        "",
        packet["selection_note"],
        "",
        *_option_lines(selected),
        "",
        "## Other supplied options (not selected)",
        "",
    ]
    others = packet["other_options"]
    if not others:
        lines.append("No other option was supplied.")
    for option in others:
        lines.extend(_option_lines(option))
        lines.append("")
    lines.extend(
        [
            "## Cited rules",
            "",
        ]
    )
    if not packet["cited_rules"]:
        lines.append("No rule snippet was supplied with the analysis.")
    for rule in packet["cited_rules"]:
        lines.append(f"### {rule['title']} (score {rule['score']})")
        lines.append("")
        lines.append(rule["content"])
        lines.append("")
    lines.extend(
        [
            "## Disclaimer",
            "",
            packet["disclaimer"],
            "",
            "Analysis disclaimer supplied with the request:",
            "",
            analysis["analysis_disclaimer"],
        ]
    )
    return "\n".join(lines).rstrip() + "\n"


def _option_lines(option: dict) -> list[str]:
    schedule = (
        "Single payment."
        if option["installment_count"] == 1
        else f"{option['installment_count']} instalments."
    )
    return [
        f"### {option['title']}",
        "",
        f"- Id: {option['id']}",
        f"- Strategy: {option['strategy']}",
        f"- Principal payable: {option['principal_payable']}",
        f"- Interest payable: {option['interest_payable']}",
        f"- Total payable: {option['total_payable']}",
        f"- Instalments: {schedule}",
        f"- Estimated timeline: {option['estimated_timeline_days']} days",
        "",
        option["rationale"],
    ]


def _render_text(packet: dict) -> str:
    markdown = _render_markdown(packet)
    lines: list[str] = []
    for raw in markdown.splitlines():
        line = raw
        if line.startswith("### "):
            line = line[4:].upper()
        elif line.startswith("## "):
            line = line[3:].upper()
        elif line.startswith("# "):
            line = line[2:]
        lines.append(line)
    return "\n".join(lines).rstrip() + "\n"


def _money(amount: float, currency: str) -> str:
    return f"{float(amount):.2f} {currency}"


def _date_text(value: date | None) -> str:
    if value is None:
        return "not supplied"
    return value.isoformat()


def _text(value: str | None) -> str:
    if value is None or not value.strip():
        return "not supplied"
    return value
