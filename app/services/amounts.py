"""Pick an INR principal from labelled rows, never by largest number."""

import re
from decimal import Decimal

# Earlier groups outrank later ones. The last equally specific total wins.
_LABELS = (
    ("principal amount", "outstanding amount", "balance due", "amount due"),
    (
        "net payable",
        "payable amount",
        "net payable amount",
        "net invoice amount",
        "net amount payable",
        "total payable",
        "amount payable",
        "total amount payable",
        "balance payable",
        "net due",
        "net amount due",
        "outstanding balance",
        "total due",
        "amount outstanding",
    ),
    (
        "grand total",
        "grand total amount",
        "gross invoice amount",
        "invoice total",
        "total invoice value",
        "invoice amount",
        "total invoice amount",
    ),
    ("total amount", "net amount", "invoice value", "total"),
    ("amount",),
)
_PRIORITY = {label: i for i, group in enumerate(_LABELS) for label in group}
NET_LABELS = {
    "outstanding amount",
    "balance due",
    "amount due",
    "net amount",
    *_LABELS[1],
}
_SETTLED = re.compile(
    r"(?im)^(?:(?:payment |invoice )?status\s*[:=-]\s*)?"
    r"(?:paid in full|fully (?:paid|settled)|paid|settled)[. ]*$"
)
_PAID_ROW = re.compile(
    r"(?im)^(?:amount paid|total paid|payment received|advance paid|credit applied|credit note applied)\s*[:=-]?\s*(.+)$"
)
_NO_BALANCE = (
    "No positive INR invoice amount remains. The payable amount is zero or settled. "
    "Check the payment record before claiming."
)
_START_WORDS = {label.split()[0] for label in _PRIORITY}
_LABEL = re.compile(
    r"^(?P<label>" + "|".join(sorted(_PRIORITY, key=len, reverse=True)) + r")\b",
    re.IGNORECASE,
)
_CURRENCY = r"(?:₹|INR|Rs\.?|Rupees?)"
# Match the entire monetary field. A bad decimal or grouping must not yield a prefix.
_NUMBER = r"(?:[0-9]{1,13}|[0-9]{1,3}(?:,[0-9]{3}){1,4}|[0-9]{1,2}(?:,[0-9]{2}){1,5},[0-9]{3})"
_VALUE = re.compile(
    rf"(?P<prefix>{_CURRENCY})? *(?:₹|·)? *(?P<value>{_NUMBER}(?:\.[0-9]{{1,2}})?)"
    rf" *(?P<suffix>{_CURRENCY})? *(?:/-|only)?",
    re.IGNORECASE,
)
_NON_TOTAL = re.compile(
    r"\b(?:[icsu]?gst(?:in)?|utgst|tax(?:able)?|cess|tds|hsn|sac|pin(?:code)?|phone|mobile|"
    r"tel|fax|account|qty|quantity|rate|discount|subtotal|sub total|round off|advance)\b|%",
    re.IGNORECASE,
)


def _money(field: str, *, require_currency: bool) -> Decimal | None:
    field = re.sub(r"(?<=\d) *([,.]) *(?=\d)", r"\1", field)
    match = _VALUE.fullmatch(field)
    if not match or (require_currency and not (match["prefix"] or match["suffix"])):
        return None
    amount = Decimal(match["value"].replace(",", ""))
    return amount if amount < 10**13 else None


