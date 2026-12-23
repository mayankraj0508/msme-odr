"""Local bilingual retrieval. Search results are never authority for arithmetic."""

import json
import re
from functools import lru_cache

from app.schemas import RuleSnippet
from app.services.models import DATA, enabled, legal_vectors, tokens, unit, weights

LINK = "https://www.latestlaws.com/latest-caselaw/2022/october/2022-latest-caselaw-860-sc/"
MIN_SCORE = 0.30


def dot(a, b):
    return sum(v * b.get(k, 0) for k, v in a.items())


def dense(vector, docs, projection):
    # x @ V_k = (x @ X.T) @ U_k @ inverse(S_k), using the training corpus X.
    overlaps = [dot(vector, doc) for doc in docs]
    return unit(
        {
            j: sum(a * b for a, b in zip(overlaps, column))
            for j, column in enumerate(zip(*projection))
        }
    )


@lru_cache(maxsize=1)
def index():
    rows = json.loads((DATA / "legal.json").read_text(encoding="utf8"))
    bags, idf, vectors = legal_vectors(rows)
    model = weights()
    projection = (
        model.get("projection", []) if [r["id"] for r in rows] == model.get("corpus") else []
    )
    return rows, bags, idf, vectors, projection, [dense(v, vectors, projection) for v in vectors]


def snippet(row, score):
    return RuleSnippet(
        title=row["title"],
        content=row["en"],
        hindi=row["hi"],
        score=round(score, 6),
        section=row["section"],
        chunk_id=row["id"],
        kind=row["type"],
        source=row.get("source", "MSMED Act 2006 · summary of text reproduced in Mahakali Foods"),
        url=row.get("url", LINK),
    )


# The corpus explains the multiplier. It contains no time series of notified
# rates, and the MSMED summaries do not cover tenancy or consumer finance.
OUTSIDE_SCOPE = re.compile(
    r"\b(?:today|current|latest|live|gst|cgst|igst|income[ -]?tax|companies act|contract act|ipc"
    r"|landlords?|tenants?|tenancy|rent(?:al|s)?|leases?|mortgages?|credit cards?"
    r"|(?:home|personal|student|car|housing|consumer) loans?|repo rate)\b"
    r"|आज|वर्तमान|अभी की|जीएसटी|आयकर|किराय|मकान मालिक|गृह ऋण|रेपो दर"
)
RATE = re.compile(r"\brates?\b|(?<![\w\u0900-\u097f])दर(?:ें|ों)?(?![\w\u0900-\u097f])")
RATE_VALUE = re.compile(
    r"\b(?:19|20)\d{2}\b|\b\d{1,2}[-/.]\d{1,2}[-/.]\d{2}\b|%"
    r"|\b(?:historical|history|specific|exact|yesterday|previous|prevailing|as of|last (?:month|year)"
    r"|rate (?:table|schedule|in force)|what was|what were)\b"
    r"|\b(?:in |for |on |as of |\d{1,2} )(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b"
    r"|कितनी थी|उस समय|पिछल|प्रतिशत|सूची|इतिहास"
)
RATE_RULE = re.compile(
    r"\b(?:formula|calculat\w*|apply|applied|multipl\w*|compound\w*|monthly|times|rests?)\b"
    r"|गणना|हिसाब|गुन|गुण|चक्रवृद्धि|मासिक"
)


def _outside_sources(query: str) -> bool:
    text = " ".join(query.casefold().split())
    if OUTSIDE_SCOPE.search(text):
        return True
    # A statute name is not a date request. A section number alone cannot
    # license a historical rate lookup, even when ranking gives it a boost.
    text = re.sub(r"\bmsmed act,? 2006\b", "msmed act", text)
    if not RATE.search(text):
        return bool(
            re.search(r"\brbi\b|आरबीआई|रिज़र्व बैंक", text)
            and re.search(r"\bnotifications?\b|अधिसूचना", text)
            and RATE_VALUE.search(text)
        )
    if RATE_VALUE.search(text):
        return True
    if RATE_RULE.search(text):
        return False
    # Section 16 itself specifies a statutory rate relative to the bank rate.
    return bool(re.search(r"\b(?:bank|rbi)\b|बैंक|आरबीआई", text)) or not re.search(
        r"(?:section|धारा|§)\s*16\b", text
    )


def search(query: str, top_k: int = 3) -> dict:
    rows, bags, idf, vectors, projection, embeddings = index()
    use_dense = enabled("ENABLE_HYBRID_RAG", True) and bool(projection)
    method = "LSA + BM25 + rerank" if use_dense else "TF-IDF + lexical"
    query = query.translate(str.maketrans("०१२३४५६७८९", "0123456789"))
    terms = set(tokens(query)) - {"section", "धारा", "msmed", "msme", "act", "2006", "please"}
    requested = re.findall(r"(?:section|धारा|§)\s*(\d+)(?:\(([0-9a-z])\))?", query.lower())
    anchors = {("act-" + a + "-" + b if b else "act-" + a) for a, b in requested}
    if "act-2-b" in anchors:
        anchors.remove("act-2-b")
        anchors.add("act-2b")
    ids = {r["id"] for r in rows}
    unknown = anchors - ids - {"act-18", "act-2", "act-18-2"}
    if unknown or _outside_sources(query):
        return {
            "method": method,
            "abstention_flag": True,
            "citations": [],
            "reason": "Outside the local sources. Check the current primary record.",
        }
    if anchors & {"act-18-2", "act-18"}:
        anchors.add("act-18-1")
    if "act-2" in anchors:
        anchors.add("act-2b")
    q = unit({t: idf[t] for t in terms if t in idf})
    embedding = dense(q, vectors, projection) if use_dense else {}
    avg = sum(b.total() for b in bags) / len(bags)
    ranked = []
    for row, bag, vector, encoding in zip(rows, bags, vectors, embeddings):
        direct = row["id"] in anchors
        hits = terms & bag.keys()
        keywords = hits & set(tokens(row["terms"]))
        if (
            not direct
            and len(hits) == 1
            and hits <= {"payment", "invoice", "rate", "time", "bank", "भुगतान", "दर", "बैंक", "समय"}
        ):
            continue
        # Require textual evidence even when latent similarity is high.
        if not direct and (not keywords or (len(hits) == 1 and len(terms) > 3)):
            continue
        bm25 = sum(
            idf[t] * bag[t] * 2.2 / (bag[t] + 1.2 * (0.25 + 0.75 * bag.total() / avg)) for t in hits
        )
        lexical = bm25 / (bm25 + 4) if use_dense else dot(q, vector)
        semantic = max(0, dot(embedding, encoding)) if use_dense else dot(q, vector)
        coverage = len(hits) / max(len(terms), 1)
        score = (
            0.35 * lexical + 0.30 * semantic + 0.25 * coverage + 0.10 * min(1, len(keywords) / 2)
        )
        if direct:
            score = 0.9 + 0.1 * score
        if score >= MIN_SCORE:
            ranked.append(snippet(row, min(1, score)))
    # Suppress tangential matches. Always retain the requested statute anchors.
    floor = 0.90 * max((r.score for r in ranked), default=0)
    ranked = [r for r in ranked if r.score >= floor or r.chunk_id in anchors]
    results = sorted(ranked, key=lambda r: (-r.score, r.chunk_id))[: max(0, top_k)]
    return {
        "method": method,
        "abstention_flag": not results,
        "citations": results,
        "reason": "" if results else "Insufficient relevant evidence in the local sources.",
    }


def retrieve_rules(query: str, top_k: int = 3) -> list[RuleSnippet]:
    return search(query, top_k)["citations"]
