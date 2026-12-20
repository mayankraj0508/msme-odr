"""Request and response models for the MSME ODR API."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field


class InvoiceData(BaseModel):
    seller: str
    buyer: str
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    amount: float
    currency: str = "INR"
    has_written_agreement: bool = False
    raw_text_preview: str


class InterestBreakdown(BaseModel):
    principal: float
    days_overdue: int
    annual_interest_rate_percent: float
    accrued_interest: float
    total_payable: float
    rule_applied: str


class RuleSnippet(BaseModel):
    title: str
    content: str
    score: float = Field(description="TF-IDF cosine similarity against the dispute query.")


class CaseUploadResponse(BaseModel):
    filename: str
    extracted_data: InvoiceData
    interest_breakdown: InterestBreakdown
    relevant_rules: list[RuleSnippet]


class DisputeAnalyzeRequest(BaseModel):
    extracted_data: InvoiceData
    interest_breakdown: InterestBreakdown
    buyer_stance: str | None = None
    seller_stance: str | None = None
    installments: int = Field(default=3, ge=1, le=24)


class SettlementOption(BaseModel):
    id: str
    title: str
    strategy: str
    principal_payable: float
    interest_payable: float
    total_payable: float
    installment_count: int
    estimated_timeline_days: int
    rationale: str


class DisputeAnalysisResponse(BaseModel):
    fairness_score: int = Field(ge=0, le=100)
    risk_level: Literal["low", "medium", "high"]
    summary: str
    settlement_options: list[SettlementOption] = Field(min_length=3, max_length=3)
    cited_rules: list[RuleSnippet]
    disclaimer: str


class NoticeGenerateRequest(BaseModel):
    extracted_data: InvoiceData
    interest_breakdown: InterestBreakdown
    analysis: DisputeAnalysisResponse
    selected_option_id: str | None = None
    format: Literal["markdown", "text", "json"] = "markdown"
    recipient_role: Literal["buyer", "seller", "msefc"] = "buyer"


class NoticeGenerateResponse(BaseModel):
    case_id: str
    invoice_number: str | None = None
    selected_option_id: str
    recipient_role: Literal["buyer", "seller", "msefc"]
    format: Literal["markdown", "text", "json"]
    subject: str
    body: str
    cited_rules: list[RuleSnippet]
    disclaimer: str
