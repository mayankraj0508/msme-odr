"""Render a discussion draft after the API verifies the case and offers."""

from __future__ import annotations

import json
import re
from datetime import date

from app.schemas import (
    InvoiceData,
    NoticeGenerateRequest,
    NoticeGenerateResponse,
    RuleSnippet,
    SettlementOption,
)
from app.services.copilot import compose
from app.services.reconciliation import reconcile

LANGUAGE = {
    "draft": "English draft. Legislative references are summaries, not official quotations.",
    "hi_summary": "यह सुलह के लिए तैयार हिंदी मसौदा है। क़ानून की आधिकारिक प्रति अलग से जाँचें। इसे कानूनी सलाह या परिषद का फ़ैसला न मानें।",
    "registry": "Offline syntax checks only. No government registry was queried.",
    "method": "Fixed rules calculate the amounts. Local legal search uses BM25 and LSA with TF-IDF fallback. No LLM determines entitlement or calculates amounts.",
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
    if request.interest_breakdown.preview_only:
        subject = f"Date review only — {case_id}"
        selection_note = "Date review only. No terms proposed."
    packet = _packet(request, selected, case_id, subject, selection_note)
    # Recompute metadata from the submitted evidence. Never trust or send a client verdict.
    report = None
    if request.supporting_documents is not None:
        report = reconcile(request, request.supporting_documents)
        packet["reconciliation"] = report.model_dump(mode="json")
    brief, verification = compose(request, selected, _rupees)
    packet.update(brief=brief, verification=verification)
    if brief:
        packet["language"]["hi_notice"] = _hindi_notice(
            request, case_id, brief["hi"], packet["language"]["hi_case"]
        )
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
        brief=brief,
        verification=verification,
        reconciliation=report,
        markdown_body=_render_markdown(packet)
        if request.use_copilot and request.format != "markdown"
        else None,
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


def _hindi_notice(request, case_id, brief, summary):
    invoice = request.extracted_data
    recipient = {
        "buyer": f"खरीदार {invoice.buyer}",
        "seller": f"आपूर्तिकर्ता {invoice.seller}",
        "msefc": "सूक्ष्म एवं लघु उद्यम सुविधा परिषद",
    }[request.recipient_role]
    closing = (
        "कृपया धारा 18 के तहत सुलह के इस अनुरोध पर विचार करें। इसे अभी दाखिल नहीं किया गया है।"
        if request.recipient_role == "msefc"
        else "कृपया चालान और भुगतान का मिलान करें। किसी रकम पर आपत्ति हो तो उसका कारण लिखकर भेजें और सुलह के लिए तारीख सुझाएँ।"
    )
    return f"सेवा में, {recipient}। चालान {case_id} के संबंध में सुलह का प्रस्ताव।\n\n{brief}\n\n{summary}\n\n{closing}"


def _hindi_summary(request: NoticeGenerateRequest, offer: SettlementOption) -> str:
    invoice, audit = request.extracted_data, request.interest_breakdown
    if audit.preview_only:
        return "चालान या स्वीकृति की तिथि भविष्य की है। कृपया तिथि जाँचें। भुगतान का कोई प्रस्ताव नहीं बनाया गया है।"
    if not audit.days_overdue:
        return (
            f"भुगतान की समय सीमा अभी बाकी है। {_rupees(audit.principal)} की राशि केवल जानकारी के लिए है। "
            "देरी का कोई ब्याज नहीं जोड़ा गया है।"
        )
    if audit.principal:
        basis = (
            f"अविवादित मूलधन {_rupees(audit.principal)} है। "
            f"इस प्रस्ताव में {_rupees(offer.interest_payable)} ब्याज शामिल है।"
        )
    else:
        basis = "मूलधन का हिसाब पूरा हो चुका है। जाँच लें कि ब्याज अब भी बाकी है।"
    if offer.id == "fast-track-waiver":
        timing = "पूरी राशि समझौते के 15 दिन के भीतर एक बार में दी जाएगी।"
    elif offer.id == "structured-installments":
        timing = (
            f"भुगतान {offer.installment_count} किस्तों में होगा। "
            "पहली किस्त समझौते के 30 दिन बाद और उसके बाद हर 30 दिन में एक किस्त दी जाएगी।"
            if offer.installment_count > 1
            else "पूरी राशि समझौते के 30 दिन बाद एक बार में दी जाएगी।"
        )
    else:
        timing = "ब्याज में कोई छूट नहीं दी गई है। भुगतान की तारीख तय नहीं हुई है।"
    return (
        f"दोनों पक्षों की सहमति होने पर खरीदार {invoice.buyer} आपूर्तिकर्ता {invoice.seller} को "
        f"कुल {_rupees(offer.total_payable)} का भुगतान करेगा। {basis} {timing}"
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
    if breakdown.preview_only:
        request_text = (
            "Future invoice or acceptance date. This is a preview only. "
            "Correct the dates before comparing terms. No payment is requested."
        )
    elif not breakdown.days_overdue:
        request_text = "The payment deadline has not passed. This is a preview only. No overdue payment is claimed."
    elif not breakdown.principal:
        request_text = (
            "Principal has been paid or credited in full. This interest-only proposal assumes "
            "the accrued interest remains unpaid. Verify the interest payment record before use."
        )
    if breakdown.amount_basis == "balance":
        request_text += (
            " The reported balance is used throughout. Earlier payments and interest "
            "cannot be reconstructed without the gross amount and dated adjustments."
        )
    language = {**LANGUAGE, "hi_case": _hindi_summary(request, selected)}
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
            "Under the MSMED Act, 2006, Section 15 sets the payment deadline. "
            "Section 16 provides for compound interest at three times the RBI bank rate, "
            "with monthly rests. Under Section 18, either party may refer an eligible dispute "
            "to the Micro and Small Enterprises Facilitation Council for conciliation. "
            "If conciliation fails, the Council may arbitrate or refer the dispute for arbitration."
        ),
        "invoice": {
            "seller": invoice.seller,
            "buyer": invoice.buyer,
            "invoice_number": _text(invoice.invoice_number),
            "invoice_date": _date_text(invoice.invoice_date),
            "due_date": _date_text(invoice.due_date),
            "acceptance_date": _date_text(invoice.acceptance_date),
            "amount": _money(invoice.amount, currency),
            "amount_basis": breakdown.amount_basis,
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
    return rule.model_dump(mode="json")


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


def _rupees(amount: float | str) -> str:
    """Group an already rounded amount for display. Preserve JSON money strings."""
    number = amount.removesuffix(" INR") if isinstance(amount, str) else f"{amount:.2f}"
    whole, paise = number.split(".")
    groups = [whole[-3:]]
    for end in range(len(whole) - 3, 0, -2):
        groups.append(whole[max(0, end - 2) : end])
    return "₹" + ",".join(reversed(groups)) + "." + paise


def _render_markdown(packet: dict) -> str:
    invoice = packet["invoice"]
    audit = packet["calculation_audit"]
    offer = packet["selected_option"]
    language = packet["language"]
    # Format the exact schedule from the engine without recalculating any instalments.
    schedule = re.sub(r"INR (\d+\.\d{2})", lambda m: _rupees(m[1]), offer["schedule"])
    acceptance = invoice["acceptance_date"]
    if acceptance == "not supplied":
        acceptance = f"{invoice['invoice_date']} (invoice date used as a proxy)"
    terms = "No written terms confirmed. The 15-day period applies."
    if invoice["has_written_agreement"]:
        terms = (
            f"Written due date {invoice['due_date']}, subject to the 45-day cap."
            if invoice["due_date"] != "not supplied"
            else "Written due date missing. The 45-day cap is an assumption."
        )
    if audit["preview_only"]:
        return (
            "\n\n".join(
                [
                    f"# {packet['subject']}",
                    packet["request"],
                    language["hi_case"],
                    packet["disclaimer"],
                ]
            )
            + "\n"
        )
    first = audit["ledger"][0] if audit["ledger"] else None
    amount_label = "Reported balance" if audit["amount_basis"] == "balance" else "Gross amount"
    rate_line = (
        f"- Initial bank rate: {first['bank_rate_percent']}% ({first['source']}, "
        f"first accrual on {first['start']})"
        if first
        else "- No bank rate applied. No interest accrued."
    )
    brief = packet["brief"]
    lines = [
        f"# {packet['subject']}",
        "",
        "DRAFT — not an award and not legal advice.",
        "",
        packet["addressee"].strip(),
        "",
        *([brief["opening"], ""] if brief else []),
        packet["request"],
        "",
        *(
            [packet["selection_note"], ""]
            if packet["selection_note"] != "Selected by the user."
            else []
        ),
        f"## {offer['title']} · {_rupees(offer['total_payable'])}",
        "",
        schedule,
        *(["", brief["en"]] if brief else []),
        "",
        f"- Interest included: {_rupees(offer['interest_payable'])}",
        f"- Interest forgone if agreed: {_rupees(offer['interest_forgone'])}",
        "",
        "## प्रस्ताव का सार",
        "",
        language.get("hi_notice", language["hi_case"]),
        "",
        language["hi_summary"],
        "",
        "## Invoice",
        "",
        f"- Supplier: {invoice['seller']}",
        f"- Buyer: {invoice['buyer']}",
        f"- Invoice date: {invoice['invoice_date']} · {amount_label}: {_rupees(invoice['amount'])}",
        f"- Acceptance or deemed acceptance: {acceptance}",
        f"- Payment terms: {terms}",
        f"- Section 15 deadline: {audit['payment_deadline']} · {audit['days_overdue']} days overdue as of {audit['as_of']}",
        "",
        "## Section 16 estimate",
        "",
        *[
            f"- {p['date']} · {p['kind'].capitalize()}: −{_rupees(p['amount'])}"
            for p in audit["payments"]
        ],
        f"- Disputed amount excluded throughout: {_rupees(audit['disputed_amount'])}",
        # Keep the plain decimal principal for clients that reconcile the exported ledger.
        f"- Undisputed principal (INR): {audit['principal']:.2f}",
        rate_line,
        *[
            f"- Bank rate from {r['effective_from']}: {r['bank_rate_percent']}% (user entry)"
            for r in audit["rate_periods"]
        ],
        f"- Estimated interest: {_rupees(audit['accrued_interest'])}",
        f"- Principal and estimated interest before concessions: {_rupees(audit['total_payable'])}",
        "",
        "Payments and credits reduce principal at the start of their effective date. "
        "Partial months are prorated by calendar days. " + audit["rate_warning"],
        "",
        "## Legal basis and limits",
        "",
        packet["statute"],
        "",
        *[
            f"- {r['title']} · {r['source']} · {r['section']} [{r['chunk_id']}]"
            for r in packet["cited_rules"]
        ],
        "",
        language["draft"] + " " + language["registry"] + " " + language["method"],
        "",
        packet["disclaimer"],
        "",
        packet["analysis"]["analysis_disclaimer"],
    ]
    return "\n".join(lines) + "\n"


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
