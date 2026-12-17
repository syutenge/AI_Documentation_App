"""Retrieval for RAG: pick the finalized documents most similar to a new request, to show the model as examples.

Ranking uses BM25, the classic keyword-relevance formula search engines use. It needs no extra AI model
(so nothing more to download or fit in the GPU), it is fast for hundreds of documents, and the reason a
document was chosen can be explained. Chinese has no spaces, so it is split into overlapping pairs of
characters ("请假申请" -> 请假, 假申, 申请). A semantic (embedding) search is a possible later upgrade.

The examples are for structure and wording only: they are never treated as facts. The grounding check
does not count them as something the user said, so a date or name copied from an example is caught.
"""

import math
import re
from collections import Counter
from dataclasses import dataclass

from subsystems.s3_ai.validators import PLACEHOLDER_PATTERN

BM25_K1 = 1.5  # How quickly repeated words stop adding to the score.
BM25_B = 0.75  # How much long documents are penalised.
MAX_EXAMPLES = 2
EXAMPLE_MAX_CHARS = 1800  # Per example, so examples never crowd the house-style rules out of the model's memory.
MIN_SCORE = 1.0  # Below this the "most similar" document is not really similar: better to show none.

WORD_PATTERN = re.compile(r"[a-z0-9஀-௿]+")
CJK_RUN_PATTERN = re.compile(r"[一-鿿㐀-䶿]+")
# Very common words that say nothing about a document's subject.
STOP_WORDS = frozenset(
    "a an and are as at be by for from has have in is it of on or that the this to was were will with "
    "please write need draft make create document dan di ke yang untuk ini itu".split()
)


@dataclass(frozen=True)
class Example:
    """A finalized document that may be shown to the model as an example."""

    document_id: int
    title: str
    template_id: str
    language: str
    version_no: int
    content: str


def tokenize(text: str) -> list[str]:
    """Split text into search terms: lower-case words, and pairs of characters for Chinese."""
    text = PLACEHOLDER_PATTERN.sub(" ", text).lower()
    terms = [w for w in WORD_PATTERN.findall(text) if len(w) > 1 and w not in STOP_WORDS]
    for run in CJK_RUN_PATTERN.findall(text):
        terms.extend(run[i:i + 2] for i in range(len(run) - 1)) if len(run) > 1 else terms.append(run)
    return terms


def bm25_scores(query: str, documents: list[str]) -> list[float]:
    """Score each document's relevance to the query with BM25 (higher is more relevant)."""
    query_terms = set(tokenize(query))
    tokenized = [tokenize(d) for d in documents]
    if not query_terms or not tokenized:
        return [0.0] * len(documents)
    average_length = sum(len(t) for t in tokenized) / len(tokenized) or 1.0
    containing = Counter(term for terms in tokenized for term in set(terms))
    total = len(tokenized)
    scores = []
    for terms in tokenized:
        counts = Counter(terms)
        score = 0.0
        for term in query_terms:
            if term not in counts:
                continue
            idf = math.log(1 + (total - containing[term] + 0.5) / (containing[term] + 0.5))
            frequency = counts[term]
            score += idf * frequency * (BM25_K1 + 1) / (
                frequency + BM25_K1 * (1 - BM25_B + BM25_B * len(terms) / average_length))
        scores.append(score)
    return scores


def select_examples(query: str, pool: list[Example], template_id: str, language: str,
                    limit: int = MAX_EXAMPLES) -> list[Example]:
    """Choose up to `limit` examples of the same document type, most similar to the request first.

    Same-language examples are preferred; if there are none, examples in other languages are still
    useful for structure. An example must also share some words with the request (MIN_SCORE), except
    when it is the only one of its type, in which case it still shows the expected layout.
    """
    same_type = [e for e in pool if e.template_id == template_id]
    same_language = [e for e in same_type if e.language == language]
    candidates = same_language or same_type
    if not candidates:
        return []
    scores = bm25_scores(query, [f"{e.title}\n{e.content}" for e in candidates])
    ranked = sorted(zip(scores, candidates), key=lambda pair: (-pair[0], -pair[1].document_id))
    chosen = [e for score, e in ranked if score >= MIN_SCORE][:limit]
    if not chosen and len(candidates) == 1:
        chosen = candidates
    return [Example(e.document_id, e.title, e.template_id, e.language, e.version_no, e.content[:EXAMPLE_MAX_CHARS])
            for e in chosen]
