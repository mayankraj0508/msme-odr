"""Render a discussion draft after the API verifies the case and offers."""

from __future__ import annotations

import json
from datetime import date

from app.schemas import (
    InvoiceData,
    NoticeGenerateRequest,
    NoticeGenerateResponse,
    RuleSnippet,
    SettlementOption,
)

LANGUAGE = {
    "draft": "English discussion draft. Statutory references are summaries, not official quotations.",
    "hi_summary": "यह अंग्रेज़ी मसौदे का संक्षिप्त सार है। यह कानूनी सलाह या परिषद का निर्णय नहीं है।",
    "registry": "Offline syntax checks only. No government registry was queried.",
}

DISCLAIMER = (
    "This is a draft conciliation notice and settlement summary. It is not legal advice, "
    "not a demand that creates a new liability, and not an award, order, or decree of a "
    "Micro and Small Enterprises Facilitation Council, arbitrator, or court. "
    "All figures are estimates based on supplied data. Verify the unpaid balance, "
    "eligibility, acceptance, applicable bank rates and legal terms before use. "
    "No reference has been filed and no agreement is created by this draft."
)


class UnknownOptionError(ValueError):
    """Raised when selected_option_id is not one of the three supplied options."""


def build_notice(request: NoticeGenerateRequest) -> NoticeGenerateResponse:
    """Select one supplied settlement option and render the draft notice."""
    selected, explicit = _select_option(request)
    invoice = request.extracted_data
    case_id = invoice.invoice_number or "case-unnumbered"
    subject = _subject(request.recipient_role, invoice, case_id)
    selection_note = (
        "Selected by the user."
        if explicit
        else "No option selected. Showing the most even interest split, using display order for ties."
    )
    packet = _packet(request, selected, case_id, subject, selection_note)
    body = _render(packet, request.format)
    return NoticeGenerateResponse(
        case_id=case_id,
        invoice_number=invoice.invoice_number,
        selected_option_id=selected.id,
        recipient_role=request.recipient_role,
        format=request.format,
        subject=subject,
        language=packet["language"],
        body=body,
        cited_rules=list(request.analysis.cited_rules),
        disclaimer=DISCLAIMER,
    )


def _select_option(request: NoticeGenerateRequest) -> tuple[SettlementOption, bool]:
    options = request.analysis.settlement_options
    if request.selected_option_id is None:
        return max(options, key=lambda option: option.fairness_score), False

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


