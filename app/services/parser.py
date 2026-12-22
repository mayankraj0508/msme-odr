"""Extract labelled fields from a single INR invoice for payment review."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import unicodedata
from datetime import date
from pathlib import Path
from threading import Lock

from pydantic import ValidationError

from app.schemas import InvoiceData, Parties
from app.services.amounts import extract_amount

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


class ReaderBusyError(RuntimeError):
    """The memory-limited reader is already handling another invoice."""


def _read_pdf(pdf_bytes: bytes, *, vision=False) -> dict:
    """Bound native reader concurrency and execution time on a small instance."""
    try:
        if not _READER_LOCK.acquire(timeout=2):
            raise ReaderBusyError("The PDF reader is busy. Retry in a moment.")
        try:
            process = subprocess.run(
                [sys.executable, str(_READER), *(["--vision"] if vision else [])],
                input=pdf_bytes,
                env={k: v for k, v in os.environ.items() if k != "AI_API_KEY"},
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=12,
                check=True,
            )
        finally:
            _READER_LOCK.release()
        result = json.loads(process.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ValueError("Cannot read this PDF. Export a smaller, unlocked text PDF.") from exc
    if "error" in result:
        raise ValueError(result["error"])
    return result


def extract_pdf_text(pdf_bytes: bytes) -> str:
    return _read_pdf(pdf_bytes)["text"]


class ManualReviewRequired(ValueError):
    def __init__(self, document):
        self.document = document
        super().__init__(
            "Use manual entry and check the original. No reliable searchable PDF total."
        )


def parse_invoice_pdf(pdf_bytes: bytes, *, vision=False) -> InvoiceData:
    """Parse invoice bytes into InvoiceData."""
    result = _read_pdf(pdf_bytes, vision=vision)
    if result.get("unreadable"):
        raise ManualReviewRequired(result)
    try:
        invoice = parse_invoice_text(result["text"])
    except ValueError as exc:
        if vision and str(exc).startswith("No positive INR invoice amount found"):
            raise ManualReviewRequired(result) from exc
        if result["method"] != "text":
            raise ValueError(
                "OCR could not reliably read the invoice. Export a searchable PDF with a labelled INR total."
            ) from exc
        raise
    invoice.extraction_method = result["method"]
    invoice._document = result
    if result["method"] != "text":
        invoice.extraction_notes.append(
            "OCR was used. Check every digit, date and party against the original."
        )
    return invoice


def parse_invoice_text(text: str) -> InvoiceData:
    """Parse plain invoice text. Raises ValueError when there is no text to read."""
    cleaned = _normalize_text(text)
    if not cleaned:
        raise ValueError(
            "No extractable text found in the PDF. The file may be scanned or image-only. "
            "Run OCR first or export a PDF with selectable text."
        )

    if re.search(r"(?im)^currency *[:-]? *(?!INR\b|Rs\.?\b|₹|Rupees?\b)[A-Z]{3}\b", cleaned):
        raise ValueError("Only INR invoices are supported. Check the currency field.")
    if re.search(r"(?i)(?:\b(?:USD|EUR|GBP|JPY|AED)\b|[$€£¥]) *[0-9]", cleaned) and not re.search(
        r"(?i)₹|\b(?:INR|Rs)\b", cleaned
    ):
        raise ValueError("Only INR invoices are supported.")
    # Distinguish a monetary adjustment below a numbered invoice from a credit document.
    numbered = re.search(r"(?im)^(?:invoice|inv\.?) *(?:no\b|number\b|#)", cleaned)
    if numbered:
        cleaned = cleaned[: numbered.start()] + re.sub(
            r"(?im)^credit note *: *(?=(?:inr|rs\.?|₹)? *\d[0-9,.]* *$)",
            "Credit applied: ",
            cleaned[numbered.start() :],
        )
    if re.search(r"(?im)^(?:gst |tax )?credit note(?: *[:#].*| +(?:no\.?|number|#).*)?$", cleaned):
        raise ValueError(
            "This is a credit note. Upload the original invoice and enter the dated credit in Step 1."
        )
    amount, source, notes = extract_amount(cleaned)
    if re.search(
        r"(?i)\b(?:credit note|credit applied|advance paid|amount paid|payment received|total paid)\b",
        cleaned,
    ):
        notes.append(
            "Payment or credit mentioned. Use the original gross amount and enter each adjustment once."
        )
    parties = _parties(cleaned)
    if not parties.get("seller") or not parties.get("buyer"):
        notes.append("Confirm missing supplier or buyer names before drafting.")
    dates = _dates(cleaned, notes)
    try:
        return InvoiceData(
            **parties,
            extracted_roles=Parties(seller=parties.get("seller"), buyer=parties.get("buyer")),
            **dates,
            invoice_number=_invoice_number(cleaned),
            amount=amount,
            amount_source=source,
            extraction_notes=notes,
            has_written_agreement=bool(
                re.search(
                    r"(?i)\bwritten agreement\s*[:\-]?\s*(yes|true|available|present|executed|signed)\b",
                    cleaned,
                )
            ),
            raw_text_preview=cleaned[:_PREVIEW_CHARS],
        )
    except ValidationError as exc:
        raise ValueError("Check the invoice dates, names, number and INR amount.") from exc


def _normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = re.sub("[\u2010-\u2014\u2212]", "-", text)
    text = re.sub("[\u200b\ufeff\u00ad]", "", text)
    text = text.replace("|", "\n")
    text = re.sub(r"(?i)(?<=\d) +(?=dated? *:)", "\n", text)
    # Separate adjacent labelled fields in PDF rows without splitting tax labels.
    text = re.sub(
        r"(?i)(?<=[^\s]) +(?=(?:seller|supplier|buyer|customer|bill(?:ed)? to|"
        r"hsn(?:/sac)?|pin code|mobile|phone|invoice date|due date|grand total|"
        r"net payable|principal amount|invoice amount|invoice total) *:)",
        "\n",
        text,
    )
    text = re.sub(r"(?i)(?<=\d) +(?=(?:gstin|[ics]?gst|total) *:)", "\n", text)
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _invoice_number(text: str) -> str | None:
    # A transport reference is not the tax invoice number.
    text = re.sub(r"(?i)\be[- ]?way\s*bill\b", "transport reference", text)
    matches = re.findall(
        r"(?im)\b(?:invoice|inv\.?|bill) *(?:number\b|no\b\.?|#) *(?:[:#-] *)?"
        r"(?:\n)?([\w][\w./-]{0,99})",
        text,
    )
    values = {v for v in matches if v.lower() not in {"date", "dated", "invoice", "due", "n/a"}}
    if len(values) > 1:
        raise ValueError("Multiple invoice numbers found. Upload one invoice at a time.")
    return next(iter(values), None)


_SELLER = r"seller|supplier|vendor|billed by|bill from|sold by|supplied by|from|invoiced by"
_BUYER = r"buyer|customer|bill(?:ed)? to|sold to|recipient|purchaser|consignee|receiver"
_PARTY = re.compile(
    rf"^(?:(?:name|details) of (?:the )?)?(?P<role>{_SELLER}|{_BUYER})\b"
    r"(?:'s)?(?: name(?: and address)?| details)?(?: \((?:bill(?:ed)? to|msme|supplier|buyer)\))? *(?:[:-] *)?(?P<name>.*)$",
    re.IGNORECASE,
)
_GSTIN = re.compile(r"\b\d{2}[A-Z]{5}\d{4}[A-Z][0-9A-Z]Z[0-9A-Z]\b")
_METADATA = re.compile(
    r"(?i)\b(?:gstin|gst no|address|udyam|pan|email|e-mail|phone|mobile|invoice|state code|"
    r"pin code|contact|tax invoice|due date|date|total|hsn|sac)\b"
)


def _parties(text: str) -> dict:
    """Attribute IDs only within labelled party sections. Keep unassigned hints separate."""
    result = {}
    role = None
    gstin_pending = False
    hints = {}
    awaiting_name = False
    conflicts = set()
    lines = text.splitlines()
    for index, line in enumerate(lines):
        # Delivery and billing recipients can be different businesses.
        if re.match(r"(?i)^(?:ship(?:ped)? to|consignee(?! *\(bill(?:ed)? to\)))\b", line):
            role = None
            awaiting_name = gstin_pending = False
            continue
        party = _PARTY.match(line)
        if awaiting_name and party:
            if not party["name"]:
                # Two column headers followed by unlabelled values are ambiguous.
                role = None
                awaiting_name = gstin_pending = False
                continue
            if ":" not in line and not re.search(r"\s-\s", line) and not _METADATA.search(line):
                # "Bill To:\nSupplier Logistics Ltd" is one field, not a new supplier.
                party = None
        if party:
            role = "seller" if re.fullmatch(_SELLER, party["role"], re.IGNORECASE) else "buyer"
            name = party["name"]
            awaiting_name = not name
        elif awaiting_name:
            name = re.sub(r"(?i)^name *[:-] *", "", line)
            awaiting_name = False
        else:
            name = ""
        if name:
            if (
                index + 1 < len(lines)
                and re.fullmatch(
                    r"(?i)(?:[\w&.]+ ){0,3}(?:pvt\.? ltd\.?|private limited|llp|limited|industries|works)",
                    lines[index + 1],
                )
                and not _PARTY.match(lines[index + 1])
            ):
                name += " " + lines[index + 1]
            name = _METADATA.split(name, 1)[0].strip(" :-,")
            name = re.sub(r"[\x00-\x1f<>\[\]{}*\x60]", "", name).strip()
            if (
                name
                and len(name) <= 200
                and any(c.isalpha() for c in name)
                and not _GSTIN.fullmatch(name.upper())
            ):
                existing = result.setdefault(role, name)
                if existing.casefold() != name.casefold():
                    conflicts.add(role)
        # Keep malformed labelled candidates visible without claiming registration.
        candidate = re.search(r"(?i)\bgstin(?:/uin)?\s*[:\-]?\s*([A-Z0-9]{10,20})\b", line)
        if candidate and role:
            result.setdefault(f"{role}_gstin", candidate[1].upper())
        for gstin in _GSTIN.findall(line.upper()):
            hints[gstin] = None
            if role and (gstin_pending or re.search(r"(?i)\bgst(?:in| no)", line)):
                result.setdefault(f"{role}_gstin", gstin)
        gstin_pending = bool(re.search(r"(?i)\bgst(?:in| no)(?:/uin)? *[:\-]?$", line))
    for key in conflicts:
        result.pop(key, None)
        result.pop(f"{key}_gstin", None)
    result["gstin_hints"] = list(hints)[:20]
    udyam = re.search(r"\bUDYAM[\s-]+([A-Z]{2})[\s-]+(\d{2})[\s-]+(\d{7})\b", text.upper())
    if udyam:
        result["udyam_number"] = "UDYAM-" + "-".join(udyam.groups())
    else:
        raw = re.search(r"\bUDYAM-[A-Z0-9-]{4,30}\b", text.upper())
        if raw:
            result["udyam_number"] = raw[0]
    return result


_DATE_LABEL = re.compile(
    r"\b(?:(?P<acceptance_date>(?:deemed[ -]+)?acceptance date|date of (?:deemed[ -]+)?acceptance|"
    r"(?:deemed[ -]+)?acceptance|accepted on)|"
    r"(?P<due_date>(?:payment )?due date|payment due(?: on)?|pay by|due on)|"
    r"(?P<invoice_date>invoice dated?|inv\.? date|bill date|date of invoice|^dated?))"
    r"\b *[:\-]? *",
    re.IGNORECASE | re.MULTILINE,
)
_DATE = re.compile(
    r"(?:(\d{4})-(\d{1,2})-(\d{1,2})|"
    r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})|"
    r"(\d{1,2})(?:st|nd|rd|th)?[ ./-]+([a-z]{3,9})[ ,.\/-]+(\d{4})|"
    r"([a-z]{3,9})[ ./-]+(\d{1,2})(?:st|nd|rd|th)?[ ,.\/-]+(\d{4}))\b",
    re.IGNORECASE,
)


def _parse_date(value: str) -> date | None:
    match = _DATE.match(value)
    if not match:
        return None
    if match[1]:
        year, month, day = match[1], int(match[2]), match[3]
    elif match[4]:
        day, month, year = match[4], int(match[5]), match[6]
    else:
        day, year = match[7] or match[11], match[9] or match[12]
        month = _MONTHS.get((match[8] or match[10]).lower(), 0)
    try:
        return date(int(year), month, int(day)) if 2006 <= int(year) <= 9998 else None
    except ValueError:
        return None


def _dates(text: str, notes: list[str]) -> dict[str, date]:
    text = re.sub(
        r"(?i)\b(invoice|due|deemed|acceptance|date of)\n(?=date\b|acceptance\b|deemed\b)",
        r"\1 ",
        text,
    )
    result = {}
    invalid = set()
    ambiguous = set()
    for match in _DATE_LABEL.finditer(text):
        field = match.lastgroup
        raw = text[match.end() : match.end() + 40].strip().replace("\n", " ")
        parsed = _parse_date(raw)
        if parsed is None:
            if raw and raw[0].isdigit():
                invalid.add(field)
            continue
        if field in result and result[field] != parsed:
            ambiguous.add(field)
        result[field] = parsed
    for field in sorted(ambiguous):
        result.pop(field)
        notes.append(
            f"Conflicting {field.replace('_', ' ')} values. Confirm the correct date before use."
        )
    for field in sorted(invalid - result.keys()):
        notes.append(f"Check the unreadable {field.replace('_', ' ')} in the PDF.")
    return result
