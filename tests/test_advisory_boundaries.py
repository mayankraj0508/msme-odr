"""Contrast cases for the v0.8.0 error slices, kept out of the scored datasets."""

import pytest

from app.schemas import EvidenceRequest
from app.services.rag import search
from app.services.triage import classify


@pytest.mark.parametrize("hybrid", ["0", "1"])
def test_no_citation_for_missing_rate_records_or_non_trade_interest(monkeypatch, hybrid):
    monkeypatch.setenv("ENABLE_HYBRID_RAG", hybrid)
    queries = (
        "Section 16 compound interest using the RBI rate on 2021-05-10",
        "Which RBI notification applied on 12/11/2022 under Section 16?",
        "Bank rate history for Section 16",
        "What is the RBI bank rate for Section 16?",
        "धारा १६ के अंतर्गत २०२० में दर क्या थी?",
        "रिज़र्व बैंक की दर २०१८ में क्या थी?",
        "Can a tenant owe Section 16 interest on late rent?",
        "धारा १६ में किराये पर चक्रवृद्धि ब्याज लगता है?",
        "Can I charge monthly compound interest on a personal loan?",
    )
    for query in queries:
        response = search(query)
        assert response["abstention_flag"] and response["citations"] == [], query
        assert response["reason"].startswith("Outside the local sources"), query


@pytest.mark.parametrize(
    "query,source",
    [
        ("MSMED Act 2006 Section 16 compound interest at three times the bank rate", "act-16"),
        ("How do bank rate changes affect interest calculations?", "act-16"),
        ("What is the rate of interest for delayed payments under Section 16?", "act-16"),
        ("धारा १६ में बैंक दर का गुणा कैसे करें?", "act-16"),
        ("Historical RBI circular on flow of credit in 2007", "rbi-2007"),
    ],
)
def test_supported_rules_and_circular_still_return_sources(query, source):
    result = search(query)
    assert not result["abstention_flag"]
    assert result["citations"][0].chunk_id == source


@pytest.mark.parametrize(
    "text,expected",
    [
        ("The moisture is beyond tolerance", "quality_dispute"),
        ("Ten bags were missing from this shipment", "short_supply"),
        ("नोटिस की तामील सही नहीं हुई", "procedural_objection"),
        ("Improper service of notice", "procedural_objection"),
        ("करार में दाम कम थे", "rate_mismatch"),
        ("Charged at ₹59.50 per kg instead of ₹55", "rate_mismatch"),
        ("Quotation lists 80 per bag, bill shows 85", "rate_mismatch"),
        ("Please wait for the receivables to clear", "delay_tactic"),
        ("Grant an extension of three weeks", "delay_tactic"),
    ],
)
def test_indirect_objection_cues_are_advisory_with_or_without_model(monkeypatch, text, expected):
    for enabled in ("0", "1"):
        monkeypatch.setenv("ENABLE_TRIAGE_MODEL", enabled)
        result = classify(EvidenceRequest(text=text))
        assert result["label"] == expected
        assert result["advisory_only"] and result["missing_evidence"]
        assert ("timing_request_only_no_intent_inferred" in result["flags"]) == (
            expected == "delay_tactic"
        )
        if enabled == "0":
            assert result["score"] is None


@pytest.mark.parametrize(
    "text",
    [
        "बिल में बारह, मगर आठ ही मिले",
        "Invoice में १२, लेकिन ८ आए",
        "30 bags on paper but 25 at site",
        "Only 4 boxes arrived, requested 10 boxes",
    ],
)
def test_comparable_counts_support_a_shortage(text):
    result = classify(EvidenceRequest(text=text, kind="challan"))
    assert result["label"] == "short_supply" and "quantity_difference" in result["flags"]
    assert result["score"] is None and "signed_challan" in result["missing_evidence"]


@pytest.mark.parametrize(
    "text",
    [
        "Ordered 58 pieces, received 58 pieces",
        "Ordered 50 bags, delivered 51 bags",
        "Ordered 20 kg, received 10 cartons",
        "Ordered 12.50 units, received 9",
        "Ordered 11/04/2023, delivered 10/05/2023",
        "Ordered 10 units, received 6 units, received 4 units",
        "No bags were missing",
        "दाम कम नहीं हैं",
        "Charged at 190 per kg instead of 190.00",
        "We need an extension of two weeks for the warranty",
    ],
)
def test_no_dispute_from_equal_ambiguous_or_negated_evidence(text):
    result = classify(EvidenceRequest(text=text))
    assert result["label"] == "other"
    assert "quantity_difference" not in result["flags"]
    assert not result["research"]["citations"]


def test_count_match_does_not_erase_explicit_damage():
    result = classify(EvidenceRequest(text="Ordered 12 units, received 12 units, three damaged"))
    assert result["label"] == "quality_dispute"
    assert "quantity_difference" not in result["flags"]
