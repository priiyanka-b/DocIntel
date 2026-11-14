"""PDF text extraction + sentence-aware chunking that preserves page numbers for citations."""
import hashlib
import re

import pymupdf

from .config import CHUNK_CHARS

SENT_SPLIT = re.compile(r'(?<=[.!?])\s+(?=[A-Z0-9"“(\[])')


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _clean(text: str) -> str:
    text = re.sub(r"-\n(?=[a-z])", "", text)          # de-hyphenate line breaks
    text = re.sub(r"\s*\n\s*", " ", text)            # join wrapped lines
    return re.sub(r"[ \t]{2,}", " ", text).strip()


def extract(data: bytes) -> dict:
    """Return {pages: [str], title, author, scanned_pages}. Raises ValueError for bad PDFs."""
    try:
        pdf = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:  # corrupt / not a pdf
        raise ValueError(f"Not a readable PDF: {e}") from e
    if pdf.needs_pass:
        raise ValueError("PDF is password protected")
    pages, scanned = [], 0
    for page in pdf:
        blocks = [b for b in page.get_text("blocks", sort=True) if b[6] == 0]
        paras = [_clean(b[4]) for b in blocks]
        text = "\n".join(p for p in paras if p)
        if len(text) < 20 and page.get_images():
            scanned += 1  # image-only page; would need OCR
        pages.append(text)
    meta = pdf.metadata or {}
    pdf.close()
    return {"pages": pages, "title": (meta.get("title") or "").strip() or None,
            "author": (meta.get("author") or "").strip() or None, "scanned_pages": scanned}


def chunk_pages(pages: list[str], target: int = CHUNK_CHARS, overlap_sents: int = 1) -> list[dict]:
    """Group sentences into ~target-char chunks, never crossing a page boundary."""
    chunks = []
    for pno, text in enumerate(pages, start=1):
        if not text.strip():
            continue
        sents = []
        for para in text.split("\n"):
            sents.extend(s.strip() for s in SENT_SPLIT.split(para) if s.strip())
        cur, idx = [], 0
        for s in sents:
            if cur and sum(len(x) + 1 for x in cur) + len(s) > target:
                chunks.append({"page": pno, "idx": idx, "text": " ".join(cur)})
                idx += 1
                cur = cur[-overlap_sents:] if overlap_sents else []
            cur.append(s)
        if cur and (not chunks or " ".join(cur) != chunks[-1]["text"]):
            tail = " ".join(cur)
            if len(tail) > 40 or idx == 0:
                chunks.append({"page": pno, "idx": idx, "text": tail})
    return chunks
