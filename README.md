# MSME Online Dispute Resolution

This stateless FastAPI MVP reads a single INR invoice with optional payments, credit notes and disputes, estimates delayed-payment interest for an eligible micro or small supplier, compares three proposals and drafts a Section 18 conciliation notice. It does not verify eligibility, send a notice, file a reference or issue a Council award. Seek professional review before relying on the figures or terms.

**Version 0.8.0** adds optional cross-document reconciliation and separate held-out evaluation with failure reports. The bundled models run offline on CPU. Vision and external wording selection require explicit opt-in. GSTIN and Udyam checks remain offline, bank rates are supplied locally and Samadhaan filing is separate.

## Run locally

Use Python 3.12. From the project root on macOS or Linux run

```sh
python -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-dev.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

On Windows PowerShell activate with `.\.venv\Scripts\Activate.ps1`. Open [the UI](http://127.0.0.1:8000/ui) through the server. Try `sample_overdue_invoice.pdf` (INV-2026-0412, INR 250,000, written terms, payment deadline 2026-09-15). Regenerating the sample is optional and requires ReportLab. The UI uses the current origin with self-hosted CSS and JS. Serve it over HTTP or HTTPS.

## Demonstrate the workbench

1. Open `/ui`, choose **Try a sample invoice** or upload a synthetic invoice. The demo uses the real multipart route. The sample GSTINs intentionally fail checksum validation. **Enter manually** opens the same review form without a PDF, including after a failed upload.
2. Check the named supplier and billed buyer against the PDF. Swap roles moves the GSTINs too. Edit the gross amount and dates, record adjustments, confirm both roles, check any flagged fields against the invoice, and open the calculation audit. Check only documents you actually hold. The checklist is informal and does not establish eligibility.
3. Select a proposal, recipient and output format. Use the EN/हिंदी toggle without losing form state. Open **Legal sources & search** or **Objection & evidence check** for advisory context. Some server diagnostics remain in English. The Hindi discussion draft is informational. Preview, copy Markdown, download the draft or case JSON, or print. None of these actions files or delivers anything.
4. Errors preserve the last successful result and edits. Replacing an existing invoice requires confirmation. Changes invalidate dependent results. Refreshing or closing the tab clears the session. Downloaded files contain names, invoice details and amounts. Store them securely.

### Reproduce the two deadline scenarios

Download [synthetic invoice INV-2026-041](tests/fixtures/INV-2026-041.pdf) and use **Choose PDF**. The built-in sample button uses a different invoice, INV-2026-0412.

1. Confirm Mithila Packaging Works as supplier and Kalinga Industrial Supply Pvt Ltd as buyer. Leave the optional checklist at 0/5. The missing acceptance date makes 1 May 2026, the invoice date, the proxy for this example.
2. Clear **Written payment terms confirmed** to simulate a case without written terms. Compare offers. Section 15 gives a deadline of 16 May 2026. Select **Scheduled repayment** and draft a notice.
3. Return to **Invoice & roles**. Check **Written payment terms confirmed** to match the PDF. Compare and draft again. The agreed date and the 45-day limit both fall on 15 June 2026. The amounts depend on the estimate date and bank rate.
4. Read the ledger from the calculation audit. A monthly rest capitalises interest. An intermediate split tracks a payment or rate change. The final partial period has no extra compounding. The score measures symmetry of interest concessions only.

**Notice JSON** exports the recipient's draft, including all offers and cited rules. **Case JSON** exports the reviewed inputs, ledger, comparison, selection and document checklist. Downloads use the invoice number with unsafe filename characters replaced, or `case-unnumbered`. A failed secondary Markdown request leaves the original notice and case available. Printing uses the current step. Step 3 prints the formatted English draft and Hindi summary when available, otherwise the original result. Legacy decimal money fields in JSON and the plain principal line in Markdown are retained for reconciliation.

## API and input contract

- `GET /` returns the API version and links. `GET /health` returns `{"status":"ok"}`. See `/docs` for interactive schemas.
- `POST /upload-case` takes multipart field `file`. Use a text PDF up to 5 MiB, 20 pages and 100,000 extracted characters. Label the parties, invoice number, dates, total and any written terms. Wrapped totals, ISO, day-first dates and month names are supported. An explicit "Written Agreement: Yes" or `?has_written_agreement=true` confirms written terms. A printed due date alone does not. Pass `acceptance_date=YYYY-MM-DD` to override the PDF. Check every extracted value.
- `POST /review-case` accepts the corrected `extracted_data` object and returns a fresh interest breakdown. If the upload returns a null breakdown, fill the missing or inconsistent dates in Step 1 before continuing. The UI retains the uploaded case and uses this endpoint without retransmitting the PDF or raw preview.
- `POST /analyze-dispute` takes the resulting `extracted_data`, `interest_breakdown` and optional `installments` (integer 1–24, default 3). Optional API stance fields are accepted for compatibility and ignored. UI notes stay in the current tab. The result includes all three offers, explanations, scores and local rule summaries. Retrieval scores represent text similarity only.
- `POST /generate-notice` takes those same invoice and breakdown fields plus the full `analysis` from step two. Choose `selected_option_id`, `recipient_role` (buyer, seller, msefc) and `format` (markdown, text, json). Defaults are highest score with display order breaking ties, buyer and Markdown. The UI requires explicit selection. Supply both party names before drafting. Print or save as PDF via the browser.
- Both later steps validate calculations against the supplied as-of date and current rate. The notice step also verifies the offers, rule text and scores. This checks internal consistency, not document authenticity. Recalculate older responses if the schema or rate changes. The supplier always maps to `seller` and the billed customer to `buyer`. Changing the notice recipient preserves those roles. Version 0.6.0 binds both names to the calculation and analysis. Re-run upload or review before reusing an older response. The UI requires a matching `confirmed_roles` pair. For existing API clients, unchanged parties can still proceed without explicit confirmation. A detected inversion relative to `extracted_roles` needs fresh confirmation. Both fields are supplied by the client and provide no identity authentication.
- JSON errors use `detail`. HTTP 400 indicates malformed input, 413 a size limit, 415 a non-PDF upload media type, 422 unreadable or inconsistent data, 503 a busy reader and 500 an unexpected failure. The API accepts one invoice and assumes INR for unmarked totals. JSON requests are limited to 256 KiB. The browser waits up to 90 seconds per request. Requests are stateless and can be retried.
- Unknown JSON fields and boolean amounts or rates return 422. A manual case uses `extraction_method="manual"`. The breakdown and analysis carry `invoice_number`. After a change, review and compare again. This checks consistency within a stateless request. It cannot authenticate the original PDF.
- Future invoice or acceptance dates set `preview_only` on the breakdown. The UI requires a correction. API previews retain the three option IDs with zero proposed amounts, no payment schedule and a date-review message.

### Optional OCR and deployment limits

PyMuPDF reads native text first. It groups horizontal cells and uses coordinates for side-by-side party blocks. A page where image boxes cover more than one quarter of the page and the text lacks an apparent amount triggers the optional local OCR path. This heuristic can miss faint, cropped, vector or badly encoded text. Password-protected or ambiguous documents need a clean export.

Leave `ENABLE_OCR=0` on Render Free. There is no OCR installation in the pip dependencies or build command. To test in an adequately provisioned environment, verify `tesseract --list-langs` includes `eng`, set `ENABLE_OCR=1` and restart. The reader handles up to two scan pages in grayscale at up to 2200 pixels per side. Alignment and all Tesseract calls share a four-second budget per page. The isolated reader has a 12-second timeout and a 320 MiB address-space cap per process on Linux. These are guardrails, not an aggregate RAM guarantee. Missing or failed OCR gives a 422 with guidance. Use the original searchable PDF or OCR a straight 300 dpi scan locally and confirm the total and dates are selectable. Verify every OCR digit and party manually.

Before recognition, the reader samples up to 8,000 dark pixels on a thumbnail. It scores how tightly ink lines up in rows across both axes, testing whole degrees up to ±6° and refining in 0.2° steps. Small tilts require a 3% improvement over a straight axis. Optional Tesseract `osd` data helps distinguish upside-down text. Without it, or when orientation detection fails, the reader can still try both directions. An empty result or mean word confidence below 50/100 triggers one opposite-direction attempt. If both fail the reader requests a better copy. These thresholds are heuristics. Coordinates refer to the original upload and OCR fields still need review in the workbench.

### How extraction works

The parser validates complete currency fields with Indian or international grouping and up to two decimals. It accepts INR, Rs., ₹ and unmarked labelled totals. A label, currency and number can span multiple lines. Principal and outstanding balances take precedence over net payable amounts, then invoice or grand totals, then generic totals, amount fields and isolated currency values. The last equally ranked candidate wins. The response exposes `amount_source` and `extraction_notes` for review. Identifiers, tax rows and ambiguous bare numbers are excluded from the fallback. A zero outstanding balance or a missing positive principal returns HTTP 422. Multiple invoice numbers require separate uploads.

Offline GSTIN checks cover ordinary PAN-based 15-character values with state/territory codes 01–38 (including legacy codes) or 97, entity code, fixed Z and base-36 check digit. Starting at the left, multiply the first 14 digit values by alternating factors 1 and 2. Add quotient and remainder of each product divided by 36. The final digit is the negative sum modulo 36. Udyam uses the UDYAM-AA-00-0000000 shape and an allow-list of state abbreviations. These checks detect some transcription errors. They do not verify PAN, a live registration, district allocation, eligibility, ownership or government records. Ambiguous names or dates need review.

### Review payload example

Merge these optional fields into `extracted_data` when calling `/review-case`. Use amounts in rupees with at most two decimal places, and percentages with up to six decimals. Use the actual party names when confirming. Never deduct an adjustment from an already reduced balance. If you change the amount to the original gross total, set `amount_source` to `"entered amount"`.

```json
{
  "seller": "Lotus Works",
  "buyer": "Delta Tools",
  "confirmed_roles": {"seller":"Lotus Works","buyer":"Delta Tools"},
  "invoice_date": "2024-01-16",
  "amount": 11000,
  "amount_source": "entered amount",
  "disputed_amount": 1000,
  "payments": [
    {"kind":"payment","date":"2024-02-11","amount":2500},
    {"kind":"credit","date":"2024-02-21","amount":1500}
  ],
  "bank_rate_percent": 4,
  "rate_periods": [{"effective_from":"2024-02-21","bank_rate_percent":8}]
}
```

The dates and rates are test inputs. The API accepts up to 48 adjustments and 48 rate changes, disallows future events and duplicate rate dates, and rejects deductions above gross. If the undisputed principal reaches zero the estimator retains accrued interest but stops further accrual. The proposal engine requests separate review of interest-only claims.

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

**Section 16.** Estimate as of the current date in India at upload or review. T is the last day with unpaid undisputed principal, capped at today. An adjustment clearing principal on a given date stops accrual at the end of the previous day. Days overdue = max(0, T − D), or zero if there was never any undisputed principal. Disputed principal is excluded throughout. Each payment or credit goes to principal at the beginning of its date. Check this allocation assumption against the relevant agreement.

- A zero payable or explicit paid-in-full status blocks extraction. For `amount_basis="balance"`, the reported net amount is used throughout and earlier accrual may be understated. Enter the original gross amount and dated adjustments to reconstruct the history. Identical date, type and amount entries are blocked. Combine verified separate matching entries into one total.
- A settled invoice with no accrued interest cannot generate proposals. Cleared principal with positive accrued interest permits **interest-only** discussion, subject to checking the interest remains unpaid. A fully disputed remaining balance requires reconciliation. The number of instalments is capped at the number of available paise.

- Remaining balance = gross − payments − credits. Undisputed principal = remaining balance − disputed amount.
- Configured bank rate defaults to an illustrative 6.75%. A supplied initial rate replaces it. The latest dated rate effective on each segment start then takes precedence. Verify historical RBI notifications. No live lookup is made.
- Split each monthly interval at dates of payments, credits and rate changes. For each segment of s days in a month of L days, charge `(outstanding undisputed principal + interest at previous rest) × 3 × B / 1200 × s / L` while principal remains. A new segment is not a rest. Only at the anniversary is accrued interest added to the next month's interest base. The ledger records inclusive dates, principal, rested interest, source, rate and unrounded segment charges. Sum with Decimal precision 40 and round half up once at the end. JSON ledger entries are numeric display values.
- In the example, through 31 March 2024 the February segments span 10, 10 and 9 days. Interest is INR 219.54 and the total on INR 6,000 undisputed principal is INR 6,219.54. The public API runs to today. The fixed example is reproduced by `tests/test_workbench.py`.

With constant principal and rate, the formula simplifies to

```text
P = unpaid principal
B = applicable annual RBI bank rate in percentage points
r = 3 × B / 1200
m = completed calendar month anniversaries of D through T
d = days from the latest anniversary (or D) to T
L = days between that anniversary and the next one
I = round_half_up(P × ((1 + r)^m × (1 + r × d/L) − 1), 2)
total = P + I
```

Anniversaries use the original day of D, clamped to each month end. For a 31 January 2024 deadline the next rests are 29 February and 31 March. At B = 4%, P = INR 10,000, interest on those dates is INR 100 and INR 201. The estimate uses Decimal arithmetic and rounds interest once to paise. The partial-month convention is a modelling choice.

**Settlement and Section 18.** All offers retain principal. The first two are example negotiating terms inherited from this MVP. No rule mandates these discounts or dates. Let H be the included interest, rounded half up to whole paise.

| Option | H | Proposed timing |
| --- | --- | --- |
| fast-track-waiver | I/2 | One payment within 15 days of agreement |
| structured-installments | 2I/3 | Every 30 days from day 30 through day 30 × n |
| msefc-samadhaan | I | Full claim for discussion, no payment date guaranteed |

For instalments divide total paise by n. The first remainder payments get one extra paisa. Each must be positive. A reference to the MSEFC may lead to conciliation and, if unsuccessful, arbitration. The Section 18(5) 90-day decision period runs from reference and is not a collection promise. Further interest after T is excluded.

The **fairness score** measures interest split symmetry alone. With W = I − H, the score is `round_half_up(100 × (I − abs(H − W)) / I)` to the nearest integer. If I is zero all offers score 100. For INR 300 of interest the scores are 100, 67 and 0. Full recovery scoring zero means an entirely one-sided allocation of interest, with no judgment on the validity of the claim. The API returns the maximum as the headline and the UI and Notice JSON show the selected score. The separate `risk_level` is a delay band only. Zero days is low, 1–45 medium, above 45 high. The 45-day benchmark uses one maximum written credit window for comparison. It does not extend D or predict outcomes.

## Document review and advisory tools

The interest service and settlement formulas remain the sole financial authority. The notice route replays the ledger and comparison, including invoice identity, parties, offer details and citations. The advisory layer cannot change them. Model responses are never merged into an invoice or sent to the calculator.

| Setting | Default | Effect |
| --- | --- | --- |
| `ENABLE_LAYOUT` | 1 | Match extracted values to native words or local OCR coordinates. Disabling this skips optional location matching. |
| `ENABLE_OCR` | 0 | Use the existing locally installed English Tesseract executable on likely scans. |
| `ENABLE_HYBRID_RAG` | 1 | Use the bundled dense projection and BM25. Set to 0 for local TF-IDF with lexical checks. |
| `ENABLE_TRIAGE_MODEL` | 1 | Use bundled logistic regression. Set to 0 for keyword and quantity rules. |
| `ENABLE_VLM`, `VLM_MODEL` | 0, empty | Allow vision cross-checks only on multipart requests with `use_vision=true`. |
| `ENABLE_COPILOT`, `COPILOT_MODEL` | 0, empty | Allow a constrained wording choice only on notice requests with `use_copilot=true`. |
| `AI_BASE_URL`, `AI_API_KEY` | empty | Server-controlled OpenAI-compatible API root, including any required `/v1`, and optional bearer credential. |

Flags use 1 or 0. External providers require a configured model name and HTTPS, except HTTP on loopback for development. The gateway appends `/chat/completions`, requests JSON, rejects redirects, uses an eight-second socket timeout and caps responses at 64 KiB. `GET /capabilities` describes configuration only. It neither returns credentials nor probes providers. The browser exposes separate opt-ins. Enabling a provider on a public deployment lets clients request billable work. First restrict access, enforce quotas, review data processing and obtain permission. Render needs no new dependencies, model downloads or keys.

### Step 1 · Review the original

The UI submits `review_document=true` to `/upload-case`. The additive `document_review` object contains per-field evidence, `review_fields`, mode and warnings. A page is one-based. A bbox is [left, top, right, bottom] in 0–1 page coordinates from the top left. Unknown locations return null. Matches are limited to 3,000 words per page and may point to another instance of a repeated value.

- Located text scores at most 0.95. Unlocated values and ambiguous totals score 0.55. OCR is capped at 0.75. These are review heuristics. No calibrated accuracy is implied.
- Scores below 0.80, conflicting identity evidence, e-way documents and unassigned GSTINs require review. A flagged upload has no estimate. Check the original, correct any fields and send the extracted object with `fields_confirmed=true` to `/review-case`. Reconfirm after changes. Legacy upload clients omitting both switches retain the original estimate behaviour. All confirmations are stateless and client-supplied.
- Vision sends up to two page images, including any personal data visible on them. Suggestions require valid page coordinates and a field allow-list. Disagreements appear separately from editable values. A scan with only model evidence returns 422 with suggestions when available. Use **Enter manually** to review those suggestions. No model-only claim is created.

### Step 2 · Check the evidence

`POST /research` accepts `{"query":"धारा 16 में ब्याज कैसे लगता है?"}`. Each hit carries English and Hindi notes, source, URL, section, kind, chunk ID, score and abstention flag. An abstention returns no citations and an explanation. The [12 bilingual summaries](app/data/legal.json) cover MSMED provisions reproduced in the Mahakali Foods judgment, historical RBI guidance, and two Council matters as reported in Supreme Court decisions. The linked transcripts are secondary reproductions. The Jaipur order was set aside. These are research notes, with no claim of complete or current coverage.

Search combines BM25-style term saturation (35%), cosine similarity in a 10-dimensional latent semantic space (30%), query coverage (25%) and keyword support (10%). Explicit section matches receive a score of 0.9 plus 10% of that result. A lexical evidence gate, minimum 0.30 and a relative cut at 90% of the best score suppress weak matches. Recognised section anchors survive the relative cut. The scores indicate relevance only. Before ranking, search screens for unsupported sections, selected unrelated laws, tenancy and consumer credit, and requests for live or dated bank rates. Section 16 can explain a multiplier but cannot supply a historical RBI rate. These filters are heuristic. Research queries and triage suggestions never become authoritative notice citations.

`POST /triage` accepts `{"kind":"challan","text":"Ordered 70 received 55","available":["purchase_order"]}`. Supported kinds are `challan`, `reply` and `objection`. Enter a redacted excerpt separately from private Step 1 notes. The service classifies it with a 2,048-feature character and word model trained on 92 authored examples. Weak scores below 0.40 fall back to rules. Separate rules check comparable delivery counts, unit-price differences, explicit negatives and timing requests. They recognise selected Hindi number words from zero to twenty and mixed-language receipt descriptions. A matching count suppresses a predicted shortage. A timing or price tag never posts a financial adjustment. A timing request (`delay_tactic`) carries no finding of intent. The checklist subtracts documents marked as available. All six labels, including `other`, are advisory.

### Step 2 · Reconcile supporting records

Open **Match purchase, delivery & payment records** after comparing offers. Use one invoice and a single unit of measure. Enter the invoice quantity and printed PO reference from the original. Add the supporting records manually or import UTF-8 CSV up to 64 KB. The template uses these columns. This example is fictional.

```csv
type,reference,date,amount,quantity,invoice_number,po_reference,seller_gstin,buyer_gstin
po,PO-7,2024-01-02,5000.00,10,,,,
challan,DC-1,2024-01-06,3000.00,6,DEMO-5,PO-7,,
challan,DC-2,2024-01-07,2000.00,4,DEMO-5,PO-7,,
payment,TX-1,2024-01-20,1250.00,,DEMO-5,,,
credit,CN-1,2024-01-24,150.00,,DEMO-5,,,
```

Use positive plain INR amounts with at most two decimal places and quantities with up to three. The `type` and `reference` columns are required. Other columns can be omitted. Keep fields that do not apply empty. Record references preserve leading zeroes. The invoice keeps its original PDF/manual input flow. The app takes structured data from supporting documents, with no automatic PO, challan or bank PDF parsing.

- `POST /reconcile/import` accepts `{"text":"type,reference,amount\npayment,TX-1,1250.00"}` and returns editable records. The browser appends rows only after the whole import passes validation. It accepts at most one PO, 48 challans and 48 entries in a single case.
- `POST /reconcile` accepts the same `extracted_data` and `interest_breakdown` as analysis, plus the `supporting_documents` object below. The server verifies the case and requires the exact same invoice number, including a null number on an unnumbered case. A different number printed on a supporting record is a discrepancy. For matching references only, spaces and case are normalised, preserving punctuation and leading zeroes.
- `POST /generate-notice` accepts the same optional supporting object. The server recomputes the result before export. The returned metadata, Case JSON and Notice JSON include `reconciliation`. Markdown, text and the formatted notice retain the approved language and figures. Only the advisory result is exported, not the entire supporting dataset. The editor does not receive these records.
- A missing or null payment ledger means unknown. An empty array explicitly confirms no postings. Dated payments and credits are grouped separately by kind and day, then compared to the verified entries in Step 1. No imports post adjustments. A balance-only invoice needs original gross evidence before totals can be compared.
- Supply PO and delivery amounts on the same gross tax basis and for the exact invoiced scope. Unpriced challans can be checked on quantity alone. Totals are withheld for deliveries or postings with reused references, conflicting links or future dates. Dates suggesting an advance, PO revision or unusual acceptance sequence prompt review. No finding determines liability.
- Confidence describes the consistency of the supplied records only. Findings, uncertain transcriptions or no comparable fields give low confidence. Missing evidence with some comparisons gives medium confidence. Complete agreement on the tested fields gives high confidence. These labels do not authenticate documents. Changing Step 1 invalidates the previous comparison. Changing invoice identity clears the supporting records on successful review.

Example supporting object for a case numbered `DEMO-5` with just one delivery.

```json
{
  "invoice_number": "DEMO-5",
  "invoice_quantity": "10",
  "invoice_po_reference": "PO-7",
  "purchase_order": {"reference": "PO-7", "date": "2024-01-02", "amount": "5000.00", "quantity": "10"},
  "challans": [{"reference": "DC-3", "date": "2024-01-07", "quantity": "10", "invoice_number": "DEMO-5", "po_reference": "PO-7"}],
  "payment_ledger": [{"kind": "payment", "reference": "TX-1", "date": "2024-01-20", "amount": "1250.00", "invoice_number": "DEMO-5", "uncertain": true}]
}
```


### Step 3 · Verify the draft

English drafts and Hindi discussion text use the same server-side dates, rounded amounts, roles and selected option. Each overdue draft includes a bilingual trade-off brief. The optional editor receives a limited ledger snapshot, role, approved text choices and legal notes. It receives no party names, invoice number, uploaded pixels or private statements. It selects an opening and the emphasis of a paired brief. The post-generation verifier checks ordered money, dates, section mentions, other numbers, ordered citation IDs and exact approved text. Any unsupported wording, malformed response or provider failure selects the local template and reports warnings under `verification`. Only trusted server strings are rendered. Verified here means consistency with the recomputed case and approved sources. It gives no assurance of legal entitlement, registry status or document authenticity.

## Reproduce the development and held-out benchmarks

```sh
# Original development run, JSON on stdout
python -m evals.run --repeat 5
# Offline JSON and Markdown for both splits, including scan trials
python -m evals.run --split all --ocr --repeat 1 --stable --output-dir /tmp/msme-odr-evals
```

Select `dev`, `heldout` or `all`. With `--output-dir` the runner writes `report.json` and `report.md`. Omit `--stable` for p95 timing. Stable output excludes latency and records the split digest and settings. Use the same dependency versions, OCR executable and English language data for comparisons. External providers are disabled and any attempt to open their transport fails the run. Neither split trains a model.

- The [development set](evals/fixtures.json) retains six synthetic invoice layouts, 27 questions including two de-identified public case paraphrases, and 18 synthetic excerpts. These cases informed earlier tuning. The optional scan run also rasterises the six invoices at 150 dpi.
- The [held-out set](evals/heldout.json) was written separately for the frozen v0.7.0 models. It includes eight document scenarios, 20 search questions and 24 classification excerpts. It exercises text corruption, conflicting totals, role traps, mixed Hindi and English, near-domain questions and genuine raster rotations at 90 and 180 degrees. Without `--ocr` the two rotated cases are explicitly skipped. With `--ocr`, failed OCR counts as missed fields. No real customer or pilot data is represented.
- The loader rejects normalised held-out duplicates against development and training text, duplicate examples within the holdout and repeated labelled invoice identities. Keep related variants in the same split. If a case informs tuning, move it to development and replace it before claiming unseen performance.

### Scoring and errors

Confusion matrices use expected labels as rows. Precision is TP / (TP + FP), recall is TP / (TP + FN), and F1 is 2TP / (2TP + FP + FN). Undefined ratios are null. Macro scores average six triage labels with undefined terms counted as zero. Micro scores pool counts.

- Field precision covers annotated slots. A wrong value counts as a false positive and a false negative. A missing value is a false negative. A rejected document misses every labelled field, even when it was correctly held for review. Ambiguous invoice totals are deliberately unscored for amount. Rejecting or flagging those cases is measured separately. Drafting uses labelled inputs with known amounts to isolate numeric checks from extraction.
- Top-source recall counts first-choice matches among answerable queries. Precision includes sources returned for unsupported questions. Abstention is the positive class for the separate answer/abstain matrix. Citation agreement checks accepted IDs and metadata against the local corpus. It cannot validate legal accuracy.
- Each failure includes category, case, expected and observed values. Multiple checks can fail on one case. Fallback misses are recorded separately. Repeats affect nearest-rank p95 timing only. PDF generation, browser latency, cold starts and local compute costs are outside the reported provider charges.

### v0.8.0 comparison against `5f634a1`

The same synthetic `heldout` split ran before and after the changes with Tesseract 5.5.0 and English language data. The failures informed these rules. Treat these numbers as regression checks. Independent validation requires a fresh split.

| Check | Before | After | Change in percentage points |
|---|---:|---:|---:|
| Fields on rotated scans | 0/10 | 10/10 | +100.0 |
| All labelled fields | 20/37 | 30/37 | +27.0 |
| Triage accuracy | 14/24 | 24/24 | +41.7 |
| Triage macro F1 | 62.2% | 100.0% | +37.8 |
| Abstention recall | 8/10 | 10/10 | +20.0 |
| Abstention precision | 8/8 | 10/10 | 0.0 |
| Top source on answerable questions | 10/10 | 10/10 | 0.0 |
| Accepted citations returned | 10/12 | 10/10 | +16.7 |
| Required review or rejection | 5/5 | 5/5 | 0.0 |

The two rotated scans are 90° and 180°. The [scan regressions](tests/test_scan_orientation.py) test 270° and tilted pages separately. The corrupted text slice remains at 3/10 fields. The reader rejects a corrupted amount and misses two damaged labels on another invoice. The rules-only triage fallback still misses three of 24 examples. The model weights, sources, examples and scoring are unchanged.

To rebuild the small JSON weights in a separate training environment with the project dependencies, install `numpy==2.3.5` and `scikit-learn==1.8.0` and run `python -m evals.train`. Retrain after changing the corpus or features. Training reads only `app/data/legal.json` and `app/data/triage.json`. The runtime uses the Python standard library for model inference.

### Known limitations

- Clean synthetic scans are easier than rotated, noisy, multilingual and handwritten originals. Evidence scores need calibration on independently labelled documents.
- The corpus has no live law updates or authoritative collection of Council orders. Have qualified counsel verify the source and the draft. Registry, eligibility, rate history and filing checks remain manual.
- Short excerpts, mixed objections, indirect phrasing and unfamiliar terminology can lead to wrong labels or missed citations. There is no validated prediction of recovery, settlement rate or case outcome.
- External providers are optional. The automated suite exercises the wire format and verifier with simulated responses. Validate the selected models, costs, privacy and latency separately before enabling them.


On the bundled development set, hybrid retrieval found the expected first source for 17 of 18 answerable questions. TF-IDF found 15. The trained classifier plus rules matched 18 of 18 labels, compared with 16 for rules alone. The system abstained on all nine unsupported questions and one answerable Hindi question.

## Verification

Run from the repository root in an activated development environment.

```sh
python -m pytest -q
python tests/test_deploy_smoke.py
python tests/test_day3_flow.py
ruff check app scripts tests evals
node --check frontend/app.js
```

Expect 362 passing tests with English Tesseract installed (optional OCR tests skip when the executable is absent), two PASS lines, no Ruff findings and no Node output. With a server running, check real Chromium at desktop and mobile widths.

```sh
python -m pip install playwright
python -m playwright install chromium
python scripts/check_ui.py http://127.0.0.1:8000
```

Alternatively set `CHROMIUM_PATH` to an installed Chromium executable. Expect five PASS lines covering 1280px and 390px, both written-terms scenarios and manual recovery with failed secondary exports. The checks cover failed upload, 422 and 500 retries at all steps, field corrections, comparison, keyboard selection, Markdown and JSON, clipboard copy, exports, print mode and one page navigation. Use localhost or HTTPS for clipboard access.

## Render checklist

1. Connect `mayankraj0508/msme-odr` branch `main` at the repository root. Apply `render.yaml` or confirm the existing service has equivalent settings. Verify the deployed commit in the Render dashboard. An existing manual service may ignore Blueprint changes.
2. Build with `pip install -r requirements.txt` on Python 3.12.14. Start with `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. The Procfile uses the same command. Set the health path to `/health`.
3. Keep `ENABLE_OCR=0` unless the installation and resource budget are verified. Set `RBI_BANK_RATE_PERCENT` to a verified value before relying on estimates. Leave `ALLOWED_ORIGINS` empty for same-origin use or supply comma-separated exact browser origins. Render’s RENDER_EXTERNAL_URL is always included when set. The Blueprint lists `https://msme-odr.onrender.com`. Avoid wildcard access. Local overrides can go in an untracked `.env` file.
4. After a successful build and deploy, run the checks below. Expect HTTP 200 throughout, JS and CSS media types, version 0.8.0 and all five browser PASS lines. Allow for a cold start.

```sh
base=https://msme-odr.onrender.com
for path in / /health /docs /ui /app.js /styles.css /capabilities; do
  curl -fsS -o /dev/null -w "$path %{http_code} %{content_type}\n" "$base$path"
done
curl -fsS "$base/"
python scripts/check_ui.py "$base"
```

The reader runs one time-limited subprocess at a time per worker with a Linux memory cap. The app does not store cases in a database. Multipart handling may spool data to temporary storage and upload responses contain extracted invoice text. CORS is not access control. Before accepting confidential invoices, review logging and retention, access controls, rate limits, resource isolation and the applicable PyMuPDF licence. Use synthetic invoices for public testing.
