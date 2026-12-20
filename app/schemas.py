"""Request and response models for the MSME ODR API."""

from datetime import date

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
