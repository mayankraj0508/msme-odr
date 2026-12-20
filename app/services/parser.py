"""Extract structured invoice fields from a text PDF.

PyMuPDF reads the embedded text. A scanned or otherwise empty PDF raises
ValueError and names the OCR fallback hook. This module does not run OCR.
"""

from __future__ import annotations

import re
from datetime import date

import pymupdf

from app.schemas import InvoiceData

_PREVIEW_CHARS = 500

_MONTHS = {
    "jan": 1,
    "january": 1,
    "feb": 2,
    "february": 2,
    "mar": 3,
    "march": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "jun": 6,
    "june": 6,
    "jul": 7,
    "july": 7,
    "aug": 8,
    "august": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
}

_AMOUNT_LABELS = (
    r"Invoice\s+Amount",
    r"Amount\s+Payable",
    r"Grand\s+Total",
    r"Total\s+Amount",
    r"Amount\s+Due",
    r"Net\s+Payable",
    r"Balance\s+Due",
    r"Total",
    r"Amount",
)

_NOT_STATED = "Not stated on invoice"


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Return the text of every page. Raises ValueError if the file is not a readable PDF."""
    if not pdf_bytes:
        raise ValueError("Uploaded file is empty.")
    try:
        document = pymupdf.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise ValueError(f"Could not read the PDF ({exc}).") from exc
    try:
        pages = [(page.get_text("text") or "") for page in document]
    finally:
        document.close()
    return _normalize_text("\n".join(pages))


def parse_invoice_pdf(pdf_bytes: bytes) -> InvoiceData:
    """Parse invoice bytes into InvoiceData."""
    return parse_invoice_text(extract_pdf_text(pdf_bytes))


def parse_invoice_text(text: str) -> InvoiceData:
    """Parse plain invoice text. Raises ValueError when there is no text to read."""
    cleaned = _normalize_text(text)
    if not cleaned:
        raise ValueError(
            "No extractable text found in the PDF. The file may be scanned or image-only. "
            "OCR fallback hook: render each page to an image, run an OCR engine such as "
            "Tesseract, and pass the recognized text back through parse_invoice_text."
        )

    seller = _labeled_value(cleaned, r"Seller|Supplier|Billed\s+By") or _NOT_STATED
    buyer = _labeled_value(cleaned, r"Buyer|Customer|Bill\s+To|Billed\s+To") or _NOT_STATED
    invoice_number = _invoice_number(cleaned)
    invoice_date = _labeled_date(cleaned, r"Invoice\s+Date|Bill\s+Date|Date\s+of\s+Invoice")
    due_date = _labeled_date(cleaned, r"Due\s+Date|Payment\s+Due|Pay\s+By")
    amount = _amount(cleaned)
    if amount is None:
        raise ValueError(
            "Could not find an invoice amount. Include a line such as "
            "'Invoice Amount: Rs. 2,50,000'."
        )
    if amount <= 0:
        raise ValueError("Invoice amount must be a positive number.")

    return InvoiceData(
        seller=seller,
        buyer=buyer,
        invoice_number=invoice_number,
        invoice_date=invoice_date,
        due_date=due_date,
        amount=amount,
        currency=_currency(cleaned),
        has_written_agreement=_has_written_agreement(cleaned),
        raw_text_preview=_preview(cleaned),
    )


def _normalize_text(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\u2011", "-").replace("\u2013", "-")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line).strip()


def _labeled_value(text: str, labels: str) -> str | None:
    match = re.search(rf"(?im)^(?:{labels})\s*[:\-]\s*(.+?)\s*$", text)
    if not match:
        return None
    value = match.group(1).strip(" .")
    return value or None


def _invoice_number(text: str) -> str | None:
    match = re.search(
        r"(?im)^(?:Invoice\s*(?:Number|No\.?|#)|Inv\.?\s*No\.?)\s*[:\-]\s*([A-Za-z0-9][A-Za-z0-9/\-]*)",
        text,
    )
    return match.group(1).strip() if match else None


def _labeled_date(text: str, labels: str) -> date | None:
    match = re.search(rf"(?im)^(?:{labels})\s*[:\-]\s*([^\n]+?)\s*$", text)
    if not match:
        return None
    return _parse_date(match.group(1))


def _parse_date(raw: str) -> date | None:
    value = raw.strip().strip(".,;")
    value = re.split(r"\s{2,}|\s+\||\s+-\s+", value, maxsplit=1)[0].strip()

    iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value)
    if iso:
        return _safe_date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))

    numeric = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", value)
    if numeric:
        first, second, year = int(numeric.group(1)), int(numeric.group(2)), int(numeric.group(3))
        # Indian invoices are day-month-year. If the first number cannot be a day, swap.
        if first > 12:
            day, month = first, second
        elif second > 12:
            day, month = first, second
        else:
            day, month = first, second
        return _safe_date(year, month, day)

    named = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]+)\s+(\d{4})", value)
    if named:
        month = _MONTHS.get(named.group(2).lower())
        if month is None:
            return None
        return _safe_date(int(named.group(3)), month, int(named.group(1)))

    named_us = re.fullmatch(r"([A-Za-z]+)\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})", value)
    if named_us:
        month = _MONTHS.get(named_us.group(1).lower())
        if month is None:
            return None
        return _safe_date(int(named_us.group(3)), month, int(named_us.group(2)))
    return None


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _parse_amount(raw: str) -> float:
    cleaned = raw.strip().replace(",", "")
    return float(cleaned)


def _amount(text: str) -> float | None:
    number = r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
    money = rf"(?:₹|Rs\.?|INR)?\s*{number}"
    for label in _AMOUNT_LABELS:
        match = re.search(rf"(?im)^[ \t]*{label}\s*[:\-]\s*{money}\b", text)
        if match:
            return _parse_amount(match.group(1))

    found: list[float] = []
    for match in re.finditer(rf"(?i)(?:₹|Rs\.?|INR)\s*{number}", text):
        try:
            found.append(_parse_amount(match.group(1)))
        except ValueError:
            continue
    positive = [value for value in found if value > 0]
    return max(positive) if positive else None


def _currency(text: str) -> str:
    if re.search(r"\bUSD\b|US\$|\$", text) and not re.search(r"(?i)₹|Rs\.?|\bINR\b", text):
        return "USD"
    return "INR"


def _has_written_agreement(text: str) -> bool:
    explicit_no = re.search(
        r"(?i)\bwritten\s+agreement\b\s*[:\-]\s*(no|false|none|n/?a|not\s+available|absent)\b",
        text,
    )
    if explicit_no:
        return False
    explicit_yes = re.search(
        r"(?i)\bwritten\s+agreement\b\s*[:\-]\s*(yes|true|available|present|executed|signed)\b",
        text,
    )
    if explicit_yes:
        return True
    if re.search(r"(?i)\b(as per|pursuant to|under)\s+(the\s+)?(written\s+)?agreement\b", text):
        return True
    if re.search(r"(?i)\b(agreement|contract)\s+dated\b", text):
        return True
    return False


def _preview(text: str) -> str:
    if len(text) <= _PREVIEW_CHARS:
        return text
    return text[:_PREVIEW_CHARS].rstrip() + "..."
