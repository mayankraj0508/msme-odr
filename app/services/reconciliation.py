"""Compare transcribed records to a verified case without changing any case fields."""

import csv
from collections import Counter, defaultdict
from decimal import Decimal
from io import StringIO

from pydantic import ValidationError

from app.schemas import (
    CaseInput,
    Challan,
    Finding,
    LedgerEntry,
    PurchaseOrder,
    ReconciliationResult,
    SupportingDocuments,
    SupportingRecord,
)
from app.services.identifiers import gstin_status


def parse_records(text: str) -> list[dict]:
    """Parse a bounded UTF-8 CSV, preserving references and exact decimal values."""
    models = {
        "po": PurchaseOrder,
        "challan": Challan,
        "payment": LedgerEntry,
        "credit": LedgerEntry,
    }
    headers = {
        "type",
        "reference",
        "invoice_number",
        "po_reference",
        "date",
        "quantity",
        "amount",
        "seller_gstin",
        "buyer_gstin",
    }
    reader = csv.reader(StringIO(text.lstrip("\ufeff")), skipinitialspace=True, strict=True)
    rows = []
    try:
        names = [s.strip().lower() for s in next(reader, [])]
        if len(set(names)) != len(names) or not {"type", "reference"} <= set(names) <= headers:
            raise ValueError(
                "Check the CSV header against the template. Use type and reference once each."
            )
        for values in reader:
            if not values:
                continue
            if len(rows) >= 97 or len(values) != len(names):
                raise ValueError(f"Check the column count or row limit at line {reader.line_num}.")
            row = {key: value.strip() for key, value in zip(names, values) if value.strip()}
            tag = row.pop("type", "").lower()
            if tag not in models or not row:
                raise ValueError(
                    f"Use po, challan, payment or credit with record details at line {reader.line_num}."
                )
            try:
                record = models[tag].model_validate(row)
            except ValidationError as exc:
                key = exc.errors()[0]["loc"][0]
                raise ValueError(
                    f"Check {key} on CSV line {reader.line_num}. Use YYYY-MM-DD and plain positive numbers."
                ) from exc
            rows.append(
                {
                    "type": tag,
                    **record.model_dump(
                        mode="json", exclude_none=True, exclude={"kind", "uncertain"}
                    ),
                }
            )
    except csv.Error as exc:
        raise ValueError("Check the CSV quotes and delimiters.") from exc
    kinds = Counter(row["type"] for row in rows)
    if (
        not rows
        or kinds["po"] > 1
        or kinds["challan"] > 48
        or kinds["payment"] + kinds["credit"] > 48
    ):
        raise ValueError(
            "Supply records for one invoice, up to one PO, 48 challans and 48 ledger entries."
        )
    return rows


def _ref(value):
    # Preserve punctuation and leading zeroes. Reference reuse is only a review signal.
    return " ".join(value.split()).casefold() if value else ""


def _dated_totals(entries):
    totals = defaultdict(Decimal)
    for row in entries:
        totals[row.kind, row.date] += Decimal(str(row.amount))
    return totals


