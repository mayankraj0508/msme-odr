# MSME Online Dispute Resolution API

Backend for filing a delayed-payment case from a supplier invoice. Day 1 reads a text PDF, estimates interest under the MSMED Act, 2006, and returns the three most relevant rule sections. Day 2 scores the dispute and returns three settlement options. Day 3 drafts a conciliation notice from those supplied figures without recalculating them.

Section 16 interest is `3 × RBI_BANK_RATE_PERCENT` (default bank rate **6.75%**, so **20.25%** per annum) with monthly rests. The arithmetic is plain Python. Copy `.env.example` to `.env` to change the bank rate.

## Run

From the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python scripts/generate_sample_invoice.py
uvicorn app.main:app --reload
```

On macOS or Linux, activate with `source .venv/bin/activate`.

- Health: `GET http://127.0.0.1:8000/health`
- Analyse: `POST http://127.0.0.1:8000/analyze-dispute`
- Notice: `POST http://127.0.0.1:8000/generate-notice`
- Interactive docs: `http://127.0.0.1:8000/docs`

## Try the sample invoice

`scripts/generate_sample_invoice.py` writes `sample_overdue_invoice.pdf` (Sharma Precision Works to Bharat Auto Components Pvt Ltd, INV-2026-0412, invoice date 2026-08-01, due date 2026-09-15, Rs. 2,50,000, written agreement yes).

```powershell
curl.exe -X POST "http://127.0.0.1:8000/upload-case" -F "file=@sample_overdue_invoice.pdf"
```

Add `?has_written_agreement=true` when the PDF does not mention an agreement but the supplier has one. If you leave the flag false, a "Written Agreement: Yes" line on the invoice is still honoured. With no written agreement, the interest clock uses invoice date plus 15 days. A written due date later than 45 days is capped at 45 days.

A scanned PDF with no text returns HTTP 422 and points at the OCR hook. This build does not run OCR.

## Day 3 — draft a conciliation notice

`POST /generate-notice` takes the `extracted_data` and `interest_breakdown` from `POST /upload-case`, plus the `analysis` object from `POST /analyze-dispute`. It copies those figures into a Section 15 / 16 / 18 draft. It does not recompute interest and it does not invent a Council award.

Omit `selected_option_id` to feature the highest-fit of the three supplied options (ranked only by the analysis fairness score and risk level). Pass one of `fast-track-waiver`, `structured-installments`, or `msefc-samadhaan` to feature that option. An unknown id returns HTTP 422. `format` is `markdown` (default), `text`, or `json`. `recipient_role` is `buyer` (default), `seller`, or `msefc`.

`installments` on `POST /analyze-dispute` still has to be from 1 to 24. `0` returns HTTP 422.

Sample request:

```json
{
  "extracted_data": "<InvoiceData from POST /upload-case>",
  "interest_breakdown": "<InterestBreakdown from POST /upload-case>",
  "analysis": "<DisputeAnalysisResponse from POST /analyze-dispute>",
  "selected_option_id": null,
  "format": "markdown",
  "recipient_role": "buyer"
}
```

Sample response for `sample_overdue_invoice.pdf` on 20 December 2026 (96 days overdue). A later calendar day changes `days_overdue` and the Section 16 interest; the option ids do not change.

```json
{
  "case_id": "INV-2026-0412",
  "invoice_number": "INV-2026-0412",
  "selected_option_id": "structured-installments",
  "recipient_role": "buyer",
  "format": "markdown",
  "subject": "Conciliation notice under the MSMED Act, 2006 — INV-2026-0412 — Sharma Precision Works to Bharat Auto Components Pvt Ltd",
  "body": "DRAFT — not an award and not legal advice. ... Principal: 250000.00 INR. Days overdue: 96. Accrued interest: 13758.22 INR. Total payable on the breakdown: 263758.22 INR. Fairness score: 78/100. Risk level: medium. Selected option: structured-installments.",
  "cited_rules": [
    {"title": "Section 17 and 18 — Recovery of the dues and reference to the MSEFC (Samadhaan)", "score": 0.281566},
    {"title": "Illustrative MSME dispute summaries and typical settlement patterns", "score": 0.265513},
    {"title": "Section 16 — Compound interest at three times the RBI bank rate, with monthly rests", "score": 0.233571}
  ],
  "disclaimer": "This is a draft conciliation notice and settlement summary. It is not legal advice, not a demand that creates a new liability, and not an award, order, or decree of a Micro and Small Enterprises Facilitation Council, arbitrator, or court."
}
```

The live `body` is the full notice (invoice, copied interest rule, all three options, cited rule text, and the disclaimer). The live `disclaimer` is the full paragraph, not only the sentence above.

Check the flow without a running server:

```powershell
.\.venv\Scripts\python.exe tests/test_day3_flow.py
```
