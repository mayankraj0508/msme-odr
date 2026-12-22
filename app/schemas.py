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
    score: StrictFloat = Field(description="TF-IDF cosine similarity against the dispute query.")


class CaseUploadResponse(Model):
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
    analysis: DisputeAnalysisResponse
    selected_option_id: str | None = None
    format: Literal["markdown", "text", "json"] = "markdown"
    recipient_role: Literal["buyer", "seller", "msefc"] = "buyer"


class NoticeGenerateResponse(Model):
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
