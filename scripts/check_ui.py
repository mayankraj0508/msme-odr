"""Run against a listening server with Playwright and Chromium installed."""

import json
import os
import sys
from pathlib import Path
from urllib.parse import urlsplit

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
    page.set_default_timeout(30_000)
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
    page.click("#hi")
    fits()
    page.click("#raw")
    raw = page.locator("#notice-body pre").inner_text()
    assert raw.startswith("# ") and "North Precision Works" in raw
    page.click("#en")
    page.context.grant_permissions(["clipboard-read", "clipboard-write"], origin=BASE)
    page.click("#copy")
    assert page.evaluate("navigator.clipboard.readText()").strip() == raw.strip()
    for button in ("#download", "#json"):
        with page.expect_download() as d:
            page.click(button)
        content = d.value.path().read_text()
        if button == "#download":
            assert content.strip() == raw.strip()
        else:
            data = json.loads(content)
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
    assert (
        draft["invoice"]["seller"] == "North Precision Works"
        and draft["invoice"]["buyer"] == "Buyer & Partner"
    )
    assert "not an award" in draft["disclaimer"]
    fits()
    page.click("#step3 .back")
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
        f"PASS {width}px, EN/HI, role guard, adjustments, 422/500 retries, 3 offers, notices, exports, print, no reload"
    )
    page.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        for width in (1280, 390):
            check(browser, width)
        browser.close()
