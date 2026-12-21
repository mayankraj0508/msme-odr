# MSME Online Dispute Resolution

A supplier uploads a text invoice PDF. The API estimates delayed-payment interest under the MSMED Act, 2006, offers three settlement options, and drafts a conciliation notice from those figures. The demo UI runs the same three calls in the browser.

The flow is:

1. `POST /upload-case` reads the PDF and returns the invoice plus a Section 16 interest breakdown.
2. `POST /analyze-dispute` scores fairness and returns three settlement options. It does not recompute interest.
3. `POST /generate-notice` drafts a Section 15 / 16 / 18 notice from the invoice, the breakdown, and the analysis. It does not invent amounts or a Council award.

Section 16 interest is `3 × RBI_BANK_RATE_PERCENT` (default bank rate **6.75%**, so **20.25%** per annum) with monthly rests. The arithmetic is plain Python.

This is a discussion aid. It is not legal advice and not a Micro and Small Enterprises Facilitation Council award.

## Run locally

From the project root:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload
```

On macOS or Linux, activate with `source .venv/bin/activate`.

- Demo UI: `http://127.0.0.1:8000/ui`
- API status: `GET http://127.0.0.1:8000/`
- Health: `GET http://127.0.0.1:8000/health`
- Interactive docs: `http://127.0.0.1:8000/docs`

The UI is static HTML, CSS, and JavaScript served by the same process. Bootstrap 5 loads from a CDN in the browser. `API_BASE_URL` at the top of `frontend/app.js` is empty by default, so a page served by FastAPI calls `window.location.origin`. A `file://` page falls back to `http://127.0.0.1:8000`. Set `API_BASE_URL` to a full origin, with no trailing slash, only when the page must call a different server.

Check the API without a listening server:

```powershell
.\.venv\Scripts\python.exe tests/test_day3_flow.py
.\.venv\Scripts\python.exe tests/test_deploy_smoke.py
```

## Environment variables

Copy `.env.example` to `.env` in the project root when you want to override a default. The process reads `.env` from the working directory. Do not commit `.env`.

| Variable | Default | Used for |
| --- | --- | --- |
| `RBI_BANK_RATE_PERCENT` | `6.75` | Section 16 rate is three times this bank rate |
| `ALLOWED_ORIGINS` | `*` | Comma-separated browser origins, or `*` for any origin |

The server does not read `PORT`. Pass it on the command line, as below. The API does not use cookies, so CORS does not allow credentialed requests.

## Deploy

```powershell
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

On a host that sets `PORT` in the environment, that command binds the public port. Open `/` for the status JSON and `/ui` for the demo. Set `ALLOWED_ORIGINS` to the real site origin before a public launch. Leave `*` only for a local or open demo.

`requirements.txt` is the server install: FastAPI, Uvicorn, multipart uploads, PyMuPDF, Pydantic, and python-dotenv, plus HTTPX for the TestClient checks. Regenerating `sample_overdue_invoice.pdf` is optional and needs a separate `pip install reportlab` before `python scripts/generate_sample_invoice.py`. The committed PDF is enough for the demo.

## Deploy to Render

`render.yaml` is a Render Blueprint for one Python web service. Connect the repo in the Render dashboard and apply the blueprint (or create a web service with the same commands).

- Build: `pip install -r requirements.txt`
- Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Health check: `/health`
- `ALLOWED_ORIGINS` defaults to `*` for the demo. Set it to the real site origin before a locked-down launch.

`Procfile` repeats that start command for hosts that read a Procfile.

After the service is live, these paths are on the Render URL:

| Path | What it is |
| --- | --- |
| `/` | API status JSON |
| `/ui` | Demo UI |
| `/docs` | Interactive API docs |
| `/health` | Health check (`{"status":"ok"}`) |

## Sample invoice

`sample_overdue_invoice.pdf` is Sharma Precision Works to Bharat Auto Components Pvt Ltd, INV-2026-0412, invoice date 2026-08-01, due date 2026-09-15, Rs. 2,50,000, written agreement yes.

```powershell
curl.exe -X POST "http://127.0.0.1:8000/upload-case" -F "file=@sample_overdue_invoice.pdf"
```

Add `?has_written_agreement=true` when the PDF does not mention an agreement but the supplier has one. If you leave the flag false, a "Written Agreement: Yes" line on the invoice is still honoured. With no written agreement, the interest clock uses invoice date plus 15 days. A written due date later than 45 days is capped at 45 days.

A scanned PDF with no text returns HTTP 422. This build does not run OCR.

## Notice request

`POST /generate-notice` expects the upload fields and the full analysis object. Omit `selected_option_id` to feature the highest-fit option, or pass `fast-track-waiver`, `structured-installments`, or `msefc-samadhaan`. An unknown id returns HTTP 422. `format` is `markdown` (default), `text`, or `json`. `recipient_role` is `buyer` (default), `seller`, or `msefc`.

`installments` on `POST /analyze-dispute` must be from 1 to 24. `0` returns HTTP 422. The demo form sends 1–12.

```json
{
  "extracted_data": "<InvoiceData from POST /upload-case>",
  "interest_breakdown": "<InterestBreakdown from POST /upload-case>",
  "analysis": "<DisputeAnalysisResponse from POST /analyze-dispute>",
  "selected_option_id": "structured-installments",
  "format": "markdown",
  "recipient_role": "buyer"
}
```

Interest figures move with the calendar date. Option ids do not.
