"""Offline metrics. Counts refer to unique examples, independent of timing trials."""

import json
from collections import Counter
from statistics import mean

LABELS = (
    "quality_dispute",
    "short_supply",
    "rate_mismatch",
    "delay_tactic",
    "procedural_objection",
    "other",
)
TAXONOMY = {
    "field_missing": "Expected field absent on a readable document",
    "field_wrong": "Different field value, counted as both a miss and an extra prediction",
    "document_unreadable": "No extraction returned. Every labelled field counts as missed",
    "unsafe_accept": "An ambiguous document escaped review or a rejected case was accepted",
    "retrieval_miss": "Wrong first source on an answerable query",
    "false_abstention": "No answer to a supported query",
    "unsupported_answer": "Answered outside the annotated corpus boundary",
    "citation_mismatch": "Returned source or metadata outside the accepted evidence",
    "triage_confusion": "Wrong advisory classification",
    "numeric_drift": "Bilingual amounts or dates differ from verified case",
    "baseline_miss": "Incorrect fallback prediction, reported separately",
}


def ratio(a, b):
    return round(a / b, 6) if b else None


def prf(tp, fp, fn):
    return {
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "f1": ratio(2 * tp, 2 * tp + fp + fn),
    }


def confusion(pairs, labels):
    matrix = {label: dict.fromkeys(labels, 0) for label in labels}
    for actual, predicted in pairs:
        matrix[actual][predicted] += 1
    scores = {}
    for label, row in matrix.items():
        tp = row[label]
        scores[label] = prf(
            tp, sum(other[label] for other in matrix.values()) - tp, sum(row.values()) - tp
        )
    hits = sum(matrix[k][k] for k in labels)
    macro = {
        k: round(mean(s[k] or 0 for s in scores.values()), 6) for k in ("precision", "recall", "f1")
    }
    return {
        "matrix": matrix,
        "per_class": scores,
        "macro": macro,
        "micro": prf(hits, len(pairs) - hits, len(pairs) - hits),
    }


class Evaluation:
    def __init__(self):
        self.failures = []
        self.skipped = []
        self.triage = []
        self.abstention = []
        self.fields = Counter()
        self.top = Counter()
        self.slices = {}

    def fail(self, code, case, expected, observed):
        if code not in TAXONOMY:
            raise ValueError(code)
        self.failures.append(
            {"category": code, "case": case, "expected": expected, "observed": observed}
        )

    def invoice(self, item, result, mode):
        case = mode + "/" + item["id"]
        expected = item["expected"]
        missing = result.get("_error")
        if missing and expected:
            self.fail("document_unreadable", case, expected, missing)
        review = result.get("_review", False)
        if (item.get("reject") and not missing) or (
            item.get("must_review") and not (review or missing)
        ):
            self.fail(
                "unsafe_accept", case, "reject" if item.get("reject") else "review", "accepted"
            )
        counts = self.slices.setdefault(item.get("slice", mode), Counter())
        for k, value in expected.items():
            predicted = result.get(k)
            counts["total"] += 1
            if value == predicted:
                self.fields["tp"] += 1
                counts["correct"] += 1
            else:
                self.fields["fn"] += 1
                if predicted is not None:
                    self.fields["fp"] += 1
                if not missing:
                    self.fail(
                        "field_missing" if predicted is None else "field_wrong",
                        case + "/" + k,
                        value,
                        predicted,
                    )

    def query(self, case, gold, hits, abstain):
        pred = hits[0].chunk_id if hits else None
        if abstain != (pred is None):
            raise ValueError("Inconsistent retrieval result")
        self.abstention.append(
            ("answer" if gold else "abstain", "abstain" if abstain else "answer")
        )
        if gold and pred == gold[0]:
            self.top["tp"] += 1
            return
        if gold:
            self.top["fn"] += 1
        if pred:
            self.top["fp"] += 1
        if gold or pred:
            reason = (
                "false_abstention"
                if abstain
                else "retrieval_miss"
                if gold
                else "unsupported_answer"
            )
            self.fail(reason, case, gold[0] if gold else "abstain", pred or "abstain")

    def summary(self):
        return {
            "triage": confusion(self.triage, LABELS),
            "abstention": confusion(self.abstention, ("answer", "abstain")),
            "top1": prf(**{k: self.top[k] for k in ("tp", "fp", "fn")}),
            "labelled_fields": prf(**{k: self.fields[k] for k in ("tp", "fp", "fn")}),
            "slices": {k: [v["correct"], v["total"]] for k, v in self.slices.items()},
            "failure_counts": dict(Counter(f["category"] for f in self.failures)),
            "failures": self.failures,
            "skipped": self.skipped,
            "taxonomy": TAXONOMY,
        }


