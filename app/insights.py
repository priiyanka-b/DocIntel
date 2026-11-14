"""Per-document analytics: keywords, extractive summary, entities, reading stats."""
import re

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from .pdf_parser import SENT_SPLIT

PATTERNS = {
    "emails": re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"),
    "urls": re.compile(r"https?://[^\s)>\]]+"),
    "money": re.compile(r"(?:[$€£₹]\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:million|billion|thousand|[MBK]))?)", re.I),
    "percentages": re.compile(r"\b\d+(?:\.\d+)?\s?%"),
    "dates": re.compile(
        r"\b(?:\d{1,2}[/-]\d{1,2}[/-]\d{2,4}|\d{4}-\d{2}-\d{2}|"
        r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+\d{1,2}(?:,\s*\d{4})?|"
        r"(?:Q[1-4]|FY)\s?\d{2,4})\b"),
}


def keywords(chunks: list[str], top: int = 14) -> list[str]:
    if not chunks:
        return []
    try:
        vec = TfidfVectorizer(sublinear_tf=True, stop_words="english", ngram_range=(1, 2),
                              token_pattern=r"(?u)\b[a-zA-Z][a-zA-Z-]{2,}\b", max_df=0.9 if len(chunks) > 3 else 1.0)
        m = vec.fit_transform(chunks)
    except ValueError:
        return []
    weights = np.asarray(m.sum(axis=0)).ravel()
    terms = vec.get_feature_names_out()
    out = []
    for i in np.argsort(-weights):
        t = terms[i]
        # drop unigrams already covered by a chosen bigram
        if any(t in o.split() for o in out if " " in o):
            continue
        out.append(t)
        if len(out) >= top:
            break
    return out


def extractive_summary(text: str, n: int = 5) -> str:
    sents = [s.strip() for s in SENT_SPLIT.split(text.replace("\n", " ")) if 40 < len(s.strip()) < 320]
    if len(sents) <= n:
        return " ".join(sents)
    try:
        vec = TfidfVectorizer(stop_words="english", sublinear_tf=True)
        m = vec.fit_transform(sents)
    except ValueError:
        return " ".join(sents[:n])
    centroid = np.asarray(m.mean(axis=0)).ravel()
    scores = m @ centroid
    best = sorted(np.argsort(-np.asarray(scores).ravel())[:n])
    return " ".join(sents[i] for i in best)


def entities(text: str, per_type: int = 8) -> dict:
    out = {}
    for name, rx in PATTERNS.items():
        found, seen = [], set()
        for m in rx.findall(text):
            m = m.strip()
            if m.lower() not in seen:
                seen.add(m.lower())
                found.append(m)
        if found:
            out[name] = found[:per_type]
    return out


def analyze(pages: list[str], chunk_texts: list[str]) -> dict:
    full = "\n".join(pages)
    return {
        "summary": extractive_summary(full),
        "keywords": keywords(chunk_texts),
        "entities": entities(full),
        "page_words": [len(p.split()) for p in pages],
        "words": sum(len(p.split()) for p in pages),
    }
