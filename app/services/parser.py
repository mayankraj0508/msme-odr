"""Extract labelled fields from a single fully unpaid INR invoice."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path
from threading import Lock

from pydantic import ValidationError

from app.schemas import InvoiceData

_READER = Path(__file__).with_name("pdf_text.py")
_READER_LOCK = Lock()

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


class ReaderBusyError(RuntimeError):
    """The memory-limited reader is already handling another invoice."""


def extract_pdf_text(pdf_bytes: bytes) -> str:
    """Bound native reader concurrency and execution time on a small instance."""
    try:
        if not _READER_LOCK.acquire(timeout=2):
            raise ReaderBusyError("The PDF reader is busy. Retry in a moment.")
        try:
            process = subprocess.run(
                [sys.executable, str(_READER)],
                input=pdf_bytes,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=12,
                check=True,
            )
        finally:
            _READER_LOCK.release()
        result = json.loads(process.stdout)
    except (subprocess.SubprocessError, ValueError) as exc:
        raise ValueError("Cannot read this PDF. Export a smaller, unlocked text PDF.") from exc
    if "error" in result:
        raise ValueError(result["error"])
    return result["text"]


def parse_invoice_pdf(pdf_bytes: bytes) -> InvoiceData:
    """Parse invoice bytes into InvoiceData."""
    return parse_invoice_text(extract_pdf_text(pdf_bytes))


def parse_invoice_text(text: str) -> InvoiceData:
    """Parse plain invoice text. Raises ValueError when there is no text to read."""
    cleaned = _normalize_text(text)
    if not cleaned:
        raise ValueError(
            "No extractable text found in the PDF. The file may be scanned or image-only. "
            "Run OCR first or export a PDF with selectable text."
        )

    seller = _labeled_value(cleaned, r"Seller|Supplier|Billed\s+By")
    buyer = _labeled_value(cleaned, r"Buyer|Customer|Bill\s+To|Billed\s+To")
    invoice_number = _invoice_number(cleaned)
    invoice_date = _labeled_date(cleaned, r"Invoice\s+Date|Bill\s+Date|Date\s+of\s+Invoice")
    acceptance_date = _labeled_date(
        cleaned, r"Acceptance Date|Deemed Acceptance Date|Date of Acceptance"
    )
    due_date = _labeled_date(cleaned, r"Due\s+Date|Payment\s+Due|Pay\s+By")
    amount = _amount(cleaned)
    if amount is None:
        raise ValueError(
            "Could not find an invoice amount. Include a line such as "
            "'Invoice Amount: Rs. 2,50,000'."
        )
    if amount <= 0:
        raise ValueError("Invoice amount must be a positive number.")

    if not seller or not buyer:
        raise ValueError("Include labelled supplier and buyer names on separate lines.")
    if re.search(r"(?i)\b(?:USD|EUR|GBP|JPY|AED)\b|[$€£¥]", cleaned):
        raise ValueError("Only INR invoices are supported.")
    currency = _labeled_value(cleaned, "Currency")
    if currency and currency.upper() not in {"INR", "RS", "₹", "RUPEES"}:
        raise ValueError("Only INR invoices are supported.")
    try:
        return InvoiceData(
            seller=seller,
            buyer=buyer,
            invoice_number=invoice_number,
            invoice_date=invoice_date,
            due_date=due_date,
            acceptance_date=acceptance_date,
            amount=amount,
            has_written_agreement=_has_written_agreement(cleaned),
            raw_text_preview=_preview(cleaned),
        )
    except ValidationError as exc:
        raise ValueError("Check the invoice dates, names, number and INR amount.") from exc


def _normalize_text(text: str) -> str:
    text = text.replace("\u00a0", " ").replace("\u2011", "-").replace("\u2013", "-")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.split("\n")]
    return "\n".join(line for line in lines if line).strip()


def _labeled_value(text: str, labels: str) -> str | None:
    match = re.search(rf"(?im)^(?:{labels}) *[:\-] *(.+?)\s*$", text)
    if not match:
        return None
    value = match.group(1).strip(" .")
    return value or None


def _invoice_number(text: str) -> str | None:
    matches = re.findall(
        r"(?im)^(?:Invoice\s*(?:Number|No\.?|#)|Inv\.?\s*No\.?) *[:\-] *([A-Za-z0-9][A-Za-z0-9._/\-]*)",
        text,
    )
    if len(set(matches)) > 1:
        raise ValueError("Multiple invoice numbers found. Upload one invoice at a time.")
    return matches[0] if matches else None


def _labeled_date(text: str, labels: str) -> date | None:
    values = re.findall(rf"(?im)^(?:{labels}) *[:-] *(.*)$", text)
    if not values:
        return None
    if len(set(values)) > 1:
        raise ValueError("Conflicting dates. Check the invoice and payment dates.")
    parsed = _parse_date(values[0])
    if parsed is None:
        raise ValueError("Invalid invoice, acceptance or due date. Use YYYY-MM-DD or DD/MM/YYYY.")
    return parsed


def _parse_date(raw: str) -> date | None:
    value = raw.strip().strip(".,;")
    value = re.split(r"\s{2,}|\s+\||\s+-\s+", value, maxsplit=1)[0].strip()

    iso = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", value)
    if iso:
        return _safe_date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))

    numeric = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", value)
    if numeric:
        first, second, year = int(numeric.group(1)), int(numeric.group(2)), int(numeric.group(3))
        return _safe_date(year, second, first)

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


def _amount(text: str) -> float | None:
    # Never guess a principal from unrelated line items or a partial numeric match.
    number = r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,2}(?:,[0-9]{2})+,[0-9]{3})"
    money = rf"(?:₹|Rs\.?|INR)? *({number}(?:\.[0-9]{{1,2}})?)(?: */-)?"
    amounts = set()
    for label in _AMOUNT_LABELS:
        for match in re.finditer(rf"(?im)^{label} *(?::| - ) *(.+)$", text):
            value = re.fullmatch(money, match.group(1), re.IGNORECASE)
            if not value:
                raise ValueError("Check the labelled INR total. Use up to two decimal places.")
            amounts.add(float(value.group(1).replace(",", "")))
    if len(amounts) > 1:
        raise ValueError("Conflicting totals. Use one fully unpaid invoice with a clear INR total.")
    return next(iter(amounts), None)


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
    return bool(explicit_yes)


def _preview(text: str) -> str:
    if len(text) <= _PREVIEW_CHARS:
        return text
    return text[:_PREVIEW_CHARS].rstrip() + "..."