def percent(value):
    return "—" if value is None else f"{value:.1%}"


def cell(value):
    return str(value).replace("|", r"\|").replace("\n", " ")


def markdown(result):
    rows = [
        "# MSME ODR evaluation",
        "",
        "Offline fixtures for development and synthetic stress testing. No pilot results. Repeated timings do not increase sample counts.",
        "",
    ]
    for name, r in result.get("splits", {result.get("split", "dev"): result}).items():
        rows.extend(
            [
                f"## {name}",
                "",
                "Fixture digest \x60" + r["fixture_sha256"] + "\x60",
                "",
                f"OCR enabled {r['ocr']} · Trials {r['repeats']} · Provider calls {r['provider_requests']}",
                "",
                "| Metric | Precision | Recall | F1 |",
                "|---|---:|---:|---:|",
            ]
        )
        scores = {
            "Labelled fields": r["labelled_fields"],
            "Top source": r["top1"],
            "Abstain": r["abstention"]["per_class"]["abstain"],
            "Triage micro": r["triage"]["micro"],
            "Triage macro": r["triage"]["macro"],
            **r["triage"]["per_class"],
        }
        for label, score in scores.items():
            rows.append(
                "| "
                + label
                + " | "
                + " | ".join(percent(score[k]) for k in ("precision", "recall", "f1"))
                + " |"
            )
        rows.extend(
            [
                "",
                "Undefined ratios use a dash. Macro averages count undefined class scores as zero. Fields cover annotated slots only.",
                "",
                "| Check | Correct | Total |",
                "|---|---:|---:|",
            ]
        )
        for key, (hits, total) in {**r["correct_total"], **r["slices"]}.items():
            rows.append(f"| {key} | {hits} | {total} |")
        for task in ("triage", "abstention"):
            matrix = r[task]["matrix"]
            rows.extend(
                [
                    "",
                    f"### {task.title()} confusion matrix",
                    "",
                    "Rows are expected labels. Columns are predictions.",
                    "",
                    "| Expected | " + " | ".join(matrix) + " |",
                    "|---|" + "---:|" * len(matrix),
                ]
            )
            for label, columns in matrix.items():
                rows.append("| " + label + " | " + " | ".join(map(str, columns.values())) + " |")
        if r.get("p95_ms"):
            rows.extend(
                ["", "### Local p95", "", *[f"- {k} {v} ms" for k, v in r["p95_ms"].items()]]
            )
        rows.extend(
            [
                "",
                "### Skipped cases",
                "",
                ", ".join(r["skipped"]) or "None",
                "",
                "### Failure categories",
                "",
            ]
        )
        for code, count in sorted(r["failure_counts"].items()):
            rows.append(f"- {code} ({count}) — {TAXONOMY[code]}")
        rows.extend(
            [
                "",
                "### Individual failures",
                "",
                "A single case can fail multiple checks. Baseline misses are separate from the primary metrics.",
                "",
                "| Category | Case | Expected | Observed |",
                "|---|---|---|---|",
            ]
        )
        for f in r["failures"]:
            rows.append(
                "| "
                + " | ".join(cell(f[k]) for k in ("category", "case", "expected", "observed"))
                + " |"
            )
        rows.append("")
    return "\n".join(rows)


def save(result, folder):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )
    (folder / "report.md").write_text(markdown(result), encoding="utf8")
