"""Advisory text triage. This module never imports a financial service."""

import math
import re
from decimal import Decimal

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
UNITS = (
    r"(?:units?|items?|pieces?|cartons?|rolls?|bags?|boxes|box|packs?|bundles?|bales?|kg|litres?)"
)
PATTERNS = {
    "procedural_objection": (
        r"jurisdiction|time barred|limitation|क्षेत्राधिकार|दस्तावेज"
        r"|(?:नोटिस|समन).{0,32}(?:प्रक्रिया|तामील|सेवा).{0,15}(?:गलत|त्रुटि|नहीं|दोष)"
        r"|(?:invalid|improper|defective) (?:service|delivery) of (?:the )?notice"
    ),
    "quality_dispute": (
        r"defect|damaged|quality|corrosion|corroded|खराब|गुणवत्ता|टूटा"
        r"|(?:outside|beyond|exceeds?|out of) (?:the )?(?:agreed )?(?:tolerance|specification)"
    ),
    "short_supply": (
        rf"fewer|short supply|shortage|missing {UNITS}\b|\b{UNITS} (?:are |were |is |was )?missing\b"
        r"|कम मिल|मात्रा कम"
    ),
    "rate_mismatch": r"rate mismatch|overcharg|unit price|गलत दर|दर गलत|कीमत",
    "delay_tactic": (
        r"next (?:month|week)|more time|अगले|समय चाहिए"
        r"|\b(?:wait|hold off|defer)\b.{0,40}\b(?:receivables|funds|cash flow|remittance)\b"
        r"|\b(?:request|need|allow|grant|seek)\b.{0,20}\bextension (?:of|for) "
        r"\w+ (?:days?|weeks?|months?)\b"
    ),
}

# Only compare counts attached to the two sides of a delivery. Bare numbers
# can just as easily be dates, prices or document references.
HINDI_COUNTS = {
    word: i
    for i, word in enumerate(
        [
            "शून्य",
            "एक",
            "दो",
            "तीन",
            "चार",
            "पाँच",
            "छह",
            "सात",
            "आठ",
            "नौ",
            "दस",
            "ग्यारह",
            "बारह",
            "तेरह",
            "चौदह",
            "पंद्रह",
            "सोलह",
            "सत्रह",
            "अठारह",
            "उन्नीस",
            "बीस",
        ]
    )
}
COUNT = (
    rf"(?<![\w./-])(?<!\d,)(?P<count>\d{{1,8}}|{'|'.join(HINDI_COUNTS)})"
    rf"(?![\w\u0900-\u097f]|[.,/-]\d|\s+(?:per|rupees|inr)\b)(?:\s+(?P<unit>{UNITS})\b)?"
)
EXPECTED = (
    re.compile(
        r"(?:\b(?:ordered|requested|invoiced quantity|bill says)|(?:invoice|बिल|चालान) में)\s*[:=]?\s*"
        + COUNT
    ),
    re.compile(COUNT + r"\s+(?:on paper|ordered|in the (?:order|challan))\b"),
)
RECEIVED = (
    re.compile(r"\b(?:received|delivered)\s*[:=]?\s*(?:only )?" + COUNT),
    re.compile(
        COUNT
        + r"\s+(?:(?:arrived|received|delivered|at (?:the )?(?:warehouse|site))\b|(?:ही )?(?:आए|आये|मिले|मिली))"
    ),
)

PRICE = r"(?:₹|inr|rs\.?)?\s*(\d{1,10}(?:\.\d{1,2})?)(?!\d|[.,]\d)"
UNIT_PRICE_PAIRS = (
    re.compile(
        r"\b(?:po|quotation|contract) (?:says|shows|lists) "
        + PRICE
        + r" per \w+[, ]+(?:but )?(?:invoice|bill) (?:says|shows|lists) "
        + PRICE
    ),
    re.compile(
        r"\b(?:billed|charged|quoted) (?:at )?"
        + PRICE
        + r" per \w+ (?:instead of|rather than|vs|versus) "
        + PRICE
    ),
)

NEGATED = re.compile(
    r"\bno (?:quality issues?|defects?|objections?|shortages?|corrosion|missing \w+)\b"
    rf"|\bno {UNITS} (?:were |are )?missing\b|\b(?:nothing|none) (?:is |was )?missing\b"
    r"|कोई आपत्ति नहीं"
)
UNRELATED_EXTENSION = re.compile(
    r"\b(?:warranty|delivery|contract) extension\b|\bextension\b.{0,50}\b(?:warranty|delivery|contract)\b"
    r"|\b(?:do not|not asking for|don't need) (?:wait|more time|an extension)\b"
)

TOPIC = {
    "quality_dispute": "Section 2(b) written objection acceptance",
    "short_supply": "Section 17 short supply",
    "rate_mismatch": "Section 17 amount due",
    "delay_tactic": "Section 15 payment date",
    "procedural_objection": "Section 18(4) jurisdiction",
}


def _single_count(text: str, patterns) -> tuple[int, str] | None:
    for pattern in patterns:  # Prefer "received 8" to the adjacent "ordered 10 received".
        matches = list(pattern.finditer(text))
        if len(matches) > 1:
            return None
        if matches:
            match = matches[0]
            raw = match["count"]
            unit = (match["unit"] or "").replace("boxes", "box").removesuffix("s")
            return (int(raw) if raw.isdecimal() else HINDI_COUNTS[raw]), unit
    return None


def _short_delivery(text: str) -> bool | None:
    """True for a supported shortage, False for a blocked comparison, None for prose."""
    ordered = _single_count(text, EXPECTED)
    received = _single_count(text, RECEIVED)
    if ordered and received:
        if ordered[1] and received[1] and ordered[1] != received[1]:
            return False
        return ordered[0] > received[0]
    # Do not let a guess about ambiguous numbers override an inconclusive comparison.
    if re.search(r"\b(?:ordered|requested)\s*[:=]?\s*\d", text) and re.search(
        r"\b(?:received|delivered)\s*[:=]?\s*\d", text
    ):
        return False
    return None


def _price_label(text: str) -> str | None:
    # "कम" may qualify a price rather than a quantity.
    if re.search(r"(?:दाम|कीमत|दर) (?:कम|अधिक|ज्यादा|अलग|गलत)", text):
        return "other" if re.search(r"(?:कम|अधिक|ज्यादा|अलग|गलत) नहीं", text) else "rate_mismatch"
    for pattern in UNIT_PRICE_PAIRS:
        pair = pattern.search(text)
        if pair:
            return "rate_mismatch" if Decimal(pair[1]) != Decimal(pair[2]) else "other"
    return None


def classify(request: EvidenceRequest) -> dict:
    text = " ".join(request.text.casefold().split())
    model = weights() if enabled("ENABLE_TRIAGE_MODEL", True) else {}
    flags = []
    score = None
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
            flags.append("low_support")
            score = None
    if score is None:
        label = next((k for k, v in PATTERNS.items() if re.search(v, text)), "other")

    shortage = _short_delivery(text)
    if shortage:
        flags.append("quantity_difference")
        label, score = "short_supply", None
    elif NEGATED.search(text):
        label, score = "other", None
    elif price_label := _price_label(text):
        label, score = price_label, None
    elif shortage is False and label == "short_supply":
        # A full delivery can still have a separate defect.
        label = "quality_dispute" if re.search(PATTERNS["quality_dispute"], text) else "other"
        score = None
    elif label == "delay_tactic" and UNRELATED_EXTENSION.search(text):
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
