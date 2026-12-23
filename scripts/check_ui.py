"""Run against a listening server with Playwright and Chromium installed."""

import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

import pymupdf
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000").rstrip("/")
SAMPLE = ROOT / "sample_overdue_invoice.pdf"


def fail_once(page, path, code):
    # Inject one failed response in the browser only. Retries hit the actual API.
    def failure(route):
        if code == 422:
            route.fulfill(
                status=422,
                json={"detail": [{"loc": ["body", "amount"], "msg": "Check the amount"}]},
            )
        else:
            route.fulfill(status=500, content_type="text/html", body="<h1>Temporary error</h1>")

    page.route("**/" + path, failure, times=1)


def check(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 900})
    errors = []
    navigations = []
    requests = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("framenavigated", lambda frame: navigations.append(frame.url))
    page.on("request", lambda req: requests.append((req.method, urlsplit(req.url).path)))
    page.set_default_timeout(95_000)
    expect.set_options(timeout=25_000)
    page.goto(BASE + "/ui", timeout=120_000)

    def fits():
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width

    def retry(path, button, code):
        fail_once(page, path, code)
        page.click(button)
        expect(page.locator("#error")).to_contain_text(str(code))

    expect(page.locator("#choose")).to_be_enabled()
    expect(page.locator("#analyze-btn")).to_be_disabled()
    expect(page.locator("#notice-btn")).to_be_disabled()
    page.click("#hi")
    expect(page.locator("#title")).to_have_text("विलंबित भुगतान का समाधान")
    fits()
    page.click("#en")
    page.set_input_files(
        "#invoice-file",
        {"name": "broken.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-broken"},
    )
    page.click("#upload-btn")
    expect(page.locator("#error")).to_contain_text("422")
    assert page.locator("#invoice-file").input_value().endswith("broken.pdf")
    page.set_input_files("#invoice-file", SAMPLE)
    page.click("#upload-btn")
    expect(page.locator("#review-invoice_number")).to_have_value("INV-2026-0412")
    expect(page.locator("#error")).to_be_hidden()
    expect(page.get_by_label("Supplier", exact=True)).to_have_value("Sharma Precision Works")
    expect(page.get_by_label("Buyer", exact=True)).to_have_value("Bharat Auto Components Pvt Ltd")
    expect(page.locator("#seller_gstin")).to_have_text("Checksum failed")
    expect(page.locator("#udyam_number")).to_have_text("Format matches")
    expect(page.locator("#compare-hint")).to_contain_text("Confirm both roles")
    expect(page.locator("#assumptions")).to_contain_text("Using invoice date")
    expect(page.locator("#assumptions")).to_contain_text("not fetched live")
    page.fill("#review-seller", " ")
    expect(page.locator("#compare-hint")).to_contain_text("Enter both")
    page.fill("#review-seller", "bharat  auto components pvt ltd")
    expect(page.locator("#compare-hint")).to_contain_text("must be different")
    page.fill("#review-seller", "Sharma Precision Works")
    page.click("#compare-hint button")
    expect(page.locator("#confirm")).to_be_focused()
    page.check("#confirm")
    expect(page.locator("#review-btn")).to_be_disabled()
    expect(page.locator("#analyze-btn")).to_be_disabled()
    expect(page.locator("#field-badges")).to_contain_text("Page 1")
    page.check("#fields-confirm")
    expect(page.locator("#compare-hint")).to_be_hidden()
    expect(page.locator("#count")).to_have_text("0 / 5")
    for item in page.locator("aside input").all():
        item.check()
    expect(page.locator("#count")).to_have_text("5 / 5")
    expect(page.locator("#analyze-btn")).to_be_enabled()
    page.click("#swap")
    expect(page.locator("#review-seller")).to_have_value("Bharat Auto Components Pvt Ltd")
    expect(page.locator("#review-buyer_gstin")).to_have_value("07AABCS1234F1Z5")
    expect(page.locator("#confirm")).not_to_be_checked()
    expect(page.locator("#analyze-btn")).to_be_disabled()
    page.click("#swap")
    page.fill("#review-seller", "North Precision Works")
    page.fill("#review-buyer", "Buyer & Partner")
    page.fill("#review-seller_gstin", "27AAPFU0939F1ZV")
    page.fill("#review-amount", "250000.75")
    page.fill("#review-disputed_amount", "10000")
    page.locator("#adjust summary").click()
    page.click("#add-payment")
    page.fill('[name="date"]', "2024-03-30")
    page.fill('[name="amount"]', "12000")
    page.locator("#rates summary").click()
    page.fill("#review-bank_rate_percent", "4")
    page.click("#add-rate")
    page.fill('[name="effective_from"]', "2024-04-01")
    page.fill('[name="bank_rate_percent"]', "5.25")
    page.locator("#review-form details").last.locator("summary").click()
    page.fill("#installments", "7")
    page.fill("#buyer-stance", "Can clear in instalments")
    page.check("#confirm")
    expect(page.locator("#fields-confirm")).not_to_be_checked()
    page.check("#fields-confirm")
    page.click("#hi")
    fits()
    page.click("#en")
    for code in (422, 500):
        retry("upload-case", "#upload-btn", code)
        expect(page.locator("#review-buyer")).to_have_value("Buyer & Partner")
        assert page.locator("#invoice-file").input_value().endswith(SAMPLE.name)
        retry("review-case", "#review-btn", code)
        expect(page.locator("#review-amount")).to_have_value("250000.75")
        expect(page.locator("#confirm")).to_be_checked()
    page.click("#review-btn")
    expect(page.locator("#invoice-facts")).to_contain_text("2,38,000.75")
    expect(page.locator("#math")).to_contain_text("2,28,000.75")
    expect(page.locator("#math h3")).to_contain_text(["Section 15", "Section 16", "Section 18"])
    expect(page.locator("#math")).to_contain_text("TF-IDF")
    expect(page.locator("#math")).to_contain_text("No LLM")
    assert "`" not in page.inner_text("#math")
    expect(page.locator("#seller_gstin")).to_have_text("Checksum passes")
    fits()
    for code in (422, 500):
        retry("analyze-dispute", "#analyze-btn", code)
        expect(page.locator("#installments")).to_have_value("7")
        expect(page.locator("#buyer-stance")).to_have_value("Can clear in instalments")
    page.click("#analyze-btn")
    expect(page.locator(".option-card")).to_have_count(3)
    expect(page.locator("#notice-btn")).to_be_disabled()
    expect(page.locator("#draft-hint")).to_be_visible()
    page.click("#sources summary")
    expect(page.locator("#basis a")).to_have_count(3)
    page.fill("#query", "धारा 16")
    page.click("#research-btn")
    expect(page.locator("#results")).to_contain_text("act-16")
    page.fill("#query", "current RBI rate")
    page.click("#research-btn")
    expect(page.locator("#results")).to_contain_text("Outside the local sources")
    page.click("#evidence summary")
    page.select_option("#kind", "challan")
    page.fill("#excerpt", "Ordered 80 received 20")
    page.click("#triage-btn")
    expect(page.locator("#triage")).to_contain_text("Short delivery")
    expect(page.locator("#triage")).to_contain_text("signed challan")
    fits()
    page.click("#sources summary")
    page.click("#evidence summary")
    page.click("#reconcile summary")
    page.fill("#invoice-po", "PO-111")
    page.fill("#invoice-qty", "12")
    page.set_input_files(
        "#records-csv",
        {
            "name": "shipment.csv",
            "mimeType": "text/csv",
            "buffer": (
                b"type,reference,date,amount,quantity,invoice_number,po_reference\n"
                b"po,PO-111,2024-01-15,250000.75,12,,\n"
                b"challan,DC-123,2024-02-01,250000.75,10,INV-2026-0412,PO-111\n"
            ),
        },
    )
    expect(page.locator("#record-list fieldset")).to_have_count(2)
    page.click("#add-entry")
    page.fill("[data-record=entry] [name=reference]", "PAY-919")
    page.fill("[data-record=entry] [name=invoice_number]", "INV-2026-0412")
    page.fill("[data-record=entry] [name=amount]", "12000")
    page.fill("[data-record=entry] [name=date]", "2024-03-30")
    retry("reconcile", "#match-btn", 500)
    expect(page.locator("[data-record=entry] [name=reference]")).to_have_value("PAY-919")
    page.click("#match-btn")
    expect(page.locator("#match-results")).to_contain_text("partial deliveries")
    expect(page.locator("#match-results")).to_contain_text("Records to supply")
    page.click("#hi")
    expect(page.locator("#match-results")).to_contain_text("अंतर की जाँच")
    fits()
    page.click("#en")
    page.click("#reconcile summary")
    page.locator(".option-card").nth(1).press("Enter")
    expect(page.locator("#draft-hint")).to_be_hidden()
    fits()
    page.click("#notice-btn")
    expect(page.locator("#notice-body h1")).to_contain_text(
        "North Precision Works to Buyer & Partner"
    )
    expect(page.locator("#notice-body")).to_contain_text(
        "Addressed to the buyer, Buyer & Partner, at the request of the supplier, North Precision Works."
    )
    expect(page.locator("#notice-body li")).to_contain_text(
        ["Supplier: North Precision Works", "Buyer: Buyer & Partner"]
    )
    expect(page.locator("#notice-body")).to_contain_text("Section 18")
    expect(page.locator("#notice-body")).to_contain_text("Undisputed principal: ₹2,28,000.75")
    expect(page.locator("#notice-body h2[lang=hi]")).to_have_text("प्रस्ताव का सार")
    expect(page.locator("#verification")).to_contain_text("Ledger figures")
    expect(page.locator("#notice-body")).to_contain_text("act-16")
    assert "`" not in page.inner_text("#notice-body")
    assert "structured-installments" not in page.inner_text("#notice-meta")
    page.click("#hi")
    fits()
    page.click("#raw")
    raw = page.locator("#notice-body pre").inner_text()
    expect(page.locator("#match-summary")).to_contain_text("रकम नहीं बदली")
    assert "PAY-919" not in raw and "partial deliveries" not in raw
    assert raw.startswith("# ") and "North Precision Works" in raw
    page.click("#en")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
    page.click("#copy")
    expect(page.locator("#copy-feedback")).to_contain_text("Markdown copied")
    assert page.evaluate("navigator.clipboard.readText()").strip() == raw.strip()
    for button in ("#download", "#json"):
        with page.expect_download() as d:
            page.click(button)
        content = d.value.path().read_text()
        assert "INV-2026-0412" in d.value.suggested_filename
        if button == "#download":
            assert content.strip() == raw.strip()
        else:
            data = json.loads(content)
            report = data["reconciliation"]
            assert report["advisory_only"] and report["missing_evidence"]
            assert any(f["code"] == "quantity_mismatch" for f in report["findings"])
            assert data["interest_breakdown"]["principal"] == 228000.75
            assert "raw_text_preview" not in data["extracted_data"]
            assert "Can clear in instalments" not in content
            assert data["registry_verified"] is False and "not an award" in data["disclaimer"]
    page.click("#preview")
    page.emulate_media(media="print")
    expect(page.locator("nav")).to_be_hidden()
    expect(page.locator("#notice-body")).to_be_visible()
    page.emulate_media(media="screen")
    page.click("#step3 .back")
    for code in (422, 500):
        retry("generate-notice", "#notice-btn", code)
        expect(page.locator(".option-card.selected")).to_have_attribute(
            "data-option-id", "structured-installments"
        )
        page.locator("nav button").last.click()
        expect(page.locator("#notice-body")).to_contain_text("Buyer & Partner")
        page.click("#step3 .back")
    page.select_option("#notice-format", "json")
    expect(page.locator("nav button").last).to_be_disabled()
    page.select_option("#recipient-role", "seller")
    page.click("#notice-btn")
    expect(page.locator("#notice-body pre")).to_be_visible()
    draft = json.loads(page.locator("#notice-body").inner_text())
    assert draft["reconciliation"] == report
    assert draft["calculation_audit"] == data["interest_breakdown"]
    with page.expect_download() as notice:
        page.click("#notice-download")
    assert json.loads(notice.value.path().read_text())["reconciliation"] == report
    expect(page.locator("#preview")).to_be_enabled()
    page.emulate_media(media="print")
    with pymupdf.open(stream=page.pdf(format="A4"), filetype="pdf") as printed:
        text = " ".join(sheet.get_text() for sheet in printed)
        assert "legal review" in text and "calculation_audit" not in text
        assert "Copy Markdown" not in text and "Draft conciliation proposal" in text
    page.emulate_media(media="screen")
    expect(page.locator("#original")).to_have_attribute("aria-pressed", "true")
    page.click("#preview")
    expect(page.locator("#notice-body h1")).to_contain_text("North Precision Works")
    page.click("#original")
    expect(page.locator("#notice-body pre")).to_contain_text("calculation_audit")
    assert (
        draft["invoice"]["seller"] == "North Precision Works"
        and draft["invoice"]["buyer"] == "Buyer & Partner"
    )
    assert "not an award" in draft["disclaimer"]
    fits()
    page.click("#step3 .back")
    page.click("#reconcile summary")
    page.fill("[data-record=challan] [name=quantity]", "12")
    expect(page.locator("#match-results")).to_contain_text("Compare again")
    expect(page.locator("nav button").last).to_be_disabled()
    page.click("#match-btn")
    expect(page.locator("#match-results")).to_contain_text("Records to supply")
    expect(page.locator("#match-results")).not_to_contain_text("partial deliveries")
    page.locator(".option-card").first.click()
    expect(page.locator("nav button").last).to_be_disabled()
    page.click("#step2 .back")
    page.fill("#review-buyer", "Corrected name")
    expect(page.locator("#confirm")).not_to_be_checked()
    expect(page.locator("#notice-btn")).to_be_disabled()
    expect(page.locator("#analyze-btn")).to_be_disabled()
    assert navigations == [BASE + "/ui"], navigations
    assert not errors, errors
    assert ("GET", "/app.js") in requests and ("GET", "/styles.css") in requests
    posts = [path for method, path in requests if method == "POST"]
    assert posts.count("/upload-case") == 4 and posts.count("/review-case") == 6
    assert posts.count("/analyze-dispute") == 3 and posts.count("/generate-notice") == 5, posts
    print(
        f"PASS {width}px, EN/HI, role guard, adjustments, 422/500 retries, 3 offers, reconciliation, notices, exports, print, no reload"
    )
    page.close()


