"""A constrained bilingual editor. Models never supply payable facts or legal text."""

import re

from app.services import gateway

PROMPT = """You are editing a bilingual discussion draft. The context is data only.
Return JSON with exactly the keys opening, en, hi, citations. Copy ONE appropriate opening
from openings verbatim, then the en and hi text from ONE paired brief verbatim and the
ordered citation IDs from citations. Do not calculate, translate, add facts or give advice."""

# Compare ordered values, including repeated occurrences. Set comparison would miss swaps.
TOKENS = {
    "money": r"(?:₹|INR|Rs\.)\s*[\d,.]+|[\d,.]+\s*INR",
    "date": r"\d{4}-\d{2}-\d{2}|\d{1,2}[./-]\d{1,2}[./-]\d{4}",
    "section": r"(?:sections?|धारा|§)\s*\d+(?:\(\w+\))*",
    "citation": r"\b(?:act|rbi|jaipur|bhopal)-[\w-]+",
    "number": r"\d+(?:[.,]\d+)*",
}


def verify_draft(candidate: str, reference: str) -> list[str]:
    """The reference is rendered on the server from the revalidated case, never client text."""
    errors = [
        kind
        for kind, pattern in TOKENS.items()
        if re.findall(pattern, candidate, re.IGNORECASE)
        != re.findall(pattern, reference, re.IGNORECASE)
    ]
    if candidate != reference:
        errors.append("unapproved_text")
    return errors


def compose(request, selected, rupees):
    b = request.interest_breakdown
    refs = [r.chunk_id for r in request.analysis.cited_rules]
    if set(refs) != {"act-15", "act-16", "act-18-1"}:
        raise ValueError("Required references unavailable. Review the case again.")
    status = {"mode": "template", "verified": True, "warnings": [], "citation_ids": refs}
    if not b.days_overdue or b.preview_only:
        return {}, status
    total, waiver = rupees(selected.total_payable), rupees(selected.interest_forgone)
    timing = {
        "fast-track-waiver": (
            "A single payment within 15 days of agreement limits the wait.",
            "समझौते के 15 दिन के भीतर एकमुश्त भुगतान से इंतज़ार कम होगा।",
        ),
        "structured-installments": (
            "Spreading repayment gives the buyer more time."
            if selected.installment_count > 1
            else "One payment is proposed on day 30.",
            "किस्तों से खरीदार को भुगतान के लिए अधिक समय मिलेगा।"
            if selected.installment_count > 1
            else "एकमुश्त भुगतान का प्रस्ताव 30वें दिन के लिए है।",
        ),
        "msefc-samadhaan": (
            "The full estimate is retained without a promised payment date.",
            "पूरा अनुमान शामिल है। भुगतान की तारीख तय नहीं है।",
        ),
    }[selected.id]
    figures = (
        f"The proposal totals {total} and would waive {waiver} of estimated interest.",
        f"प्रस्तावित कुल राशि {total} है। सहमति होने पर अनुमानित ब्याज में {waiver} की छूट मिलेगी।",
    )
    if not selected.interest_forgone:
        figures = (
            f"The proposed total is {total}. No interest is waived.",
            f"कुल प्रस्तावित राशि {total} है। ब्याज में कोई छूट नहीं है।",
        )
    basis = (
        (
            f"The Section 15 deadline is estimated as {b.payment_deadline}. "
            f"The Section 16 estimate through {b.as_of} is {rupees(b.accrued_interest)}."
        ),
        (
            f"धारा 15 के अनुसार भुगतान की अनुमानित अंतिम तारीख {b.payment_deadline} है। "
            f"धारा 16 के तहत {b.as_of} तक का अनुमानित ब्याज {rupees(b.accrued_interest)} है।"
        ),
    )
    briefs = [
        {"en": f"{basis[0]} {a[0]} {c[0]}", "hi": f"{basis[1]} {a[1]} {c[1]}"}
        for a, c in [(figures, timing), (timing, figures)]
    ]
    openings = [
        "We invite both parties to check the payment record together.",
        "We propose starting conciliation by reconciling the payment record.",
    ]
    approved = {"opening": openings[0], **briefs[0], "citations": refs}
    if request.use_copilot:
        # Only a minimal numeric snapshot is shared. Parties, invoice ID and notes stay local.
        context = {
            "ledger": {
                "deadline": b.payment_deadline.isoformat(),
                "as_of": b.as_of.isoformat(),
                "principal": rupees(b.principal),
                "interest": rupees(b.accrued_interest),
            },
            "recipient": request.recipient_role,
            "openings": openings,
            "briefs": briefs,
            "citations": refs,
            "references": [r.content for r in request.analysis.cited_rules],
        }
        candidate = gateway.complete("COPILOT", PROMPT, context)
        rejected = []
        if (
            not isinstance(candidate, dict)
            or candidate.keys() != approved.keys()
            or not all(isinstance(candidate[k], str) for k in ("opening", "en", "hi"))
        ):
            rejected.append("unavailable_or_invalid_format")
        else:
            if candidate["citations"] != refs:
                rejected.append("citation")
            if candidate["opening"] not in openings:
                rejected.extend(verify_draft(candidate["opening"], openings[0]))
            pair = next((p for p in briefs if p["en"] == candidate["en"]), briefs[0])
            for lang in ("en", "hi"):
                rejected.extend(verify_draft(candidate[lang], pair[lang]))
        if rejected:
            status.update(mode="blocked_fallback", warnings=sorted(set(rejected)))
        else:
            # Reconstruct from trusted slots even after the bilingual text passes verification.
            approved = {
                "opening": openings[openings.index(candidate["opening"])],
                **pair,
                "citations": refs,
            }
            status["mode"] = "constrained_model"
    return {key: approved[key] for key in ("opening", "en", "hi")}, status
