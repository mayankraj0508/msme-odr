"""Offline challenge set. Repeat timing trials without inflating the accuracy denominator."""

import argparse
import json
import math
import os
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

import pymupdf

from app.schemas import (
    DisputeAnalyzeRequest,
    EvidenceRequest,
    InvoiceData,
    NoticeGenerateRequest,
)
from app.services.interest import calculate_interest
from app.services.models import DATA
from app.services.notice import build_notice
from app.services.parser import parse_invoice_pdf
from app.services.rag import search
from app.services.settlement import analyze_settlement
from app.services.triage import classify
from app.services.vlm_parser import inspect_document

FIXTURES = Path(__file__).with_name("fixtures.json")
OFFLINE = {
    "ENABLE_OCR": "0",
    "ENABLE_VLM": "0",
    "ENABLE_COPILOT": "0",
    "ENABLE_LAYOUT": "1",
    "ENABLE_HYBRID_RAG": "1",
    "ENABLE_TRIAGE_MODEL": "1",
}


def pdf(item, scan=False):
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((36, 70), item["text"], fontsize=13)
        if item.get("right"):
            page.insert_text((320, 70), item["right"], fontsize=13)
        if not scan:
            return doc.tobytes()
        with pymupdf.open() as raster:
            raster.new_page().insert_image(
                page.rect, stream=page.get_pixmap(dpi=150).tobytes("png")
            )
            return raster.tobytes(deflate=True)


def extract(content):
    try:
        invoice = parse_invoice_pdf(content)
    except ValueError:
        return {}
    inspect_document(invoice, invoice._document)
    return invoice.model_dump(mode="json")


def draft_set(values):
    # Gold case inputs isolate drafting errors from upstream extraction failures.
    invoice = InvoiceData(**values, bank_rate_percent=5.25)
    breakdown = calculate_interest(invoice, date(2025, 5, 1))
    case = {"extracted_data": invoice, "interest_breakdown": breakdown}
    analysis = analyze_settlement(DisputeAnalyzeRequest(**case))
    for option in analysis.settlement_options:
        draft = build_notice(
            NoticeGenerateRequest(**case, analysis=analysis, selected_option_id=option.id)
        )
        yield draft, option, breakdown


def consistent(draft, option, b):
    def amounts(s):
        return [v.replace(",", "") for v in re.findall(r"₹([\d,]+\.\d{2})", s)]

    expected = [f"{b.accrued_interest:.2f}", f"{option.total_payable:.2f}"]
    if option.interest_forgone:
        expected.append(f"{option.interest_forgone:.2f}")
    summary = [expected[1], f"{b.principal:.2f}", f"{option.interest_payable:.2f}"]
    return (
        amounts(draft.brief["en"]) == amounts(draft.brief["hi"]) == expected
        and amounts(draft.language["hi_case"]) == summary
        and all(
            re.findall(r"\d{4}-\d{2}-\d{2}", draft.brief[k])
            == [str(b.payment_deadline), str(b.as_of)]
            for k in ("en", "hi")
        )
        and all(draft.brief[k] in draft.body for k in ("en", "hi"))
    )


def p95(values):
    return round(sorted(values)[math.ceil(0.95 * len(values)) - 1], 3)


def measure(repeat, ocr):
    fixtures = json.loads(FIXTURES.read_text(encoding="utf8"))
    rows = {r["id"]: r for r in json.loads((DATA / "legal.json").read_text(encoding="utf8"))}
    counts = defaultdict(lambda: [0, 0])
    timings = defaultdict(list)
    misses = []

    def check(metric, ok, case):
        counts[metric][0] += int(ok)
        counts[metric][1] += 1
        if not ok:
            misses.append([metric, case])

    def timed(name, func, *args):
        for _ in range(repeat):
            start = perf_counter()
            answer = func(*args)
            timings[name].append(1000 * (perf_counter() - start))
        return answer

    for item in fixtures["invoices"]:
        fields = timed("pdf_layout", extract, pdf(item))
        for key, value in item["expected"].items():
            ok = fields.get(key) == value
            check("fields", ok, item["id"] + "/" + key)
            check("field." + key, ok, item["id"])
        if ocr:
            with patch.dict(os.environ, ENABLE_OCR="1"):
                scanned = timed("ocr_layout", extract, pdf(item, scan=True))
            for key, value in item["expected"].items():
                check("scan_fields", scanned.get(key) == value, item["id"] + "/" + key)
        for d, o, b in timed(
            "ledger_and_three_drafts", lambda values: list(draft_set(values)), item["expected"]
        ):
            check("bilingual_numbers", consistent(d, o, b), item["id"] + "/" + o.id)
    queries = fixtures["queries"] + [(r["query"], r["gold"]) for r in fixtures["anonymized_public"]]
    with patch.dict(os.environ, ENABLE_HYBRID_RAG="0", ENABLE_TRIAGE_MODEL="0"):
        for q, gold in queries:
            if gold:
                hits = search(q)["citations"]
                check("baseline_tfidf_top1", bool(hits) and hits[0].chunk_id == gold[0], q)
        for kind, text, gold in fixtures["triage"]:
            check(
                "baseline_rule_triage",
                classify(EvidenceRequest(text=text, kind=kind))["label"] == gold,
                text,
            )
    for q, gold in queries:
        result = timed("search", search, q)
        hits = result["citations"]
        if gold:
            check("top1", bool(hits) and hits[0].chunk_id == gold[0], q)
        if result["abstention_flag"]:
            check("abstention_precision", not gold, q)
        if not gold:
            check("abstention_recall", result["abstention_flag"], q)
        for hit in hits:
            row = rows.get(hit.chunk_id, {})
            faithful = (
                hit.chunk_id in gold
                and hit.content == row.get("en")
                and hit.hindi == row.get("hi")
                and hit.section == row.get("section")
                and hit.source
                == row.get(
                    "source", "MSMED Act 2006 · summary of text reproduced in Mahakali Foods"
                )
                and hit.url
                == row.get(
                    "url",
                    "https://www.latestlaws.com/latest-caselaw/2022/october/2022-latest-caselaw-860-sc/",
                )
            )
            check("citation_faithfulness", faithful, [q, hit.chunk_id])
    for kind, text, gold in fixtures["triage"]:
        result = timed("triage", classify, EvidenceRequest(text=text, kind=kind))
        check("triage", result["label"] == gold, [text, result["label"]])
    return {
        "mode": "offline",
        "repeats": repeat,
        "correct_total": dict(counts),
        "p95_ms": {name: p95(t) for name, t in timings.items()},
        "p95_external_api_usd": 0,
        "misses": misses,
    }


def run(repeat=1, ocr=False):
    if repeat < 1:
        raise ValueError("repeat must be positive")
    with (
        patch.dict(os.environ, OFFLINE),
        patch(
            "app.services.gateway.build_opener",
            side_effect=AssertionError("Unexpected external request"),
        ) as transport,
    ):
        result = measure(repeat, ocr)
        result["provider_requests"] = transport.call_count
        return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument(
        "--ocr",
        action="store_true",
        help="Score synthetic scanned copies using local Tesseract. OCR failures count as misses.",
    )
    args = parser.parse_args()
    print(json.dumps(run(args.repeat, args.ocr), ensure_ascii=False, indent=2))
