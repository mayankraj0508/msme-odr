"""Exercise raster rotations without changing the evaluation fixtures or denominators."""

import json
import shutil
import subprocess

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services import pdf_text
from evals.run import FIXTURES, pdf

STANDARD = json.loads(FIXTURES.read_text(encoding="utf8"))["invoices"][0]
requires_ocr = pytest.mark.skipif(not shutil.which("tesseract"), reason="Optional English OCR")


@pytest.fixture(autouse=True)
def local_scan(monkeypatch):
    monkeypatch.setenv("ENABLE_OCR", "1")
    monkeypatch.setenv("ENABLE_LAYOUT", "1")
    monkeypatch.setenv("ENABLE_VLM", "0")


def read_scan(data):
    with pymupdf.open(stream=data) as doc:
        assert not doc[0].get_text().strip()
    response = TestClient(app).post(
        "/upload-case",
        files={"file": ("scan.pdf", data, "application/pdf")},
        data={"review_document": "true"},
    )
    result = response.raise_for_status().json()
    invoice = result["extracted_data"]
    assert invoice["extraction_method"] == "ocr"
    assert all(invoice[key] == value for key, value in STANDARD["expected"].items())
    assert {"amount", "invoice_number"} <= set(invoice["review_fields"])
    assert result["interest_breakdown"] is None
    return result["document_review"]["fields"]


@requires_ocr
@pytest.mark.parametrize("rotation", [90, 180, 270])
def test_rotated_invoice_preserves_roles_review_and_original_boxes(rotation):
    fields = read_scan(pdf({**STANDARD, "rotation": rotation}, scan=True))
    # Compare to the printed location, independent of the reader's deskew transform.
    with pymupdf.open(stream=pdf(STANDARD)) as doc:
        page = doc[0]
        box = page.search_for(STANDARD["expected"]["invoice_number"])[0]
        x = (box.x0 + box.x1) / (2 * page.rect.width)
        y = (box.y0 + box.y1) / (2 * page.rect.height)
    for _ in range(rotation // 90):
        x, y = y, 1 - x
    field = fields["invoice_number"]
    assert field["source"] == "ocr/mixed" and field["page"] == 1
    left, top, right, bottom = field["bbox"]
    assert 0 <= left < right <= 1 and 0 <= top < bottom <= 1
    assert ((left + right) / 2, (top + bottom) / 2) == pytest.approx((x, y), abs=0.01)


def tilted_invoice(degrees):
    with pymupdf.open(stream=pdf(STANDARD)) as src, pymupdf.open() as out:
        image = src[0].get_pixmap(matrix=pymupdf.Matrix(2, 2).prerotate(degrees))
        page = out.new_page(width=image.width / 2, height=image.height / 2)
        page.insert_image(page.rect, stream=image.tobytes())
        return out.tobytes(deflate=True)


@pytest.mark.parametrize("degrees,correction", [(3, -3), (-3.4, 3.4), (88, 92), (182, -2)])
def test_pre_ocr_alignment_without_tesseract(degrees, correction):
    with pymupdf.open(stream=tilted_invoice(degrees)) as doc:
        assert pdf_text._alignment(doc[0]) == pytest.approx(correction, abs=0.4)


@requires_ocr
def test_skew_and_quarter_turn_together():
    read_scan(tilted_invoice(88))


@requires_ocr
def test_optional_osd_data_missing(monkeypatch):
    run = subprocess.run

    def english_only(command, **kwargs):
        if "osd" in command:
            raise subprocess.CalledProcessError(1, command)
        return run(command, **kwargs)

    monkeypatch.setattr(subprocess, "run", english_only)
    with pymupdf.open(stream=pdf({**STANDARD, "rotation": 180}, scan=True)) as doc:
        text, _ = pdf_text._ocr(doc[0])
    assert STANDARD["expected"]["invoice_number"] in text


def test_ocr_timeout_does_not_restart_page_budget(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _: "tesseract")
    timeouts = []

    def timeout(command, **kwargs):
        timeouts.append(kwargs["timeout"])
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(subprocess, "run", timeout)
    with (
        pymupdf.open(stream=pdf(STANDARD, scan=True)) as doc,
        pytest.raises(pdf_text.InvoicePDFError, match="searchable PDF"),
    ):
        pdf_text._ocr(doc[0])
    assert len(timeouts) == 2 and timeouts[0] <= 1 and timeouts[1] < 4


def test_blank_raster_is_rejected_before_recognition():
    with pymupdf.open() as doc, pytest.raises(pdf_text.InvoicePDFError, match="searchable PDF"):
        pdf_text._alignment(doc.new_page())
