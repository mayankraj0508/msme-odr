"""Small CPU models. Only the training command needs NumPy and scikit-learn."""

import json
import math
import os
import re
import unicodedata
import zlib
from collections import Counter
from functools import lru_cache
from itertools import pairwise
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
STOP = {
    "the",
    "a",
    "is",
    "are",
    "for",
    "from",
    "can",
    "do",
    "to",
    "on",
    "an",
    "as",
    "of",
    "by",
    "in",
    "it",
    "and",
    "or",
    "what",
    "how",
    "my",
    "with",
    "at",
    "when",
    "if",
    "which",
    "should",
    "i",
    "we",
    "this",
    "that",
    "who",
    "will",
    "be",
    "after",
    "me",
    "कृपया",
    "को",
    "की",
    "का",
    "से",
    "के",
    "लिए",
    "में",
    "पर",
    "क्या",
    "है",
    "हैं",
    "एक",
    "और",
    "या",
    "कैसे",
    "होगा",
}


def enabled(name: str, default=False) -> bool:
    return os.getenv(name, "1" if default else "0") == "1"


@lru_cache(maxsize=1)
def weights():
    try:
        data = json.loads((DATA / "model.json").read_text(encoding="utf8"))
        if (
            set(data["classes"])
            != {
                "quality_dispute",
                "short_supply",
                "rate_mismatch",
                "delay_tactic",
                "procedural_objection",
                "other",
            }
            or len(data["intercepts"]) != len(data["coefficients"])
            or len(data["coefficients"]) != 6
            or len(data["projection"]) != len(data["corpus"])
            or not all(
                len(row) == 10 and all(math.isfinite(x) for x in row) for row in data["projection"]
            )
            or not all(math.isfinite(x) for x in data["intercepts"])
            or not all(
                len(row) == 2048 and all(isinstance(x, int) and abs(x) < 100000 for x in row)
                for row in data["coefficients"]
            )
        ):
            return {}
        return data
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        return {}


def tokens(text):
    words = re.findall(r"[a-z0-9\u0900-\u0963]+", unicodedata.normalize("NFKC", text).lower())
    return [w for w in words if w not in STOP and len(w) > 1]


def features(text):
    """Character n-grams tolerate suffixes. Include words and adjacent pairs."""
    words = re.findall(r"[a-z\u0900-\u0963]+", text.lower())
    grams = Counter()
    for word in words:
        padded = " " + word + " "
        for i in range(len(padded) - 2):
            grams[padded[i : i + 3]] += 1
        grams["w:" + word] += 2
    for a, b in pairwise(words):
        grams[a + " " + b] += 1
    vector = Counter()
    for term, freq in grams.items():
        vector[zlib.crc32(term.encode()) % 2048] += min(2, freq)
    return unit(vector)


def unit(vector):
    length = math.sqrt(sum(x * x for x in vector.values())) or 1
    return {k: v / length for k, v in vector.items()}


def legal_vectors(rows):
    docs = [Counter(tokens(" ".join(r[k] for k in ("title", "en", "hi", "terms")))) for r in rows]
    df = Counter(t for bag in docs for t in bag)
    idf = {t: math.log((1 + len(docs)) / (1 + f)) + 1 for t, f in df.items()}
    return (
        docs,
        idf,
        [unit({t: (1 + math.log(f)) * idf[t] for t, f in bag.items()}) for bag in docs],
    )
