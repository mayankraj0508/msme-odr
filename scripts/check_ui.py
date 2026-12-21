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


def check(browser, width):
    page = browser.new_page(viewport={"width": width, "height": 900})
    errors = []
    navigations = []
    requests = []
    page.on("pageerror", lambda err: errors.append(str(err)))
    page.on("framenavigated", lambda frame: navigations.append(frame.url))
    page.on("request", lambda req: requests.append((req.method, urlsplit(req.url).path)))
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
    page.click("#analyze-btn")
    expect(page.locator(".option-card")).to_have_count(3)
    expect(page.locator("#notice-btn")).to_be_disabled()
    page.locator(".option-card").nth(1).press("Enter")
    page.click("#notice-btn")
    expect(page.locator("#notice-body")).to_contain_text("Section 18")
    expect(page.locator("#notice-meta")).to_contain_text("structured-installments")
    page.select_option("#notice-format", "json")
    expect(page.locator("#notice-sheet")).to_be_hidden()
    page.select_option("#recipient-role", "seller")
    page.click("#notice-btn")
    expect(page.locator("#notice-sheet")).to_be_visible()
    assert json.loads(page.locator("#notice-body").inner_text())["recipient_role"] == "seller"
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
    assert [path for method, path in requests if method == "POST"] == [
        "/upload-case",
        "/upload-case",
        "/analyze-dispute",
        "/generate-notice",
        "/generate-notice",
    ]
    print(f"PASS {width}px, retry, 3 steps, Markdown and JSON, no reload")
    page.close()


if __name__ == "__main__":
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=os.getenv("CHROMIUM_PATH"))
        for width in (1280, 390):
            check(browser, width)
        browser.close()
