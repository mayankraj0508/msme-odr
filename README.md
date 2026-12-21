# MSME Online Dispute Resolution

This stateless FastAPI MVP reads a single unpaid INR invoice, estimates delayed-payment interest for an eligible micro or small supplier, compares three proposals and drafts a Section 18 conciliation notice. It does not verify eligibility, send a notice, file a reference or issue a Council award. Seek professional review before relying on the figures or terms.

## Run locally

Use Python 3.12. From the project root on macOS or Linux run

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On Windows PowerShell activate with `.\.venv\Scripts\Activate.ps1`. Open [the UI](http://127.0.0.1:8000/ui) through the server. Try `sample_overdue_invoice.pdf` (INV-2026-0412, INR 250,000, written terms, payment deadline 2026-09-15). Regenerating the sample is optional and requires ReportLab. The UI uses the current origin with self-hosted CSS and JS. Serve it over HTTP or HTTPS.

## API and input contract

- `GET /` returns the API version and links. `GET /health` returns `{"status":"ok"}`. See `/docs` for interactive schemas.
- `POST /upload-case` takes multipart field `file`. Use a text PDF up to 5 MiB, 20 pages and 100,000 extracted characters. Label the parties, invoice number, dates, total and any written terms. Wrapped totals, ISO, day-first dates and month names are supported. An explicit "Written Agreement: Yes" or `?has_written_agreement=true` confirms written terms. A printed due date alone does not. Pass `acceptance_date=YYYY-MM-DD` to override the PDF. Check every extracted value.
- `POST /review-case` accepts the corrected `extracted_data` object and returns a fresh interest breakdown. If the upload returns a null breakdown, fill the missing or inconsistent dates in Step 1 before continuing. The UI retains the uploaded case and uses this endpoint without retransmitting the PDF or raw preview.
- `POST /analyze-dispute` takes the resulting `extracted_data`, `interest_breakdown` and optional `installments` (integer 1–24, default 3). Optional API stance fields are accepted for compatibility and ignored. UI notes stay in the current tab. The result includes all three offers, explanations, scores and local rule summaries. Retrieval scores represent text similarity only.
- `POST /generate-notice` takes those same invoice and breakdown fields plus the full `analysis` from step two. Choose `selected_option_id`, `recipient_role` (buyer, seller, msefc) and `format` (markdown, text, json). Defaults are highest score with display order breaking ties, buyer and Markdown. The UI requires explicit selection. Supply both party names before drafting. Print or save as PDF via the browser.
- Both later steps validate calculations against the supplied as-of date and current rate. The notice step also verifies the offers, rule text and scores. This checks internal consistency, not document authenticity. Recalculate older responses if the schema or rate changes. The supplier always maps to `seller` and the billed customer to `buyer`. Changing the notice recipient preserves those roles. Version 0.5.2 includes both names in the analysis. Compare options again after editing either name or upgrading from an earlier version.
- JSON errors use `detail`. HTTP 400 indicates malformed input, 413 a size limit, 422 unreadable or inconsistent data, 503 a busy reader and 500 an unexpected failure. OCR and password removal are outside this app. It accepts one fully unpaid INR invoice, assumes INR if unmarked, and cannot interpret arbitrary layouts, multiple deliveries, credit notes, prior payments or exchange rates reliably.

### How extraction works

The parser validates complete currency fields with Indian or international grouping and up to two decimals. It accepts INR, Rs., ₹ and unmarked labelled totals. A label, currency and number can span multiple lines. Principal and outstanding balances take precedence over net payable amounts, then invoice or grand totals, then generic totals, amount fields and isolated currency values. The last equally ranked candidate wins. The response exposes `amount_source` and `extraction_notes` for review. Identifiers, tax rows and ambiguous bare numbers are excluded from the fallback. A zero outstanding balance or a missing positive principal returns HTTP 422. Multiple invoice numbers require separate uploads.

Check the source, names, GSTIN and Udyam hints before using the estimate. Hints are pattern matches without registry verification and are excluded from notices. The UI can correct the principal, invoice number, names, dates and written agreement flag. Corrections invalidate previous offers and drafts. Multiple dates for the same field prompt review. If no usable date anchors the estimate, extraction still succeeds and the breakdown stays null. The API checks the financial figures again at each subsequent step. No upload authenticates the invoice or establishes a payment history.

### Reproduce a complete request

With the local server listening and the repository as the working directory, run

```sh
python - <<'PY'
import httpx2 as http
with http.Client(base_url="http://127.0.0.1:8000", timeout=30) as client:
    with open("sample_overdue_invoice.pdf", "rb") as invoice:
        upload = client.post("/upload-case", files={"file": invoice}).raise_for_status().json()
    case = {k: upload[k] for k in ("extracted_data", "interest_breakdown")}
    analysis = client.post("/analyze-dispute", json={**case, "installments": 3}).raise_for_status().json()
    draft = client.post("/generate-notice", json={
        **case, "analysis": analysis, "selected_option_id": "structured-installments",
        "recipient_role": "buyer", "format": "markdown",
    }).raise_for_status().json()
    print(draft["body"])
PY
```

## Calculation conventions

Refer to the MSMED Act 2006, Sections 2(b), 15, 16, 17 and 18. The bundled notes are summaries. Verify the effective legislation, applicable RBI bank rates and facts for each case.

**Section 15.** Let A be the day of acceptance or deemed acceptance. Without a timely written objection, check the actual delivery or service date. Where an objection was made in writing within 15 days, verify when the supplier removed it. The app uses the supplied date, then the labelled acceptance date, then the invoice date as an explicit proxy. If none exists, the calculation waits for a correction.

- Without confirmed written payment terms, deadline D = A + 15 days. The appointed day is the next day.
- With written terms, D = min(agreed due date, A + 45 days). A missing written due date uses the 45-day outer limit as a labelled assumption. Confirm the actual agreement. A written due date before acceptance is rejected.

**Section 16.** Estimate through T, the current date in India at upload. Days overdue = max(0, T − D). No interest accrues through D. For positive delay, use the following model.

```text
P = unpaid principal
B = configured annual RBI bank rate in percentage points
r = 3 × B / 1200
m = completed calendar month anniversaries of D through T
d = days from the latest anniversary (or D) to T
L = days between that anniversary and the next one
I = round_half_up(P × ((1 + r)^m × (1 + r × d/L) − 1), 2)
total = P + I
```

Anniversaries use the original day of D, clamped to each month end. For a 31 January 2024 deadline the next rests are 29 February and 31 March. At B = 4%, P = INR 10,000, interest on those dates is INR 100 and INR 201. The estimate uses Decimal arithmetic and rounds interest once to paise. The partial-month convention and constant rate are modelling choices. The default B = 6.75% gives 20.25% annually and is illustrative, with no live or historical rate lookup.

**Settlement and Section 18.** All offers retain principal. The first two are example negotiating terms inherited from this MVP. No rule mandates these discounts or dates. Let H be the included interest, rounded half up to whole paise.

| Option | H | Proposed timing |
| --- | --- | --- |
| fast-track-waiver | I/2 | One payment within 15 days of agreement |
| structured-installments | 2I/3 | Every 30 days from day 30 through day 30 × n |
| msefc-samadhaan | I | Full claim for discussion, no payment date guaranteed |

For instalments divide total paise by n. The first remainder payments get one extra paisa. Each must be positive. A reference to the MSEFC may lead to conciliation and, if unsuccessful, arbitration. The Section 18(5) 90-day decision period runs from reference and is not a collection promise. Further interest after T is excluded.

The **fairness score** measures interest split symmetry alone. With W = I − H, the score is `round_half_up(100 × (I − abs(H − W)) / I)` to the nearest integer. If I is zero all offers score 100. For INR 300 of interest the scores are 100, 67 and 0. Full recovery scoring zero means an entirely one-sided allocation of interest, with no judgment on the validity of the claim. The API returns the maximum as the headline and the UI and draft show the selected score. The separate `risk_level` is a delay band only. Zero days is low, 1–45 medium, above 45 high. The 45-day benchmark uses one maximum written credit window for comparison. It does not extend D or predict outcomes.

## Verification

Run from the repository root in an activated development environment.

```sh
python -m pytest -q
python tests/test_deploy_smoke.py
python tests/test_day3_flow.py
ruff check app scripts tests
node --check frontend/app.js
```

Expect 118 passing tests, two PASS lines, no Ruff findings and no Node output. With a server running, check real Chromium at desktop and mobile widths.

```sh
python -m pip install playwright
python -m playwright install chromium
python scripts/check_ui.py http://127.0.0.1:8000
```

Alternatively set `CHROMIUM_PATH` to an installed Chromium executable. Expect PASS lines at 1280px and 390px covering failed upload, 422 and 500 retries at all steps, field corrections, comparison, keyboard selection, Markdown and JSON, with one page navigation.

## Render checklist

1. Connect `mayankraj0508/msme-odr` branch `main` at the repository root. Apply `render.yaml` or confirm the existing service has equivalent settings. Verify the deployed commit in the Render dashboard. An existing manual service may ignore Blueprint changes.
2. Build with `pip install -r requirements.txt` on Python 3.12.14. Start with `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. The Procfile uses the same command. Set the health path to `/health`.
3. Set `RBI_BANK_RATE_PERCENT` to a verified value before relying on estimates. Leave `ALLOWED_ORIGINS` empty for same-origin use or supply comma-separated exact browser origins. Render’s RENDER_EXTERNAL_URL is always included when set. The Blueprint lists `https://msme-odr.onrender.com`. Avoid wildcard access. Local overrides can go in an untracked `.env` file.
4. After a successful build and deploy, run the checks below. Expect HTTP 200 throughout, JS and CSS media types, version 0.5.2 and both browser PASS lines. Allow for a cold start.

```sh
base=https://msme-odr.onrender.com
for path in / /health /docs /ui /app.js /styles.css; do
  curl -fsS -o /dev/null -w "$path %{http_code} %{content_type}\n" "$base$path"
done
curl -fsS "$base/"
python scripts/check_ui.py "$base"
```

The reader runs one time-limited subprocess at a time per worker with a Linux memory cap. The app does not store cases in a database. Multipart handling may spool data to temporary storage and upload responses contain extracted invoice text. CORS is not access control. Before accepting confidential invoices, review logging and retention, access controls, rate limits, resource isolation and the applicable PyMuPDF licence. Use synthetic invoices for public testing.
