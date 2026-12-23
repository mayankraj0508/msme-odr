"""Regression checks for the held-out protocol, scores, and paired report files."""

import json
import os
from collections import Counter
from types import SimpleNamespace

import pymupdf
import pytest

from app.services.models import DATA
from evals.report import LABELS, Evaluation, confusion, markdown, prf, save
from evals.run import FIXTURES, HELDOUT, pdf, run, validate_splits


def load(path):
    return json.loads(path.read_text(encoding="utf8"))


def test_split_isolation_and_synthetic_coverage():
    dev, hold, train = load(FIXTURES), load(HELDOUT), load(DATA / "triage.json")
    validate_splits(dev, hold, train)
    assert set(Counter(k for _, _, k in hold["triage"])) == set(LABELS)
    assert any("invoice" in q and "में" in q for q, _ in hold["queries"])
    assert {i["slice"] for i in hold["invoices"]} >= {
        "conflicting_totals",
        "rotated_scan",
        "ocr_noise",
    }
    assert all(
        gold_id in {r["id"] for r in load(DATA / "legal.json")}
        for _, ids in hold["queries"]
        for gold_id in ids
    )


@pytest.mark.parametrize("source", ["training", "dev", "identity", "self"])
def test_contamination_is_rejected(source):
    dev, hold, train = load(FIXTURES), load(HELDOUT), load(DATA / "triage.json")
    if source == "training":
        train["other"].append(hold["triage"][0][1].upper() + " ..")
    elif source == "dev":
        hold["queries"][0][0] = "  " + dev["queries"][0][0]
    elif source == "identity":
        hold["invoices"][0]["expected"]["invoice_number"] = dev["invoices"][0]["expected"][
            "invoice_number"
        ]
    else:
        hold["triage"].append(hold["triage"][0])
    with pytest.raises(ValueError, match="Duplicate"):
        validate_splits(dev, hold, train)


def test_rotated_pages_are_image_only_and_physically_rotated():
    for item in load(HELDOUT)["invoices"]:
        if not item.get("rotation"):
            continue
        with pymupdf.open(stream=pdf(item, scan=True), filetype="pdf") as doc:
            page = doc[0]
            assert not page.get_text().strip()
            assert len(page.get_images()) == 1
            transform = page.get_image_info()[0]["transform"]
            if item["rotation"] == 90:
                assert (
                    transform[0] == 0 and transform[1] != 0 and page.rect.width > page.rect.height
                )
            else:
                assert transform[0] < 0 and transform[3] < 0


def test_matrix_orientation_and_macro_vs_micro():
    scores = confusion([("a", "a"), ("a", "b"), ("a", "b"), ("b", "b")], ["a", "b"])
    assert scores["matrix"] == {"a": {"a": 1, "b": 2}, "b": {"a": 0, "b": 1}}
    assert scores["per_class"]["a"] == prf(1, 0, 2)
    assert scores["per_class"]["b"]["recall"] == 1
    assert scores["macro"]["precision"] == pytest.approx(2 / 3, abs=1e-6)
    assert scores["micro"]["precision"] == 0.5
    assert prf(0, 0, 0)["f1"] is None


def test_abstentions_have_correct_denominators_and_diagnostics():
    stats = Evaluation()
    hit = SimpleNamespace(chunk_id="act-15")
    stats.query("supported", ["act-15"], [hit], False)
    stats.query("wrong", ["act-16"], [hit], False)
    stats.query("unknown", [], [], True)
    stats.query("unsupported", [], [hit], False)
    stats.query("miss", ["act-16"], [], True)
    score = stats.summary()
    assert score["top1"] == prf(1, 2, 2)
    assert score["abstention"]["per_class"]["abstain"] == prf(1, 1, 1)
    assert score["failure_counts"] == {
        "false_abstention": 1,
        "unsupported_answer": 1,
        "retrieval_miss": 1,
    }
    with pytest.raises(ValueError):
        stats.query("impossible", [], [hit], True)


def test_bad_values_count_both_sides_and_unsafe_acceptance():
    stats = Evaluation()
    case = {
        "id": "one",
        "must_review": True,
        "expected": {"seller": "A", "buyer": "B", "amount": 1},
    }
    stats.invoice(case, {"seller": "A", "amount": 2}, "native")
    stats.invoice(case, {"_error": "unreadable"}, "scan")
    results = stats.summary()
    assert results["labelled_fields"] == prf(1, 1, 5)
    assert results["failure_counts"] == {
        "document_unreadable": 1,
        "unsafe_accept": 1,
        "field_wrong": 1,
        "field_missing": 1,
    }


def test_reproducible_offline_json_markdown_and_no_repeat_inflation(tmp_path, monkeypatch):
    monkeypatch.setenv("ENABLE_VLM", "1")
    monkeypatch.setenv("ENABLE_COPILOT", "1")
    once = run(1, False, "heldout", stable=True)
    twice = run(2, False, "heldout", stable=True)
    assert os.environ["ENABLE_VLM"] == os.environ["ENABLE_COPILOT"] == "1"
    assert once["provider_requests"] == 0 and len(once["skipped"]) == 2
    assert "p95_ms" not in once
    assert once == {**twice, "repeats": 1}
    assert len(once["fixture_sha256"]) == 64
    assert sum(sum(row.values()) for row in once["triage"]["matrix"].values()) == len(
        load(HELDOUT)["triage"]
    )
    assert len(once["failures"]) == sum(once["failure_counts"].values())
    assert all(f["category"] in once["taxonomy"] for f in once["failures"])
    save(once, tmp_path)
    assert load(tmp_path / "report.json") == once
    content = (tmp_path / "report.md").read_text(encoding="utf8")
    assert content == markdown(once)
    assert "Triage confusion matrix" in content and "Abstention confusion matrix" in content
    assert all(f["case"] in content for f in once["failures"])


def test_invalid_split_or_trial_count_rejected():
    with pytest.raises(ValueError):
        run(0)
    with pytest.raises(ValueError):
        run(split="train")
