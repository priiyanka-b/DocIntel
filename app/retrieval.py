"""Hybrid retrieval inside Postgres: full-text search + trigram similarity (typo tolerant) +
pgvector embeddings when DOCINTEL_EMBEDDINGS=1, fused with Reciprocal Rank Fusion.

Nothing is held in memory. A chunk becomes searchable the moment its row is inserted, so an
upload or delete never rebuilds an index and several app instances can share one database."""
import re
from collections import defaultdict

from sklearn.feature_extraction.text import ENGLISH_STOP_WORDS

from . import db
from .config import EMBEDDING_MODEL, USE_EMBEDDINGS

STOP = set(ENGLISH_STOP_WORDS)
WORD = re.compile(r"[a-z0-9]+")


def stem(w: str) -> str:
    for suf in ("ingly", "ations", "ation", "ments", "ment", "ings", "ing", "ies", "ied", "ed", "es", "ly", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 3:
            return w[: -len(suf)] + ("y" if suf in ("ies", "ied") else "")
    return w


def tokenize(text: str) -> list[str]:
    return [stem(w) for w in WORD.findall(text.lower()) if w not in STOP and len(w) > 1]


def query_terms(text: str) -> list[str]:
    """Un-stemmed, de-duplicated terms used for highlighting in the page viewer."""
    seen, out = set(), []
    for w in WORD.findall(text.lower()):
        if w not in STOP and len(w) > 2 and w not in seen:
            seen.add(w)
            out.append(w)
    return out


CANDIDATES = 50  # taken from each ranker before fusion
WEIGHTS = {"fts": 1.0, "fuzzy": 0.5, "dense": 1.2}
_model = None


def embed(texts: list[str]):
    """One normalised vector per text, or None when embeddings are switched off."""
    global _model
    if not USE_EMBEDDINGS:
        return None
    if _model is None:
        from sentence_transformers import SentenceTransformer
        _model = SentenceTransformer(EMBEDDING_MODEL)
    return _model.encode(texts, normalize_embeddings=True, show_progress_bar=False)


def describe() -> str:
    return "Postgres full-text + trigram" + (" + pgvector embeddings" if USE_EMBEDDINGS else "")


# ----------------------------------------------------------------- rankers
# Each returns chunk ids, best first, limited to the given documents.
def _fts(q, doc_ids):
    # plainto_tsquery ANDs the words; a question rarely has all its words in one passage, so OR them
    return db.query("""
        WITH q AS (SELECT replace(plainto_tsquery('english', %s)::text, ' & ', ' | ')::tsquery AS query)
        SELECT c.id FROM chunks c, q
        WHERE c.doc_id = ANY(%s) AND c.tsv @@ q.query
        ORDER BY ts_rank(c.tsv, q.query, 1) DESC, c.id LIMIT %s""", (q, doc_ids, CANDIDATES))


def _fuzzy(q, doc_ids):
    # word_similarity("parantal", text) is high when some word in the text is close to it
    words = query_terms(q)
    if not words:
        return []
    return db.query("""
        SELECT c.id FROM chunks c, unnest(%s::text[]) w
        WHERE c.doc_id = ANY(%s) AND word_similarity(w, c.text) > 0.3
        GROUP BY c.id ORDER BY SUM(word_similarity(w, c.text)) DESC, c.id LIMIT %s""", (words, doc_ids, CANDIDATES))


def _dense(q, doc_ids):
    vec = "[" + ",".join(f"{x:.6f}" for x in embed([q])[0]) + "]"
    return db.query("""
        SELECT id FROM chunks WHERE doc_id = ANY(%s) AND embedding IS NOT NULL
        ORDER BY embedding <=> %s::vector LIMIT %s""", (doc_ids, vec, CANDIDATES))


RANKERS = {"fts": _fts, "fuzzy": _fuzzy, "dense": _dense}


def search(q: str, k: int = 8, doc_ids=None, mode: str = "hybrid") -> list[dict]:
    """Top-k passages from the signed-in user's documents (optionally narrowed to doc_ids)."""
    mine = [d["id"] for d in db.list_documents()]
    doc_ids = [i for i in mine if i in set(doc_ids)] if doc_ids else mine
    if not doc_ids or not q.strip():
        return []
    if mode == "keyword":
        names = ["fts"]
    elif mode == "semantic":
        names = ["dense"] if USE_EMBEDDINGS else ["fuzzy"]
    else:
        names = ["fts", "fuzzy"] + (["dense"] if USE_EMBEDDINGS else [])

    fused = defaultdict(float)
    for name in names:
        for rank, row in enumerate(RANKERS[name](q, doc_ids)):
            fused[row["id"]] += WEIGHTS[name] / (60 + rank)
    if not fused:
        return []
    top = sorted(fused, key=fused.get, reverse=True)[:k]
    rows = {r["id"]: r for r in db.query(
        """SELECT c.id, c.doc_id, d.name AS doc_name, c.page, c.text
           FROM chunks c JOIN documents d ON d.id = c.doc_id WHERE c.id = ANY(%s)""", (top,))}
    best, terms = fused[top[0]], query_terms(q)
    return [{"chunk_id": i, "doc_id": rows[i]["doc_id"], "doc_name": rows[i]["doc_name"],
             "page": rows[i]["page"], "text": rows[i]["text"], "snippet": snippet(rows[i]["text"], terms),
             "score": round(fused[i] / best, 3)}      # 1.0 = best match for this query
            for i in top]


def snippet(text: str, terms: list[str], width: int = 300) -> str:
    low = text.lower()
    pos = [low.find(t) for t in terms if low.find(t) >= 0]
    if not pos or len(text) <= width:
        return text if len(text) <= width else text[:width].rstrip() + "…"
    start = max(0, min(pos) - width // 4)
    end = min(len(text), start + width)
    return ("…" if start else "") + text[start:end].strip() + ("…" if end < len(text) else "")
