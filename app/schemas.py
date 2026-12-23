"""Request and response models for the MSME ODR API."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PrivateAttr,
    StrictBool,
    StrictFloat,
    StrictInt,
    field_validator,
)

from app.services.amounts import NET_LABELS
from app.services.identifiers import gstin_status, udyam_status


class Model(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")


# Keep date arithmetic and the JSON number round trip within supported bounds.
CaseDate = Annotated[date, Field(ge=date(2006, 1, 1), le=date(9998, 12, 31))]
Name = Annotated[
    str,
    Field(
        min_length=1,
        max_length=200,
        pattern=r"^[^\x00-\x1f\x7f\u2028-\u202e\u2066-\u2069<>\[\]{}*\x60]+$",
    ),
]


def _number(value: object) -> object:
    if value is True or value is False:
        raise ValueError("Enter a number instead of a boolean.")
    return value


def _paise(value: float) -> float:
    if Decimal(str(value)).as_tuple().exponent < -2:
        raise ValueError("Amount must be in whole paise.")
    return value


def _rate(value: float) -> float:
    if Decimal(str(value)).as_tuple().exponent < -6:
        raise ValueError("Use up to six decimal places for the bank rate.")
    return value


Rate = Annotated[float, Field(gt=0, le=100), BeforeValidator(_number), AfterValidator(_rate)]
Money = Annotated[float, Field(ge=0, lt=10**13), BeforeValidator(_number), AfterValidator(_paise)]
Hint = Annotated[str, Field(max_length=40, pattern=r"^[A-Z0-9-]+$")]


class Payment(Model):
    date: CaseDate
    amount: Money = Field(gt=0)
    kind: Literal["payment", "credit"] = "payment"


class RateChange(Model):
    effective_from: CaseDate
    bank_rate_percent: Rate


class Parties(Model):
    seller: Name | None = None
    buyer: Name | None = None


class InvoiceData(Model):
    _document: dict = PrivateAttr(default_factory=dict)
    review_fields: list[Annotated[str, Field(pattern=r"^[a-z_]{1,40}$")]] = Field(
        default_factory=list, max_length=20
    )
    fields_confirmed: StrictBool = False
    seller: Name | None = None
    buyer: Name | None = None
    seller_gstin: Hint | None = None
    buyer_gstin: Hint | None = None
    gstin_hints: list[Annotated[str, Field(pattern=r"^[0-9A-Z]{15}$")]] = Field(
        default_factory=list, max_length=20
    )
    udyam_number: Hint | None = None
    extraction_method: Literal["text", "ocr", "mixed", "manual"] = "text"
    extracted_roles: Parties | None = None
    confirmed_roles: Parties | None = None
    payments: list[Payment] = Field(default_factory=list, max_length=48)
    disputed_amount: Money = 0
    bank_rate_percent: Rate | None = None
    rate_periods: list[RateChange] = Field(default_factory=list, max_length=48)
    amount_source: str = Field(default="entered amount", max_length=60)
    extraction_notes: list[str] = Field(default_factory=list, max_length=10)
    invoice_number: Name | None = None
    invoice_date: CaseDate | None = None
    acceptance_date: CaseDate | None = None
    due_date: CaseDate | None = None
    amount: Money = Field(gt=0)
    currency: Literal["INR"] = "INR"
    has_written_agreement: bool = False
    raw_text_preview: str = Field(default="", max_length=503)

    @field_validator("seller", "buyer", "invoice_number", mode="before")
    @classmethod
    def clean_names(cls, value):
        return (value.strip() or None) if isinstance(value, str) else value

    @property
    def parties(self) -> Parties:
        return Parties(seller=self.seller, buyer=self.buyer)

    @property
    def amount_basis(self) -> Literal["balance", "gross"]:
        return "balance" if self.amount_source.strip().lower() in NET_LABELS else "gross"

    @property
    def checks(self) -> dict[str, str]:
        return {
            "seller_gstin": gstin_status(self.seller_gstin),
            "buyer_gstin": gstin_status(self.buyer_gstin),
            "udyam_number": udyam_status(self.udyam_number),
        }


class InterestRow(Model):
    start: date
    end: date
    month_days: int
    days: int
    principal: StrictFloat
    rested_interest: StrictFloat
    bank_rate_percent: StrictFloat
    source: str
    interest: StrictFloat
    monthly_rest: bool


class InterestBreakdown(Model):
    invoice_number: Name | None = None
    preview_only: bool = False
    amount_basis: Literal["gross", "balance"] = "gross"
    invoice_amount: StrictFloat
    principal: StrictFloat = Field(ge=0)
    remaining_balance: StrictFloat
    payments_total: StrictFloat
    credits_total: StrictFloat
    disputed_amount: StrictFloat
    payments: list[Payment]
    configured_bank_rate_percent: StrictFloat
    bank_rate_override: StrictFloat | None
    rate_periods: list[RateChange]
    rate_warning: str
    ledger: list[InterestRow]
    roles: Parties
    roles_confirmed: bool
    identifier_checks: dict[str, str]
    payment_deadline: date
    as_of: CaseDate
    days_overdue: int = Field(ge=0)
    full_months: int = Field(ge=0)
    remaining_days: int = Field(ge=0)
    period_days: int | None
    annual_interest_rate_percent: StrictFloat = Field(gt=0)
    accrued_interest: StrictFloat = Field(ge=0)
    total_payable: StrictFloat = Field(ge=0)
    rule_applied: str


class RuleSnippet(Model):
    title: str
    content: str
    score: StrictFloat = Field(description="Local search relevance, not legal confidence.")
    source: str = ""
    section: str = ""
    chunk_id: str = ""
    url: str = ""
    kind: str = ""
    hindi: str = ""
    abstention_flag: bool = False


class SearchRequest(Model):
    query: str = Field(min_length=1, max_length=1500)


class EvidenceRequest(Model):
    text: str = Field(min_length=1, max_length=4000)
    kind: Literal["reply", "challan", "objection"] = "reply"
    available: list[Annotated[str, Field(max_length=60)]] = Field(
        default_factory=list, max_length=20
    )


class FieldEvidence(Model):
    confidence: float = Field(ge=0, le=1)
    page: int | None = Field(default=None, ge=1, le=20)
    bbox: tuple[float, float, float, float] | None = None
    source: str
    reason: str = ""
    suggestion: str | None = None


class DocumentReview(Model):
    fields: dict[str, FieldEvidence] = Field(default_factory=dict)
    review_fields: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    mode: str = "layout"


class CaseUploadResponse(Model):
    document_review: DocumentReview | None = None
    filename: str
    amount_basis: Literal["balance", "gross"] = "gross"
    identifier_checks: dict[str, str]
    registry_verified: Literal[False] = False
    extracted_data: InvoiceData
    interest_breakdown: InterestBreakdown | None
    relevant_rules: list[RuleSnippet]


class CaseInput(Model):
    extracted_data: InvoiceData
    interest_breakdown: InterestBreakdown


# A supporting record can be incomplete. Never coerce missing evidence to zero.
Quantity = Annotated[
    Decimal, Field(gt=0, max_digits=15, decimal_places=3), BeforeValidator(_number)
]
EvidenceAmount = Annotated[
    Decimal, Field(gt=0, max_digits=15, decimal_places=2), BeforeValidator(_number)
]


class SupportingRecord(Model):
    reference: Name | None = None
    date: CaseDate | None = None
    amount: EvidenceAmount | None = None
    uncertain: StrictBool = False

    @field_validator("reference", "invoice_number", "po_reference", check_fields=False)
    @classmethod
    def strip_reference(cls, value):
        return (value or "").strip() or None

    @field_validator("date", mode="before")
    @classmethod
    def calendar_date(cls, value):
        if isinstance(value, str):
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError as exc:
                raise ValueError("Enter a date as YYYY-MM-DD.") from exc
        elif value is not None and not isinstance(value, date):
            raise ValueError("Enter an ISO date.")
        return value


class PurchaseOrder(SupportingRecord):
    quantity: Quantity | None = None
    seller_gstin: Hint | None = None
    buyer_gstin: Hint | None = None

    @field_validator("seller_gstin", "buyer_gstin", mode="before")
    @classmethod
    def normalize_identifier(cls, value):
        return value.strip().upper() if isinstance(value, str) else value


class Challan(PurchaseOrder):
    invoice_number: Name | None = None
    po_reference: Name | None = None


class LedgerEntry(SupportingRecord):
    invoice_number: Name | None = None
    kind: Literal["payment", "credit"] = "payment"


class SupportingDocuments(Model):
    # Exact binding to the reviewed case. A reference printed on a record is checked separately.
    invoice_number: Name | None
    invoice_quantity: Quantity | None = None
    invoice_po_reference: Name | None = None
    purchase_order: PurchaseOrder | None = None
    challans: list[Challan] = Field(default_factory=list, max_length=48)
    payment_ledger: list[LedgerEntry] | None = Field(default=None, max_length=48)


class RecordImport(Model):
    # Structured evidence import only. CSV cannot set primary invoice fields.
    text: str = Field(min_length=1, max_length=64_000)


class ReconcileRequest(CaseInput):
    supporting_documents: SupportingDocuments


class Finding(Model):
    code: str
    field: str
    expected: str
    observed: str
    prompt: str


class ReconciliationResult(Model):
    advisory_only: Literal[True] = True
    invoice_number: str | None
    status: Literal["review", "incomplete", "consistent"]
    confidence: Literal["low", "medium", "high"]
    findings: list[Finding]
    missing_evidence: list[str]
    missing_prompts: dict[str, str]
    record_counts: dict[str, int]
    compared: list[str]


class DisputeAnalyzeRequest(CaseInput):
    buyer_stance: str | None = Field(default=None, max_length=2000)
    seller_stance: str | None = Field(default=None, max_length=2000)
    installments: int = Field(default=3, ge=1, le=24, strict=True)


class SettlementOption(Model):
    id: str
    title: str
    strategy: str
    principal_payable: StrictFloat
    interest_payable: StrictFloat
    interest_forgone: StrictFloat = Field(ge=0)
    total_payable: StrictFloat
    installments_paise: list[StrictInt] = Field(default_factory=list, max_length=24)
    installment_count: int = Field(ge=1, le=24)
    estimated_timeline_days: int
    schedule: str
    fairness_score: int = Field(ge=0, le=100)
    rationale: str


class DisputeAnalysisResponse(Model):
    invoice_number: Name | None = None
    # Keep the reviewed names with the analysis so a stale draft cannot reverse them.
    seller: Name | None = None
    buyer: Name | None = None
    fairness_score: int = Field(ge=0, le=100)
    risk_level: Literal["low", "medium", "high"]
    summary: str
    settlement_options: list[SettlementOption] = Field(min_length=3, max_length=3)
    cited_rules: list[RuleSnippet]
    disclaimer: str


class NoticeGenerateRequest(CaseInput):
    supporting_documents: SupportingDocuments | None = None
    use_copilot: StrictBool = False
    analysis: DisputeAnalysisResponse
    selected_option_id: str | None = None
    format: Literal["markdown", "text", "json"] = "markdown"
    recipient_role: Literal["buyer", "seller", "msefc"] = "buyer"


class NoticeGenerateResponse(Model):
    reconciliation: ReconciliationResult | None = None
    verification: dict = Field(default_factory=dict)
    brief: dict[str, str] = Field(default_factory=dict)
    markdown_body: str | None = None
    case_id: str
    invoice_number: str | None = None
    selected_option_id: str
    recipient_role: Literal["buyer", "seller", "msefc"]
    format: Literal["markdown", "text", "json"]
    subject: str
    language: dict[str, str]
    body: str
    cited_rules: list[RuleSnippet]
    disclaimer: str
