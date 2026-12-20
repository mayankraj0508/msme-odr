"""Keyword / TF-IDF retrieval over the local MSMED rule sheets.

Sections are the blocks in app/data/msmed_rules.txt separated by `---`.
Scoring is pure Python: term frequency, smoothed inverse document frequency,
and cosine similarity. No machine-learning package is required.
"""

from __future__ import annotations

import math
import re
from functools import lru_cache
from pathlib import Path

from app.schemas import RuleSnippet

_RULES_PATH = Path(__file__).resolve().parent.parent / "data" / "msmed_rules.txt"
_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "to",
        "in",
        "on",
        "for",
        "by",
        "with",
        "is",
        "are",
        "was",
        "were",
        "be",
        "as",
        "at",
        "from",
        "that",
        "this",
        "it",
        "its",
        "if",
        "per",
        "under",
        "shall",
        "may",
    }
)


def retrieve_rules(query: str, top_k: int = 3) -> list[RuleSnippet]:
    """Return the top_k rule sections most similar to query."""
    return _get_index().search(query, top_k=top_k)


class RulesIndex:
    def __init__(self, sections: list[tuple[str, str]]) -> None:
        self.sections = sections
        self._doc_tf = [_term_frequency(_tokenize(content)) for _, content in sections]
        doc_count = len(sections)
        document_frequency: dict[str, int] = {}
        for term_frequency in self._doc_tf:
            for term in term_frequency:
                document_frequency[term] = document_frequency.get(term, 0) + 1
        self._idf = {
            term: math.log((1.0 + doc_count) / (1.0 + freq)) + 1.0
            for term, freq in document_frequency.items()
        }
        self._doc_count = doc_count

    def search(self, query: str, top_k: int = 3) -> list[RuleSnippet]:
        query_tf = _term_frequency(_tokenize(query))
        ranked = sorted(
            (
                (self._cosine(query_tf, doc_tf), index)
                for index, doc_tf in enumerate(self._doc_tf)
            ),
            key=lambda item: (-item[0], item[1]),
        )
        snippets: list[RuleSnippet] = []
        for score, index in ranked[: max(top_k, 0)]:
            title, content = self.sections[index]
            snippets.append(RuleSnippet(title=title, content=content, score=round(score, 6)))
        return snippets

    def _cosine(self, query_tf: dict[str, float], doc_tf: dict[str, float]) -> float:
        dot = 0.0
        query_norm = 0.0
        for term, frequency in query_tf.items():
            weight = frequency * self._idf_of(term)
            query_norm += weight * weight
            if term in doc_tf:
                dot += weight * (doc_tf[term] * self._idf_of(term))
        doc_norm = 0.0
        for term, frequency in doc_tf.items():
            weight = frequency * self._idf.get(term, 1.0)
            doc_norm += weight * weight
        if query_norm == 0.0 or doc_norm == 0.0 or dot == 0.0:
            return 0.0
        return dot / (math.sqrt(query_norm) * math.sqrt(doc_norm))

    def _idf_of(self, term: str) -> float:
        if term in self._idf:
            return self._idf[term]
        return math.log((1.0 + self._doc_count) / 1.0) + 1.0


def _tokenize(text: str) -> list[str]:
    return [token for token in _TOKEN.findall(text.lower()) if token not in _STOPWORDS and len(token) > 1]


def _term_frequency(tokens: list[str]) -> dict[str, float]:
    counts: dict[str, int] = {}
    for token in tokens:
        counts[token] = counts.get(token, 0) + 1
    total = float(len(tokens) or 1)
    return {token: count / total for token, count in counts.items()}


def _split_sections(raw: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    for chunk in raw.split("---"):
        content = chunk.strip()
        if not content:
            continue
        title = next((line.strip() for line in content.splitlines() if line.strip()), "Untitled")
        sections.append((title, content))
    return sections


@lru_cache(maxsize=1)
def _get_index() -> RulesIndex:
    raw = _RULES_PATH.read_text(encoding="utf-8")
    sections = _split_sections(raw)
    if not sections:
        raise ValueError(f"No rule sections found in {_RULES_PATH}.")
    return RulesIndex(sections)