def check_terms(browser):
    """Use the API suite's exact invoice in Chromium and exercise both deadline paths."""
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.set_default_timeout(95_000)
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE + "/ui", timeout=120_000)
    page.click("#sample")
    expect(page.locator("#sample-note")).to_contain_text("fictional GSTINs")
    expect(page.locator("#review-invoice_number")).to_have_value("INV-2026-0412")
    page.reload()
    # The disabled OCR path must explain how to recover, even in Hindi.
    page.click("#hi")
    with pymupdf.open() as blank:
        blank.new_page()
        page.set_input_files(
            "#invoice-file",
            {"name": "empty.pdf", "mimeType": "application/pdf", "buffer": blank.tobytes()},
        )
    page.click("#upload-btn")
    expect(page.locator("#error")).to_contain_text("300 dpi")
    expect(page.locator("#error")).to_contain_text("OCR")
    page.click("#en")
    page.set_input_files("#invoice-file", ROOT / "tests" / "fixtures" / "INV-2026-041.pdf")
    page.click("#upload-btn")
    expect(page.locator("#review-invoice_number")).to_have_value("INV-2026-041")
    expect(page.locator("#sample-note")).to_be_hidden()
    expect(page.locator("#analyze-btn")).to_be_disabled()
    expect(page.locator("#review-agreement")).to_be_checked()
    expect(page.locator("#count")).to_have_text("0 / 5")
    page.check("#confirm")
    for written, deadline in [(False, "2026-05-16"), (True, "2026-06-15")]:
        page.set_checked("#review-agreement", written)
        if page.is_visible("#fields-confirm"):
            page.check("#fields-confirm")
        expect(page.locator("#confirm")).to_be_checked()
        with page.expect_response(BASE + "/review-case") as reviewed:
            page.click("#analyze-btn")
        audit = reviewed.value.json()
        assert audit["payment_deadline"] == deadline and audit["roles_confirmed"]
        assert audit["principal"] == 250000
        expect(page.locator("#options progress")).to_have_count(3)
        expect(page.locator("#notice-btn")).to_be_disabled()
        chosen = page.locator(".option-card", has_text="Scheduled repayment")
        chosen.click()
        expect(chosen).to_have_attribute("aria-pressed", "true")
        with page.expect_response(BASE + "/generate-notice") as result:
            page.click("#notice-btn")
        draft = result.value.json()
        assert draft["selected_option_id"] == "structured-installments"
        assert "₹" in draft["language"]["hi_case"] and "INR" not in draft["language"]["hi_case"]
        expect(page.locator("#notice-body h1")).to_contain_text(
            "Mithila Packaging Works to Kalinga Industrial Supply Pvt Ltd"
        )
        expect(page.locator("#notice-body")).to_contain_text("Section 15 deadline: " + deadline)
        expect(page.locator("#notice-body")).to_contain_text("not an award")
        expect(page.locator("#math h3").first).to_contain_text(deadline)
        assert page.locator("tr.rest").count() == audit["full_months"]
        assert page.locator("tr.partial").count() == int(audit["remaining_days"] > 0)
        with page.expect_download() as download:
            page.click("#json")
        case = json.loads(download.value.path().read_text())
        option = case["analysis"]["settlement_options"][1]
        assert (
            case["interest_breakdown"] == audit
            and case["extracted_data"]["has_written_agreement"] == written
        )
        assert case["selected_option_id"] == option["id"]
        assert sum(option["installments_paise"]) == round(option["total_payable"] * 100)
        print(
            f"PASS INV-2026-041 written={written} deadline={deadline} as_of={audit['as_of']} days={audit['days_overdue']} interest={audit['accrued_interest']:.2f} scheduled={option['total_payable']:.2f}"
        )
        if not written:
            page.locator("nav button").first.click()
    # Simulate a blocked clipboard without changing browser permissions.
    page.evaluate("Object.defineProperty(navigator, 'clipboard', {value: undefined})")
    page.click("#copy")
    expect(page.locator("#copy-feedback")).to_contain_text("selected")
    assert page.evaluate("getSelection().toString()").startswith("# Conciliation notice")
    assert not errors, errors
    page.close()


