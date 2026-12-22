"""Advisory text triage. This module never imports a financial service."""

import math
import re

from app.schemas import EvidenceRequest
from app.services.models import enabled, features, weights
from app.services.rag import search

# Each evidence key maps to an explicit item, not an inference that it exists.
EVIDENCE = {
    "quality_dispute": ["inspection_report", "written_objection", "delivery_proof"],
    "short_supply": ["purchase_order", "signed_challan", "goods_receipt"],
    "rate_mismatch": ["purchase_order", "quotation", "invoice"],
    "delay_tactic": ["payment_ledger", "correspondence"],
    "procedural_objection": ["registration", "delivery_proof", "correspondence"],
    "other": ["invoice", "delivery_proof", "payment_ledger"],
}
PATTERNS = {
    "quality_dispute": r"defect|damaged|quality|खराब|गुणवत्ता|टूटा",
    "short_supply": r"fewer|short supply|shortage|missing (?:units|items)|कम मिल|मात्रा कम",
    "rate_mismatch": r"rate mismatch|overcharg|unit price|गलत दर|दर गलत|कीमत",
    "delay_tactic": r"next (?:month|week)|more time|अगले|समय चाहिए",
    "procedural_objection": r"jurisdiction|time barred|limitation|क्षेत्राधिकार|दस्तावेज",
}
TOPIC = {
    "quality_dispute": "Section 2(b) written objection acceptance",
    "short_supply": "Section 17 short supply",
    "rate_mismatch": "Section 17 amount due",
    "delay_tactic": "Section 15 payment date",
    "procedural_objection": "Section 18(4) jurisdiction",
}


def classify(request: EvidenceRequest) -> dict:
    text = request.text.casefold()
    model = weights() if enabled("ENABLE_TRIAGE_MODEL", True) else {}
    flags = []
    if model:
        x = features(text)
        logits = {
            name: bias + sum(v * coef[j] / 1000 for j, v in x.items())
            for name, bias, coef in zip(
                model["classes"], model["intercepts"], model["coefficients"]
            )
        }
        best = max(logits, key=logits.get)
        score = 1 / sum(math.exp(v - logits[best]) for v in logits.values())
        # A weak class prediction needs a supporting phrase before it gets a tag.
        label = best
        if score < 0.40:
            label = next((k for k, v in PATTERNS.items() if re.search(v, text)), "other")
            flags.append("low_support")
            score = None
    else:
        label = next((k for k, v in PATTERNS.items() if re.search(v, text)), "other")
        score = None
    ordered = re.search(
        r"\b(?:ordered|requested|invoiced quantity|bill says)\s*[:=]?\s*(\d{1,8})\b(?![.,/-]\d)",
        text,
    )
    received = re.search(r"\b(?:received|delivered)\s*[:=]?\s*(\d{1,8})\b(?![.,/-]\d)", text)
    if not received:
        received = re.search(
            r"(?<![\d.,/-])\b(\d{1,8})\s+(?:units? |pieces? )?(?:arrived|received|delivered)\b",
            text,
        )
    if ordered and received and int(ordered[1]) > int(received[1]):
        flags.append("quantity_difference")
        label, score = "short_supply", None
    elif re.search(r"no (?:quality issues?|defects?|objections?)\b|कोई आपत्ति नहीं", text):
        label, score = "other", None
    if label == "delay_tactic":
        flags.append("timing_request_only_no_intent_inferred")
    needed = list(EVIDENCE[label])
    if request.kind == "challan" and "signed_challan" not in needed:
        needed.append("signed_challan")
    return {
        "label": label,
        "kind": request.kind,
        "score": round(score, 3) if score else None,
        "method": "character logistic regression" if model and score else "rule or abstention",
        "advisory_only": True,
        "flags": flags,
        "missing_evidence": [e for e in needed if e not in request.available],
        "research": search(TOPIC.get(label, ""), 2),
    }
