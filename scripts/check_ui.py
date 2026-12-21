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
    expect(page.locator("#upload-btn")).to_be_enabled()
    expect(page.locator("#analyze-btn")).to_be_disabled()
    expect(page.locator("#notice-btn")).to_be_disabled()
    page.fill("#buyer-stance", "Can clear in instalments")
    page.set_input_files(
        "#invoice-file",
        {"name": "blank.pdf", "mimeType": "application/pdf", "buffer": b"%PDF-invalid"},
    )
    page.click("#upload-btn")
    expect(page.locator("#upload-error")).to_contain_text("422", timeout=20_000)
    assert page.locator("#invoice-file").input_value().endswith("blank.pdf")
    page.set_input_files("#invoice-file", SAMPLE)
    page.click("#upload-btn")
    expect(page.locator("#invoice-facts")).to_contain_text("INV-2026-0412", timeout=20_000)
    expect(page.locator("#buyer-stance")).to_have_value("Can clear in instalments")
    expect(page.locator("#upload-error")).to_be_hidden()
    for code in (422, 500):
        fail_once(page, "upload-case", code)
        page.click("#upload-btn")
        expect(page.locator("#upload-error")).to_contain_text(str(code))
        expect(page.locator("#invoice-facts")).to_contain_text("INV-2026-0412")
        assert page.locator("#invoice-file").input_value().endswith(SAMPLE.name)

    page.locator("#review-panel summary").click()
    expect(page.get_by_label("Supplier", exact=True)).to_have_value("Sharma Precision Works")
    expect(page.get_by_label("Buyer", exact=True)).to_have_value("Bharat Auto Components Pvt Ltd")
    page.get_by_label("Supplier", exact=True).fill("North Precision Works")
    page.fill("#review-amount", "250000.75")
    page.fill("#review-buyer", "Buyer & Partner")
    for code in (422, 500):
        fail_once(page, "review-case", code)
        page.click("#review-btn")
        expect(page.locator("#review-error")).to_contain_text(str(code))
        expect(page.locator("#review-amount")).to_have_value("250000.75")
        expect(page.locator("#review-buyer")).to_have_value("Buyer & Partner")
        expect(page.locator("#analyze-btn")).to_be_disabled()
    page.click("#review-btn")
    expect(page.locator("#invoice-facts")).to_contain_text("2,50,000.75")
    page.fill("#installments", "7")
    for code in (422, 500):
        fail_once(page, "analyze-dispute", code)
        page.click("#analyze-btn")
        expect(page.locator("#analyze-error")).to_contain_text(str(code))
        expect(page.locator("#installments")).to_have_value("7")
        expect(page.locator("#buyer-stance")).to_have_value("Can clear in instalments")
        expect(page.locator("#invoice-facts")).to_contain_text("Buyer & Partner")
    page.click("#analyze-btn")
    expect(page.locator(".option-card")).to_have_count(3)
    expect(page.locator("#notice-btn")).to_be_disabled()
    page.locator(".option-card").nth(1).press("Enter")
    page.click("#notice-btn")
    expect(page.locator("#notice-body")).to_contain_text("Section 18")
    expect(page.locator("#notice-meta")).to_contain_text("structured-installments")
    expect(page.locator("#notice-subject")).to_contain_text(
        "North Precision Works to Buyer & Partner"
    )
    expect(page.locator("#notice-body h1")).to_contain_text(
        "North Precision Works to Buyer & Partner"
    )
    expect(page.locator("#notice-body")).to_contain_text(
        "Addressed to the buyer, Buyer & Partner, at the request of the supplier, North Precision Works."
    )
    expect(page.locator("#notice-body li")).to_contain_text(
        ["Supplier: North Precision Works", "Buyer: Buyer & Partner"]
    )
    for code in (422, 500):
        fail_once(page, "generate-notice", code)
        page.click("#notice-btn")
        expect(page.locator("#notice-error")).to_contain_text(str(code))
        expect(page.locator("#notice-sheet")).to_be_visible()
        expect(page.locator("#notice-body")).to_contain_text("Buyer & Partner")
        expect(page.locator(".option-card.selected")).to_have_attribute(
            "data-option-id", "structured-installments"
        )
    page.select_option("#notice-format", "json")
    expect(page.locator("#notice-sheet")).to_be_hidden()
    page.select_option("#recipient-role", "seller")
    page.click("#notice-btn")
    expect(page.locator("#notice-sheet")).to_be_visible()
    draft = json.loads(page.locator("#notice-body").inner_text())
    assert draft["recipient_role"] == "seller"
    assert draft["selected_option"]["installment_count"] == 7
    assert draft["subject"].endswith("— North Precision Works")
    assert (
        draft["addressee"].strip()
        == "To the supplier, North Precision Works, regarding payment by Buyer & Partner."
    )
    assert draft["invoice"]["seller"] == "North Precision Works"
    assert draft["invoice"]["buyer"] == "Buyer & Partner"
    assert "not an award" in draft["disclaimer"]
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator(".option-card").first.click()
    expect(page.locator("#notice-sheet")).to_be_hidden()
    page.fill("#installments", "6")
    expect(page.locator("#notice-btn")).to_be_disabled()
    page.check("#written-agreement")
    expect(page.locator("#analyze-btn")).to_be_disabled()
    assert navigations == [BASE + "/ui"], navigations
    assert not errors, errors
    assert ("GET", "/app.js") in requests and ("GET", "/styles.css") in requests
    posts = [path for method, path in requests if method == "POST"]
    assert posts == (
        ["/upload-case"] * 4
        + ["/review-case"] * 3
        + ["/analyze-dispute"] * 3
        + ["/generate-notice"] * 4
    ), posts
    print(f"PASS {width}px, 3 steps, corrections, 422/500 retries, Markdown and JSON, no reload")
    page.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        for width in (1280, 390):
            check(browser, width)
        browser.close()
