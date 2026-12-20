# MSME Online Dispute Resolution API

Day 1 backend for filing a delayed-payment case from a supplier invoice. It reads a text PDF, estimates interest under the MSMED Act, 2006, and returns the three most relevant rule sections.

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
- Interactive docs: `http://127.0.0.1:8000/docs`

## Try the sample invoice

`scripts/generate_sample_invoice.py` writes `sample_overdue_invoice.pdf` (Sharma Precision Works to Bharat Auto Components Pvt Ltd, INV-2026-0412, invoice date 2026-08-01, due date 2026-09-15, Rs. 2,50,000, written agreement yes).

```powershell
curl.exe -X POST "http://127.0.0.1:8000/upload-case" -F "file=@sample_overdue_invoice.pdf"
```

Add `?has_written_agreement=true` when the PDF does not mention an agreement but the supplier has one. If you leave the flag false, a "Written Agreement: Yes" line on the invoice is still honoured. With no written agreement, the interest clock uses invoice date plus 15 days. A written due date later than 45 days is capped at 45 days.

A scanned PDF with no text returns HTTP 422 and points at the OCR hook. This build does not run OCR.