def _subject(role: str, invoice: InvoiceData, case_id: str) -> str:
    if role == "seller":
        return f"Draft conciliation proposal to the supplier — {case_id} — {invoice.seller}"
    if role == "msefc":
        return (
            f"Draft MSEFC conciliation reference — {case_id} — {invoice.seller} and {invoice.buyer}"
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
    request_text = (
        "We request conciliation under Section 18 regarding the disputed payment below. "
        "The parties should supply the invoice, delivery records and correspondence."
        if request.recipient_role == "msefc"
        else "Please review the invoice, delivery records and proposed terms. Confirm the unpaid amount "
        "or identify disputed items in writing and propose a date for conciliation."
    )
    if not breakdown.days_overdue:
        request_text = "The payment deadline has not passed. This is a preview only. No overdue payment is claimed."
    language = {
        **LANGUAGE,
        "hi_case": (
            f"आपूर्तिकर्ता {invoice.seller}। खरीदार {invoice.buyer}। "
            f"प्रस्तावित राशि {_money(selected.total_payable, currency)}।"
        ),
    }
    return {
        "subject": subject,
        "language": language,
        "calculation_audit": breakdown.model_dump(mode="json"),
        "case_id": case_id,
        "invoice_number": invoice.invoice_number,
        "recipient_role": request.recipient_role,
        "addressee": _addressee(request.recipient_role, invoice),
        "request": request_text,
        "statute": (
            "Draft prepared under Sections 15, 16, and 18 of the Micro, Small and "
            "Medium Enterprises Development Act, 2006. Section 15 is the payment date. "
            "Section 16 is the interest already calculated in the breakdown. Section 18 "
            "is the conciliation reference to the Micro and Small Enterprises Facilitation "
            "Council. This draft is the discussion paper for that conciliation. It is not "
            "the Council's decision. If conciliation fails, the Council may arbitrate or refer the dispute for arbitration."
        ),
        "invoice": {
            "seller": invoice.seller,
            "buyer": invoice.buyer,
            "invoice_number": _text(invoice.invoice_number),
            "invoice_date": _date_text(invoice.invoice_date),
            "due_date": _date_text(invoice.due_date),
            "acceptance_date": _date_text(invoice.acceptance_date),
            "amount": _money(invoice.amount, currency),
            "currency": currency,
            "has_written_agreement": invoice.has_written_agreement,
        },
        "interest_breakdown": {
            "principal": _money(breakdown.principal, currency),
            "payment_deadline": breakdown.payment_deadline.isoformat(),
            "as_of": breakdown.as_of.isoformat(),
            "days_overdue": breakdown.days_overdue,
            "annual_interest_rate_percent": breakdown.annual_interest_rate_percent,
            "accrued_interest": _money(breakdown.accrued_interest, currency),
            "total_payable": _money(breakdown.total_payable, currency),
            "rule_applied": breakdown.rule_applied,
        },
        "analysis": {
            "fairness_score": selected.fairness_score,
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
        "schedule": option.schedule,
        "fairness_score": option.fairness_score,
        "interest_forgone": _money(option.interest_forgone, currency),
        "rationale": option.rationale,
    }


def _rule_fields(rule: RuleSnippet) -> dict:
    return {"title": rule.title, "content": rule.content, "score": rule.score}


def _addressee(role: str, invoice: InvoiceData) -> str:
    if role == "seller":
        return f"To the supplier, {invoice.seller}, regarding payment by {invoice.buyer}. "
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
    audit = packet["calculation_audit"]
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
        packet["request"],
        "",
        LANGUAGE["draft"],
        "",
        LANGUAGE["hi_summary"],
        "",
        packet["language"]["hi_case"],
        "",
        LANGUAGE["registry"],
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
        f"- Acceptance or deemed acceptance date: {invoice['acceptance_date']}",
        f"- Due date on the invoice: {invoice['due_date']}",
        f"- Invoice amount: {invoice['amount']}",
        f"- Written agreement on record: {'yes' if invoice['has_written_agreement'] else 'no'}",
        "",
        "## Section 16 interest estimate",
        "",
        f"- Payments: {audit['payments_total']:.2f} INR",
        f"- Credits: {audit['credits_total']:.2f} INR",
        f"- Disputed and excluded: {audit['disputed_amount']:.2f} INR",
        *[f"- {p['date']} {p['kind']}: {p['amount']:.2f} INR" for p in audit["payments"]],
        *[
            f"- Bank rate from {r['effective_from']}: {r['bank_rate_percent']}% (user entry)"
            for r in audit["rate_periods"]
        ],
        (
            f"- Initial bank rate: {audit['bank_rate_override'] or audit['configured_bank_rate_percent']}% "
            f"({'user override' if audit['bank_rate_override'] else 'configured'})"
        ),
        f"- Principal: {interest['principal']}",
        f"- Payment deadline: {interest['payment_deadline']}",
        f"- Estimated through: {interest['as_of']}",
        f"- Days overdue: {interest['days_overdue']}",
        f"- Annual interest rate at estimate date (percent): {interest['annual_interest_rate_percent']}",
        f"- Accrued interest: {interest['accrued_interest']}",
        f"- Total payable on the breakdown: {interest['total_payable']}",
        "",
        "Rule applied:",
        "",
        interest["rule_applied"],
        "",
        "## Settlement analysis",
        "",
        f"- Selected interest balance score: {analysis['fairness_score']}/100",
        f"- Delay band: {analysis['risk_level']}",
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
    return [
        f"### {option['title']}",
        "",
        f"- Id: {option['id']}",
        f"- Strategy: {option['strategy']}",
        f"- Principal payable: {option['principal_payable']}",
        f"- Interest payable: {option['interest_payable']}",
        f"- Interest forgone: {option['interest_forgone']}",
        f"- Total payable: {option['total_payable']}",
        f"- Schedule: {option['schedule']}",
        f"- Interest balance score: {option['fairness_score']}/100",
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