def _labelled(lines: list[str], index: int) -> tuple[str, Decimal, int] | None:
    # Keep each lookahead bounded. Supports separate label, currency and amount cells.
    row = lines[index]
    if row.split(" ", 1)[0].lower().rstrip(":") not in _START_WORDS and not _LABEL.match(row):
        return None
    for tail in range(index, min(index + 6, len(lines))):
        if tail > index:
            row += " " + lines[tail]
        match = _LABEL.match(row)
        if not match:
            if row.lower() in _START_WORDS:
                continue
            break
        label = match["label"].lower()
        rest = row[match.end() :].strip()
        rest = re.sub(r"(?i)^\((?:in )?(?:inr|rs\.?|₹)\) *", "", rest)
        # A colon followed by a negative value isn't a positive charge.
        rest = re.sub(r"^(?::-(?= )|[:=]|- ) *", "", rest)
        if label in NET_LABELS:
            if re.search(r"(?i)\((?:paid(?: in full)?|fully paid|settled)\)$", rest):
                raise ValueError(_NO_BALANCE)
            if re.fullmatch(rf"(?i)(?:{_CURRENCY} *)?(?:nil|zero|paid|settled)(?: only)?", rest):
                raise ValueError(_NO_BALANCE)
            if re.fullmatch(rf"(?i)(?:{_CURRENCY} *)?-\s*(?:{_CURRENCY} *)?[\d,.]+", rest):
                raise ValueError(
                    "Negative payable amount. Verify the credit or balance before claiming."
                )
        # Some exports put a quantity and a currency-labelled total on one row.
        rest = re.sub(r"(?i)^\d+(?:\.\d+)? (?:pcs|nos|units|kg)\.? +", "", rest)
        if tail + 1 < len(lines) and re.match(r"^[,.][0-9]", lines[tail + 1]):
            continue
        amount = _money(rest, require_currency=False)
        if amount is not None:
            return label, amount, tail
        if len(row) > 150:
            break
    return None


_ADJUSTMENT = re.compile(
    r"(?i)\b(?:line item|unit price|item total|line total|credit note|advance paid|amount paid|"
    r"credit applied|payment received|total paid|total credit|total discount)\b"
)


def extract_amount(text: str) -> tuple[float, str, list[str]]:
    """Return rupees, source label and any review warnings."""
    if _SETTLED.search(text):
        raise ValueError(_NO_BALANCE)
    lines = text.splitlines()
    candidates = []
    consumed = -1
    tax_table = False
    for index, line in enumerate(lines):
        if index <= consumed:
            continue
        if re.search(r"(?i)\btaxable value\b", line):
            # HSN summaries often repeat a bare "Total" after the invoice total.
            tax_table = bool(candidates) and any(
                re.search(r"(?i)\b(?:hsn|sac)\b", cell)
                for cell in lines[max(0, index - 2) : index + 1]
            )
        previous = lines[index - 1] if index else ""
        if _ADJUSTMENT.search(line):
            continue
        labelled = _labelled(lines, index)
        if labelled:
            label, amount, consumed = labelled
            if label == "amount" and line.lower() == "amount" and _NON_TOTAL.search(previous):
                continue
            if label in {"amount", "total", "total amount"} and (
                tax_table
                or _ADJUSTMENT.search(previous)
                and not re.search(r"\d", previous)
                or re.fullmatch(
                    r"(?i)(?:[icsu]?gst|tax(?:able)?|cess|sub|tds)(?: *@? *\d+(?:\.\d+)?%)? *:?",
                    previous,
                )
            ):
                continue
            priority = _PRIORITY[label]
        else:
            # A bare currency cell may be the value of a tax row or identifier.
            if _ADJUSTMENT.search(previous):
                continue
            if tax_table or _NON_TOTAL.search(line) or _NON_TOTAL.search(previous):
                continue
            if re.fullmatch(_CURRENCY, line, re.IGNORECASE) and index + 1 < len(lines):
                line += " " + lines[index + 1]
            amount = _money(line, require_currency=True)
            if amount is None:
                continue
            label = "standalone INR amount"
            priority = len(_LABELS)
        if amount > 0:
            candidates.append((priority, -index, label, amount))
        elif label in NET_LABELS or label == "principal amount" or label in _LABELS[2]:
            raise ValueError(_NO_BALANCE)
    if not candidates:
        raise ValueError(
            "No positive INR invoice amount found. Use a labelled total such as "
            "'Grand Total: INR 2,50,000.00' in a text PDF. Check commas and decimal places. For scans run OCR and upload a searchable PDF."
        )
    priority, _, label, amount = min(candidates)
    if label not in NET_LABELS and any(
        (_money(row, require_currency=False) or 0) >= amount for row in _PAID_ROW.findall(text)
    ):
        raise ValueError(_NO_BALANCE)
    notes = []
    if label in NET_LABELS:
        notes.append(
            "A net balance was extracted. Using it throughout may understate earlier interest. "
            "Check the gross invoice amount and dated adjustments."
        )
    if priority >= len(_LABELS) - 1:
        notes.append("Only a generic amount was found. Confirm the principal before continuing.")
    if any(other != amount for _, _, _, other in candidates):
        notes.append(
            "Several amounts were found. Verify the selected total and any prior payments."
        )
    return float(amount), label, notes
