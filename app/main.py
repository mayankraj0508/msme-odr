"""FastAPI entrypoint for the MSME Online Dispute Resolution MVP."""

import os
from datetime import date, datetime
from pathlib import Path
from typing import Annotated

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.schemas import (
    CaseInput,
    CaseUploadResponse,
    DisputeAnalysisResponse,
    DisputeAnalyzeRequest,
    EvidenceRequest,
    InterestBreakdown,
    InvoiceData,
    NoticeGenerateRequest,
    NoticeGenerateResponse,
    ReconcileRequest,
    ReconciliationResult,
    RecordImport,
    SearchRequest,
)
from app.services import gateway
from app.services.interest import IST, calculate_interest
from app.services.models import enabled
from app.services.notice import build_notice
from app.services.parser import ManualReviewRequired, ReaderBusyError, parse_invoice_pdf
from app.services.rag import retrieve_rules, search
from app.services.reconciliation import parse_records, reconcile
from app.services.settlement import analyze_settlement
from app.services.triage import classify
from app.services.vlm_parser import inspect_document

app = FastAPI(
    title="MSME Online Dispute Resolution API",
    version="0.8.0",
    description="Estimate delayed payment interest, compare offers and draft a conciliation notice.",
)

_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"
MAX_FILE = 5 * 1024 * 1024