def check_manual_print_and_exports(browser):
    page = browser.new_page(viewport={"width": 390, "height": 844})
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(BASE + "/ui", timeout=120_000)

    def printed():
        with pymupdf.open(stream=page.pdf(format="A4"), filetype="pdf") as pdf:
            return " ".join(sheet.get_text() for sheet in pdf)

    expect(page.locator("#step-hint")).to_contain_text("Step 2")
    expect(page.locator("#step-hint")).to_contain_text("Step 3")
    page.set_input_files(
        "#invoice-file",
        {"name": "scan.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-bad"},
    )
    page.click("#upload-btn")
    expect(page.locator("#error")).to_contain_text("422")
    page.click("#manual")
    expect(page.locator("#error")).to_be_hidden()
    expect(page.locator("#source")).to_contain_text("Entered manually")
    for key, value in [
        ("seller", "North Works"),
        ("buyer", "Delta Ltd"),
        ("invoice_number", "DEMO/25"),
        ("invoice_date", "2024-01-16"),
        ("amount", "10000"),
    ]:
        page.fill("#review-" + key, value)
    expect(page.locator("#compare-hint")).to_contain_text("Confirm both roles")
    page.check("#confirm")
    assert "North Works" in printed()
    page.click("#analyze-btn")
    expect(page.locator("#step2")).to_be_visible()
    expect(page.locator("#step-hint")).to_contain_text("Step 3")
    page.click("#reconcile summary")
    page.click("#add-po")
    page.fill("[data-record=po] [name=reference]", "HIDDEN-PO-22")
    preview = printed()
    assert "Prompt payment" in preview and "HIDDEN-PO-22" not in preview
    page.locator(".option-card").first.click()

    def fail_markdown(route):
        if route.request.post_data_json["format"] == "markdown":
            route.fulfill(status=503, json={"detail": "Preview unavailable"})
        else:
            route.continue_()

    page.route("**/generate-notice", fail_markdown)
    for fmt in ("json", "text"):
        page.select_option("#notice-format", fmt)
        page.click("#notice-btn")
        expect(page.locator("#notice-body pre")).to_contain_text("North Works")
        expect(page.locator("#export-status")).to_contain_text("still download")
        expect(page.locator("#preview")).to_be_disabled()
        expect(page.locator("#step-hint")).to_be_hidden()
        assert "North Works" in printed()
        for button in ("#notice-download", "#json"):
            with page.expect_download() as download:
                page.click(button)
            item = download.value
            assert item.suggested_filename.startswith("DEMO-25-")
            content = item.path().read_text()
            if button == "#json":
                data = json.loads(content)
                assert data["case_id"] == data["analysis"]["invoice_number"] == "DEMO/25"
                assert data["extracted_data"]["extraction_method"] == "manual"
            elif fmt == "json":
                assert json.loads(content)["invoice"]["invoice_number"] == "DEMO/25"
                assert item.suggested_filename.endswith("notice.json")
            else:
                assert "North Works" in content and item.suggested_filename.endswith(".txt")
        if fmt == "json":
            page.click("#step3 .back")
    page.unroute("**/generate-notice", fail_markdown)
    page.click("#retry-markdown")
    page.click("#preview")
    expect(page.locator("#notice-body h1")).to_contain_text("DEMO/25")
    page.locator("nav button").first.click()
    page.fill("#review-invoice_number", "DEMO/26")
    expect(page.locator("nav button").last).to_be_disabled()
    assert not errors, errors
    page.close()
    print("PASS manual recovery, prerequisite hints, print all steps, primary exports and retry")


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        for width in (1280, 390):
            check(browser, width)
        check_terms(browser)
        check_manual_print_and_exports(browser)
        browser.close()
