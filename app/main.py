"""FastAPI entrypoint for the MSME Online Dispute Resolution MVP."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.schemas import (
    CaseUploadResponse,
    DisputeAnalysisResponse,
    DisputeAnalyzeRequest,
    NoticeGenerateRequest,
    NoticeGenerateResponse,
)
from app.services.interest import calculate_interest
from app.services.notice import UnknownOptionError, build_notice
from app.services.parser import parse_invoice_pdf
from app.services.rag import retrieve_rules
from app.services.settlement import analyze_settlement

app = FastAPI(
    title="MSME Online Dispute Resolution API",
    version="0.3.0",
    description=(
        "Parse a supplier invoice PDF, estimate MSMED Act Section 16 interest, "
        "propose three deterministic settlement options, and draft a conciliation "
        "notice from those supplied figures."
    ),
)

_FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"


def _allowed_origins() -> list[str]:
    """Read ALLOWED_ORIGINS. `*` (the default) allows any browser origin.

    The API does not use cookies, so credentialed CORS is left off. Browsers
    reject Access-Control-Allow-Origin: * together with credentials.
    """
    raw = os.getenv("ALLOWED_ORIGINS", "*").strip()
    if not raw or raw == "*":
        return ["*"]
    origins = [part.strip() for part in raw.split(",") if part.strip()]
    if not origins or "*" in origins:
        return ["*"]
    return origins


app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def root() -> dict[str, str]:
    return {
        "name": "MSME Online Dispute Resolution API",
        "status": "ok",
        "version": app.version,
        "health": "/health",
        "docs": "/docs",
        "ui": "/ui",
    }


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/upload-case", response_model=CaseUploadResponse)
async def upload_case(
    file: UploadFile = File(...),
    has_written_agreement: bool = Query(
        False,
        description=(
            "Set true when the supplier has a written payment agreement, including "
            "when the PDF does not say so. When left false, a written-agreement "
            "mention extracted from the PDF is kept."
        ),
    ),
) -> CaseUploadResponse:
    filename = file.filename or ""
    if not filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Upload a PDF invoice.")

    pdf_bytes = await file.read()
    if not pdf_bytes:
        raise HTTPException(status_code=400, detail="Uploaded file is empty.")
    if not pdf_bytes.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="File is not a PDF.")

    try:
        extracted = parse_invoice_pdf(pdf_bytes)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    if has_written_agreement:
        extracted.has_written_agreement = True

    breakdown = calculate_interest(extracted)
    agreement = "yes" if extracted.has_written_agreement else "no"
    dispute_query = (
        "MSMED Act section 15 section 16 overdue payment compound interest "
        "monthly rests three times RBI bank rate 45 day cap 15 day appointed day "
        f"written agreement {agreement} days overdue {breakdown.days_overdue} "
        f"amount {extracted.amount:.2f} {extracted.currency} "
        "MSEFC Samadhaan recovery documentation invoice purchase order "
        "delivery challan written agreement"
    )
    rules = retrieve_rules(dispute_query, top_k=3)
    return CaseUploadResponse(
        filename=filename,
        extracted_data=extracted,
        interest_breakdown=breakdown,
        relevant_rules=rules,
    )


@app.post("/analyze-dispute", response_model=DisputeAnalysisResponse)
def analyze_dispute(payload: DisputeAnalyzeRequest) -> DisputeAnalysisResponse:
    return analyze_settlement(payload)


@app.post("/generate-notice", response_model=NoticeGenerateResponse)
def generate_notice(payload: NoticeGenerateRequest) -> NoticeGenerateResponse:
    try:
        return build_notice(payload)
    except UnknownOptionError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/ui", include_in_schema=False)
def ui_page() -> FileResponse:
    return FileResponse(_FRONTEND_DIR / "index.html")


app.mount(
    "/ui",
    StaticFiles(directory=_FRONTEND_DIR, html=True),
    name="ui",
)