class BodyLimit:
    """Bound streamed requests before multipart spooling or JSON decoding."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        remaining = MAX_FILE + 65536 if scope["path"] == "/upload-case" else 256 * 1024

        async def limited() -> Message:
            nonlocal remaining
            message = await receive()
            remaining -= len(message.get("body", b""))
            if remaining < 0:
                raise HTTPException(413, "Request too large. Upload a single PDF up to 5 MiB.")
            return message

        await self.app(scope, limited, send)


def _allowed_origins() -> list[str]:
    """Include the service URL on Render even for services created without a Blueprint."""
    origins = os.getenv("ALLOWED_ORIGINS", "").split(",")
    origins.append(os.getenv("RENDER_EXTERNAL_URL", ""))
    return sorted({url.strip().rstrip("/") for url in origins if url.strip()})


app.add_middleware(BodyLimit)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Never echo invoice bytes, raw JSON fields or parser internals back to the browser.
    return JSONResponse(
        status_code=422,
        content={
            "detail": [{"loc": item["loc"], "msg": item["msg"]} for item in exc.errors()[:10]]
        },
    )


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(
        status_code=500, content={"detail": "Unable to process this request. Please retry."}
    )


@app.get("/")
def root() -> dict[str, str]:
    return {
        "name": app.title,
        "status": "ok",
        "version": app.version,
        "health": "/health",
        "docs": "/docs",
        "ui": "/ui",
    }


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/capabilities")
def capabilities():
    return {
        "vision": gateway.available("VLM"),
        "copilot": gateway.available("COPILOT"),
        "layout": enabled("ENABLE_LAYOUT", True),
    }


@app.post("/research")
def research(payload: SearchRequest):
    return search(payload.query)


@app.post("/triage")
def triage(payload: EvidenceRequest):
    return classify(payload)


def require_review(invoice):
    if invoice.review_fields and not invoice.fields_confirmed:
        raise ValueError("Check the flagged fields against the original and confirm your review.")


@app.post("/upload-case")
def upload_case(
    file: Annotated[UploadFile, File()],
    has_written_agreement: Annotated[
        bool, Query(description="Confirm written terms even if omitted from the PDF.")
    ] = False,
    acceptance_date: Annotated[
        date | None, Query(description="Verified acceptance or deemed acceptance date.")
    ] = None,
    review_document: Annotated[bool, Form()] = False,
    use_vision: Annotated[bool, Form()] = False,
) -> CaseUploadResponse:
    filename = file.filename or ""
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(400, "Upload a PDF invoice.")
    if file.content_type and file.content_type.split(";")[0].lower() not in {
        "application/pdf",
        "application/octet-stream",
        "application/x-pdf",
    }:
        raise HTTPException(415, "Select a PDF file exported as application/pdf.")
    if file.size is not None and file.size > MAX_FILE:
        raise HTTPException(413, "Upload a single PDF up to 5 MiB.")
    content = file.file.read(MAX_FILE + 1)
    if len(content) > MAX_FILE:
        raise HTTPException(413, "Upload a single PDF up to 5 MiB.")
    if not content or not content.startswith(b"%PDF-"):
        raise HTTPException(400, "File is empty or is not a PDF.")
    if acceptance_date and not 2006 <= acceptance_date.year <= 9998:
        raise HTTPException(422, "Check the acceptance date.")
    vision = use_vision and gateway.available("VLM")
    try:
        invoice = parse_invoice_pdf(content, vision=True) if vision else parse_invoice_pdf(content)
        if has_written_agreement:
            invoice.has_written_agreement = True
        if acceptance_date:
            invoice.acceptance_date = acceptance_date
    except ManualReviewRequired as exc:
        review = inspect_document(None, exc.document, vision=vision)
        return JSONResponse(
            status_code=422, content={"detail": str(exc), "document_review": review.model_dump()}
        )
    except ReaderBusyError as exc:
        raise HTTPException(503, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    review = inspect_document(invoice, invoice._document, vision=vision)
    if use_vision and not vision:
        review.warnings.append("Vision disabled. Only the local parser checked this document.")
    # Preserve existing API clients. The workbench opts into pre-calculation review.
    if review_document or use_vision:
        invoice.review_fields = review.review_fields
    try:
        require_review(invoice)
        breakdown = calculate_interest(invoice)
    except ValueError as exc:
        invoice.extraction_notes.append(str(exc))
        breakdown = None
    return CaseUploadResponse(
        document_review=review,
        filename=filename,
        amount_basis=invoice.amount_basis,
        identifier_checks=invoice.checks,
        extracted_data=invoice,
        interest_breakdown=breakdown,
        relevant_rules=retrieve_rules(
            "Section 15 payment deadline Section 16 interest Section 18 conciliation"
        ),
    )


@app.post("/review-case")
def review_case(invoice: InvoiceData) -> InterestBreakdown:
    """Recalculate from reviewed fields without another file transfer."""
    try:
        require_review(invoice)
        return calculate_interest(invoice)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def _verify_case(payload: CaseInput) -> None:
    if payload.extracted_data.invoice_number != payload.interest_breakdown.invoice_number:
        raise HTTPException(422, "Invoice number changed. Review Step 1 and recalculate.")
    if payload.interest_breakdown.as_of > datetime.now(IST).date():
        raise HTTPException(
            422, "A future estimate date is not supported. Recalculate the invoice."
        )
    try:
        require_review(payload.extracted_data)
        expected = calculate_interest(payload.extracted_data, payload.interest_breakdown.as_of)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if expected != payload.interest_breakdown:
        raise HTTPException(422, "Invoice details changed. Review Step 1 and recalculate.")


@app.post("/reconcile/import")
def import_records(payload: RecordImport):
    """Preview supporting CSV rows for manual correction. No case data is modified."""
    try:
        return parse_records(payload.text)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/reconcile")
def reconcile_case(payload: ReconcileRequest) -> ReconciliationResult:
    """Check supporting records against the recomputed ledger. Never post an adjustment."""
    _verify_case(payload)
    try:
        return reconcile(payload, payload.supporting_documents)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/analyze-dispute")
def analyze_dispute(payload: DisputeAnalyzeRequest) -> DisputeAnalysisResponse:
    _verify_case(payload)
    try:
        return analyze_settlement(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/generate-notice")
def generate_notice(payload: NoticeGenerateRequest) -> NoticeGenerateResponse:
    if payload.analysis.invoice_number != payload.extracted_data.invoice_number:
        raise HTTPException(422, "Invoice number changed. Compare options again before drafting.")
    if not payload.extracted_data.seller or not payload.extracted_data.buyer:
        raise HTTPException(422, "Enter the supplier and buyer names in Step 1 before drafting.")
    if (payload.analysis.seller, payload.analysis.buyer) != (
        payload.extracted_data.seller,
        payload.extracted_data.buyer,
    ):
        raise HTTPException(422, "Party roles changed. Compare options again.")
    structured = next(
        (
            option
            for option in payload.analysis.settlement_options
            if option.id == "structured-installments"
        ),
        None,
    )
    if structured is None:
        raise HTTPException(422, "Missing structured option. Compare options again.")
    expected = analyze_dispute(
        DisputeAnalyzeRequest(
            extracted_data=payload.extracted_data,
            interest_breakdown=payload.interest_breakdown,
            installments=structured.installment_count,
        )
    )
    if payload.analysis != expected:
        raise HTTPException(422, "Inconsistent settlement analysis. Compare options again.")
    try:
        return build_notice(payload)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/sample-invoice.pdf", include_in_schema=False)
def sample_invoice() -> FileResponse:
    return FileResponse(
        _FRONTEND_DIR.parent / "sample_overdue_invoice.pdf", media_type="application/pdf"
    )


@app.get("/app.js", include_in_schema=False)
def script() -> FileResponse:
    return FileResponse(
        _FRONTEND_DIR / "app.js",
        media_type="text/javascript",
        headers={"Cache-Control": "no-cache"},
    )


@app.get("/styles.css", include_in_schema=False)
def styles() -> FileResponse:
    return FileResponse(
        _FRONTEND_DIR / "styles.css", media_type="text/css", headers={"Cache-Control": "no-cache"}
    )


@app.get("/ui", include_in_schema=False)
@app.get("/ui/", include_in_schema=False)
def ui_page() -> FileResponse:
    return FileResponse(
        _FRONTEND_DIR / "index.html",
        headers={
            "Content-Security-Policy": "default-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'",
            "Cache-Control": "no-cache",
        },
    )


app.mount("/ui", StaticFiles(directory=_FRONTEND_DIR), name="ui")