class _Review:
    """One request's working data. No values are written back to either document set."""

    def __init__(self, case: CaseInput, documents: SupportingDocuments):
        self.invoice = case.extracted_data
        self.ledger = case.interest_breakdown
        self.docs = documents
        self.gross = (
            Decimal(str(self.ledger.invoice_amount))
            if self.ledger.amount_basis == "gross"
            else None
        )
        self.findings: list[Finding] = []
        self.missing: list[str] = []
        self.compared: list[str] = []
        self.seen: dict[str, str] = {}
        self.identifiers = {
            k: getattr(self.invoice, k)
            for k in ("seller_gstin", "buyer_gstin")
            if getattr(self.invoice, k)
        }

    def flag(self, code, field, expected, observed, prompt):
        self.findings.append(
            Finding(
                code=code,
                field=field,
                expected=str(expected),
                observed=str(observed),
                prompt=prompt,
            )
        )

    def compare(self, code, field, expected, observed, prompt):
        if expected is None or observed is None:
            return
        self.compared.append(field)
        if expected != observed:
            self.flag(code, field, expected, observed, prompt)

    def record(self, row: SupportingRecord, path: str) -> bool:
        ledger = self.ledger
        usable = True
        for key in ("reference", "date"):
            if not getattr(row, key):
                self.missing.append(f"{path}.{key}")
        if row.uncertain:
            self.flag(
                "uncertain_input",
                path,
                "checked transcription",
                "uncertain",
                "Verify the original before relying on this record.",
            )
        if row.reference:
            key = _ref(row.reference)
            if key in self.seen:
                self.flag(
                    "duplicate_reference",
                    path + ".reference",
                    "unique reference",
                    row.reference,
                    f"Also used by {self.seen[key]}. Check for a duplicate or separate numbering series.",
                )
                usable = False
            else:
                self.seen[key] = path
        if row.date and row.date > ledger.as_of:
            self.flag(
                "future_date",
                path + ".date",
                f"on or before {ledger.as_of}",
                row.date,
                "Check the date against the calculation cutoff.",
            )
            usable = False
        if isinstance(row, (Challan, LedgerEntry)):
            invoice = self.invoice
            if not row.invoice_number:
                self.missing.append(path + ".invoice_number")
            elif invoice.invoice_number and _ref(row.invoice_number) != _ref(
                invoice.invoice_number
            ):
                self.flag(
                    "invoice_reference",
                    path + ".invoice_number",
                    invoice.invoice_number,
                    row.invoice_number,
                    "Confirm the document belongs to this invoice.",
                )
                usable = False
        return usable

    def parties(self, row: PurchaseOrder, path: str):
        if row.seller_gstin and row.seller_gstin == row.buyer_gstin:
            self.flag(
                "same_gstin",
                path + ".buyer_gstin",
                "distinct party identifiers",
                row.buyer_gstin,
                "Confirm both party roles.",
            )
        for role in ("seller_gstin", "buyer_gstin"):
            value = getattr(row, role)
            expected = self.identifiers.get(role)
            field = path + "." + role
            if not value:
                self.missing.append(field)
                continue
            if gstin_status(value) != "checksum_pass":
                self.flag(
                    "invalid_gstin",
                    field,
                    "valid syntax and checksum",
                    value,
                    "Check the printed GSTIN. No registry lookup.",
                )
            # If the invoice omitted an ID, still compare the other records with one another.
            self.identifiers.setdefault(role, value)
            self.compare(
                "gstin_mismatch",
                field,
                expected,
                value,
                "Check the supplier and billed buyer separately.",
            )

    def check_invoice(self):
        invoice, documents = self.invoice, self.docs
        for key in ("invoice_number", "invoice_date", "seller_gstin", "buyer_gstin"):
            value = getattr(invoice, key)
            if not value:
                self.missing.append("invoice." + key)
            elif key.endswith("gstin") and gstin_status(value) != "checksum_pass":
                self.flag(
                    "invalid_gstin",
                    "invoice." + key,
                    "valid syntax and checksum",
                    value,
                    "Verify the invoice GSTIN offline.",
                )
        if invoice.seller_gstin and invoice.buyer_gstin == invoice.seller_gstin:
            self.flag(
                "same_gstin",
                "invoice.buyer_gstin",
                "distinct party identifiers",
                invoice.buyer_gstin,
                "Confirm both party roles.",
            )
        if invoice.invoice_number:
            self.seen[_ref(invoice.invoice_number)] = "invoice"
        if not documents.invoice_quantity:
            self.missing.append("invoice.quantity")
        if not _ref(documents.invoice_po_reference):
            self.missing.append("invoice.po_reference")

        if self.gross is None:
            self.missing.append("invoice.original_gross_amount")

    def check_order(self):
        invoice, documents, po = self.invoice, self.docs, self.docs.purchase_order
        if po is None:
            self.missing.append("purchase_order")
        else:
            self.record(po, "purchase_order")
            self.parties(po, "purchase_order")
            if (
                po.reference
                and _ref(documents.invoice_po_reference)
                and _ref(po.reference) != _ref(documents.invoice_po_reference)
            ):
                self.flag(
                    "po_reference",
                    "purchase_order.reference",
                    documents.invoice_po_reference,
                    po.reference,
                    "Check the PO linked to this invoice.",
                )
            if po.date and invoice.invoice_date and po.date > invoice.invoice_date:
                self.flag(
                    "po_after_invoice",
                    "purchase_order.date",
                    f"on or before {invoice.invoice_date}",
                    po.date,
                    "Confirm the order sequence or revised PO.",
                )
            for key in ("amount", "quantity"):
                if getattr(po, key) is None:
                    self.missing.append("purchase_order." + key)
            self.compare(
                "amount_mismatch",
                "purchase_order.amount",
                self.gross,
                po.amount,
                "Compare gross INR for the same scope, including tax.",
            )
            self.compare(
                "quantity_mismatch",
                "purchase_order.quantity",
                documents.invoice_quantity,
                po.quantity,
                "Check billed vs ordered units.",
            )

    def check_deliveries(self):
        invoice, documents, po = self.invoice, self.docs, self.docs.purchase_order
        deliveries = documents.challans
        complete = bool(deliveries)
        if not deliveries:
            self.missing.append("delivery_challan")
        order_ref = po.reference if po and po.reference else documents.invoice_po_reference
        for index, row in enumerate(deliveries, 1):
            path = f"challan[{index}]"
            complete = self.record(row, path) and complete
            self.parties(row, path)
            if not row.po_reference:
                self.missing.append(path + ".po_reference")
            elif order_ref and _ref(row.po_reference) != _ref(order_ref):
                self.flag(
                    "po_reference",
                    path + ".po_reference",
                    order_ref,
                    row.po_reference,
                    "Check the purchase order on the challan.",
                )
                complete = False
            if row.date and po and po.date and row.date < po.date:
                self.flag(
                    "delivery_before_order",
                    path + ".date",
                    f"on or after {po.date}",
                    row.date,
                    "Check the delivery date or PO revision.",
                )
            if row.date and invoice.acceptance_date and row.date > invoice.acceptance_date:
                self.flag(
                    "delivery_after_acceptance",
                    path + ".date",
                    f"on or before {invoice.acceptance_date}",
                    row.date,
                    "Check the acceptance record for this delivery.",
                )
            if row.quantity is None:
                self.missing.append(path + ".quantity")
        if complete:
            if all(d.quantity is not None for d in deliveries):
                delivered = sum(d.quantity for d in deliveries)
                target = documents.invoice_quantity or (po.quantity if po else None)
                self.compare(
                    "quantity_mismatch",
                    "challans.quantity",
                    target,
                    delivered,
                    "Check units, partial deliveries and remaining challans.",
                )
            if all(d.amount is not None for d in deliveries):
                self.compare(
                    "amount_mismatch",
                    "challans.amount",
                    self.gross,
                    sum(d.amount for d in deliveries),
                    "Check gross amounts on all deliveries, including tax.",
                )
            elif any(d.amount is not None for d in deliveries):
                self.missing.append("challans.remaining_amounts")
        elif deliveries:
            self.missing.append("challans.confirm_complete_set")

    def check_postings(self):
        invoice, ledger, postings = self.invoice, self.ledger, self.docs.payment_ledger
        if postings is None:
            self.missing.append("payment_ledger")
        else:
            ready = self.gross is not None
            for index, row in enumerate(postings, 1):
                path = f"payment_ledger[{index}]"
                ready = self.record(row, path) and ready
                if row.amount is None:
                    self.missing.append(path + ".amount")
                if row.amount is None or row.date is None:
                    ready = False
                if row.date and invoice.invoice_date and row.date < invoice.invoice_date:
                    self.flag(
                        "possible_advance",
                        path + ".date",
                        f"on or after {invoice.invoice_date}",
                        row.date,
                        "Confirm whether this was an advance.",
                    )
            if ready:
                expected, actual = _dated_totals(ledger.payments), _dated_totals(postings)
                for kind in ("payment", "credit"):
                    self.compare(
                        "amount_mismatch",
                        f"payment_ledger.{kind}_total",
                        sum(v for (k, _), v in expected.items() if k == kind),
                        sum(v for (k, _), v in actual.items() if k == kind),
                        "Reconcile dated payments and credits against Step 1. No entry was applied.",
                    )
                for kind, day in sorted(expected.keys() | actual.keys()):
                    self.compare(
                        "posting_mismatch",
                        f"payment_ledger.{kind}.{day}",
                        expected[kind, day],
                        actual[kind, day],
                        "Check the posting date, amount and payment or credit classification.",
                    )
            elif self.gross is not None:
                self.missing.append("payment_ledger.confirm_complete_set")

    def result(self) -> ReconciliationResult:
        findings, missing, compared = self.findings, self.missing, self.compared
        po, deliveries, postings = (
            self.docs.purchase_order,
            self.docs.challans,
            self.docs.payment_ledger,
        )
        return ReconciliationResult(
            invoice_number=self.invoice.invoice_number,
            status="review" if findings else "incomplete" if missing else "consistent",
            confidence="low" if findings or not compared else "medium" if missing else "high",
            findings=findings,
            missing_evidence=missing,
            missing_prompts={field: _missing_prompt(field) for field in missing},
            compared=compared,
            record_counts={
                "purchase_order": int(po is not None),
                "challans": len(deliveries),
                "payment_ledger": len(postings or []),
            },
        )


def _missing_prompt(field: str) -> str:
    specific = {
        "purchase_order": "Supply the purchase order or confirm the agreed terms.",
        "delivery_challan": "Supply all delivery challans for this invoice.",
        "payment_ledger": "Supply the payment ledger or confirm there were no postings.",
        "invoice.original_gross_amount": "Use the original gross invoice before comparing totals or payments.",
        "challans.remaining_amounts": "Provide amounts for every challan or compare quantities only.",
        "challans.confirm_complete_set": "Check the linked deliveries before comparing their totals.",
        "payment_ledger.confirm_complete_set": "Check references, dates and amounts before comparing ledger totals.",
    }
    if field in specific:
        return specific[field]
    record, attribute = field.split(".")
    return f"Check {attribute.replace('_', ' ')} on {record.replace('_', ' ')}."


def reconcile(case: CaseInput, documents: SupportingDocuments) -> ReconciliationResult:
    number = case.extracted_data.invoice_number
    if number != documents.invoice_number or number != case.interest_breakdown.invoice_number:
        raise ValueError("Supporting records belong to another invoice. Check the invoice number.")
    review = _Review(case, documents)
    review.check_invoice()
    review.check_order()
    review.check_deliveries()
    review.check_postings()
    return review.result()
