"""Offline challenge set. Repeat timing trials without inflating the accuracy denominator."""

import argparse
import hashlib
import json
import math
import os
import re
import unicodedata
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
from evals.report import Evaluation, save

FIXTURES = Path(__file__).with_name("fixtures.json")
HELDOUT = FIXTURES.with_name("heldout.json")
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
            rotation = item.get("rotation", 0)
            width, height = page.rect.width, page.rect.height
            if rotation in (90, 270):
                width, height = height, width
            target = raster.new_page(width=width, height=height)
            target.insert_image(
                target.rect, rotate=rotation, stream=page.get_pixmap(dpi=150).tobytes("png")
            )
            return raster.tobytes(deflate=True)


def extract(content):
    try:
        invoice = parse_invoice_pdf(content)
    except ValueError as exc:
        return {"_error": str(exc)}
    report = inspect_document(invoice, invoice._document)
    return {**invoice.model_dump(mode="json"), "_review": bool(report.review_fields)}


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


def validate_splits(dev, heldout, training):
    """Reject normalized duplicates across splits and repeated invoice identities."""

    def key(text):
        return "".join(
            c
            for c in unicodedata.normalize("NFKC", text).casefold()
            if not unicodedata.category(c).startswith(("P", "Z", "C"))
        )

    def cases(group):
        return [
            *[key(t) for _, t, _ in group["triage"]],
            *[key(q) for q, _ in group["queries"]],
            *[key(q["query"]) for q in group["anonymized_public"]],
            *[key(i["text"] + i.get("right", "")) for i in group["invoices"]],
        ]

    test = cases(heldout)
    train = {key(t) for group in training.values() for t in group}
    if set(test) & (set(cases(dev)) | train) or len(set(test)) != len(test):
        raise ValueError("Duplicate example in held-out split")
    for field in ("id", "invoice_number"):
        values = [
            i.get(field, i["expected"].get(field))
            for group in (dev, heldout)
            for i in group["invoices"]
        ]
        populated = [x for x in values if x]
        if len(set(populated)) != len(populated):
            raise ValueError("Duplicate invoice identity across splits")


def measure(repeat, ocr, split):
    if split not in ("dev", "heldout"):
        raise ValueError("Choose dev or heldout")
    dev, heldout, training = [
        json.loads(p.read_text(encoding="utf8")) for p in (FIXTURES, HELDOUT, DATA / "triage.json")
    ]
    validate_splits(dev, heldout, training)
    fixtures = dev if split == "dev" else heldout
    metrics = Evaluation()
    rows = {r["id"]: r for r in json.loads((DATA / "legal.json").read_text(encoding="utf8"))}
    counts = defaultdict(lambda: [0, 0])
    timings = defaultdict(list)
    misses = []

    def check(metric, ok, case):
        counts[metric][0] += int(ok)
        counts[metric][1] += 1
        if not ok:
            misses.append([metric, case])
            if metric.startswith("baseline_"):
                metrics.fail("baseline_miss", case[0], case[1], case[2])

    def timed(name, func, *args):
        for _ in range(repeat):
            start = perf_counter()
            answer = func(*args)
            timings[name].append(1000 * (perf_counter() - start))
        return answer

    for item in fixtures["invoices"]:
        rotated = bool(item.get("rotation"))
        if rotated and not ocr:
            metrics.skipped.append(item["id"] + " (requires --ocr)")
            continue
        modes = ["scan"] if rotated else ["native"]
        if split == "dev" and ocr:
            modes.append("scan")
        for mode in modes:
            scan = mode == "scan"
            with patch.dict(os.environ, ENABLE_OCR="1" if scan else "0"):
                fields = timed("ocr_layout" if scan else "pdf_layout", extract, pdf(item, scan))
            metrics.invoice(item, fields, mode)
            for key, value in item["expected"].items():
                ok = fields.get(key) == value
                check("scan_fields" if scan else "fields", ok, item["id"] + "/" + key)
                check(("scan_field." if scan else "field.") + key, ok, item["id"])
            if item.get("must_review"):
                check(
                    "safe_review",
                    bool(
                        fields.get("_error") or (fields.get("_review") and not item.get("reject"))
                    ),
                    item["id"],
                )
        if "amount" not in item["expected"]:
            continue
        for d, o, b in timed(
            "ledger_and_three_drafts", lambda values: list(draft_set(values)), item["expected"]
        ):
            name = item["id"] + "/" + o.id
            ok = consistent(d, o, b)
            check("bilingual_numbers", ok, name)
            if not ok:
                metrics.fail(
                    "numeric_drift",
                    name,
                    {"total": o.total_payable, "deadline": str(b.payment_deadline)},
                    d.brief,
                )
    queries = fixtures["queries"] + [(r["query"], r["gold"]) for r in fixtures["anonymized_public"]]
    with patch.dict(os.environ, ENABLE_HYBRID_RAG="0", ENABLE_TRIAGE_MODEL="0"):
        for q, gold in queries:
            if gold:
                hits = search(q)["citations"]
                check(
                    "baseline_tfidf_top1",
                    bool(hits) and hits[0].chunk_id == gold[0],
                    [q, gold[0], hits[0].chunk_id if hits else "abstain"],
                )
        for kind, text, gold in fixtures["triage"]:
            prediction = classify(EvidenceRequest(text=text, kind=kind))["label"]
            check("baseline_rule_triage", prediction == gold, [text, gold, prediction])
    for q, gold in queries:
        result = timed("search", search, q)
        hits = result["citations"]
        metrics.query(q, gold, hits, result["abstention_flag"])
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
            if not faithful:
                metrics.fail("citation_mismatch", q, gold, hit.chunk_id)
    for kind, text, gold in fixtures["triage"]:
        result = timed("triage", classify, EvidenceRequest(text=text, kind=kind))
        predicted = result["label"]
        metrics.triage.append((gold, predicted))
        check("triage", predicted == gold, [text, predicted])
        if predicted != gold:
            metrics.fail("triage_confusion", text, gold, predicted)
    return {
        "mode": "offline",
        "split": split,
        "ocr": ocr,
        "fixture_sha256": hashlib.sha256(
            (FIXTURES if split == "dev" else HELDOUT).read_bytes()
        ).hexdigest(),
        **metrics.summary(),
        "repeats": repeat,
        "correct_total": dict(counts),
        "p95_ms": {name: p95(t) for name, t in timings.items()},
        "p95_external_api_usd": 0,
        "misses": misses,
    }


def run(repeat=1, ocr=False, split="dev", stable=False):
    if split == "all":
        return {"splits": {name: run(repeat, ocr, name, stable) for name in ("dev", "heldout")}}
    if repeat < 1:
        raise ValueError("repeat must be positive")
    with (
        patch.dict(os.environ, OFFLINE),
        patch(
            "app.services.gateway.build_opener",
            side_effect=AssertionError("Unexpected external request"),
        ) as transport,
    ):
        result = measure(repeat, ocr, split)
        if stable:
            result.pop("p95_ms")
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
    parser.add_argument("--split", choices=("dev", "heldout", "all"), default="dev")
    parser.add_argument("--output-dir", type=Path, help="Write report.json and report.md")
    parser.add_argument("--stable", action="store_true", help="Exclude runtime-dependent latencies")
    args = parser.parse_args()
    result = run(args.repeat, args.ocr, args.split, args.stable)
    if args.output_dir:
        save(result, args.output_dir)
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
