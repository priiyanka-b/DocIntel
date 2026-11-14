"""DocIntel API: upload PDFs, hybrid search, cited Q&A (streaming), insights, bookmarks, exports."""
import json
import re
import tempfile
import uuid
from pathlib import Path
from urllib.parse import quote

import pymupdf
from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, compare as cmp, db, extract, insights, llm, report, retrieval, study
from .config import MAX_UPLOAD_MB, PDF_DIR, STATIC_DIR
from .pdf_parser import chunk_pages, extract as extract_pdf, sha256
from .retrieval import query_terms

app = FastAPI(title="DocIntel", version="2.0.0")
api = APIRouter(dependencies=[Depends(auth.require_user)])  # every route below needs a signed-in user
db.init()


# ------------------------------------------------------------------ helpers
def _pdf_path(doc_id: int) -> Path:
    d = db.get_document(doc_id)
    if not d:
        raise HTTPException(404, "Document not found")
    path = PDF_DIR / d["filename"]
    if not path.exists():  # the disk is only a cache (hosts wipe it on restart); Postgres has the original
        data = db.file_bytes(doc_id)
        if data is None:
            raise HTTPException(404, "The file for this document is missing; upload it again")
        path.write_bytes(data)
    return path


def _ingest(name: str, data: bytes) -> dict:
    digest = sha256(data)
    if (dup := db.find_by_hash(digest)):
        return {"name": name, "status": "duplicate", "doc_id": dup["id"], "detail": f"Already indexed as “{dup['name']}”"}
    try:
        parsed = extract_pdf(data)
    except ValueError as e:
        return {"name": name, "status": "error", "detail": str(e)}
    chunks = chunk_pages(parsed["pages"])
    if not chunks:
        return {"name": name, "status": "error",
                "detail": "No extractable text (looks like a scanned PDF — run OCR first)."}
    stats = insights.analyze(parsed["pages"], [c["text"] for c in chunks])
    filename = f"{uuid.uuid4().hex}.pdf"
    (PDF_DIR / filename).write_bytes(data)
    doc_id = db.add_document({
        "name": name, "filename": filename, "sha256": digest, "size": len(data),
        "pages": len(parsed["pages"]), "title": parsed["title"], "author": parsed["author"],
        "scanned_pages": parsed["scanned_pages"], **stats}, chunks, data, retrieval.embed([c["text"] for c in chunks]))
    return {"name": name, "status": "ok", "doc_id": doc_id, "pages": len(parsed["pages"]), "chunks": len(chunks)}


# ------------------------------------------------------------------- config
@api.get("/api/config")
def config():
    return {"llm": llm.available(), "model": llm.label(), "retrieval": retrieval.describe(),
            "max_upload_mb": MAX_UPLOAD_MB}


@api.get("/api/stats")
def stats():
    docs = db.list_documents()
    return {"documents": len(docs), "pages": sum(d["pages"] for d in docs),
            "words": sum(d["words"] for d in docs), "chunks": sum(d["chunk_count"] for d in docs),
            "questions": db.count_questions(), "bookmarks": len(db.list_bookmarks()),
            "annotations": db.count_annotations()}


# ---------------------------------------------------------------- documents
@api.post("/api/documents")
async def upload(files: list[UploadFile] = File(...)):
    results = []
    for f in files:
        data = await f.read()
        if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
            results.append({"name": f.filename, "status": "error", "detail": f"Larger than {MAX_UPLOAD_MB} MB"})
            continue
        if not data.startswith(b"%PDF"):
            results.append({"name": f.filename, "status": "error", "detail": "Not a PDF file"})
            continue
        results.append(_ingest(f.filename or "document.pdf", data))
    return {"results": results}


@api.post("/api/samples")
def load_samples():
    try:
        from .samples import make_samples
    except ImportError:
        raise HTTPException(500, "Install reportlab to generate sample PDFs")
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for p in make_samples(Path(tmp)):
            results.append(_ingest(p.name, p.read_bytes()))
    return {"results": results}


@api.get("/api/documents")
def documents():
    return db.list_documents()


@api.delete("/api/documents/{doc_id}")
def delete_document(doc_id: int):
    path = _pdf_path(doc_id)
    db.delete_document(doc_id)
    path.unlink(missing_ok=True)
    return {"ok": True}


@api.get("/api/documents/{doc_id}/file")
def document_file(doc_id: int):
    d = db.get_document(doc_id)
    return FileResponse(_pdf_path(doc_id), media_type="application/pdf", filename=d["name"])


@api.get("/api/documents/{doc_id}/page/{page}")
def page_image(doc_id: int, page: int, q: str = "", zoom: float = Query(1.6, ge=0.5, le=4)):
    """Render a page as PNG, highlighting the query terms."""
    with pymupdf.open(_pdf_path(doc_id)) as pdf:
        if not 1 <= page <= len(pdf):
            raise HTTPException(404, "Page out of range")
        pg = pdf[page - 1]
        for term in query_terms(q)[:12]:
            for rect in pg.search_for(term):
                pg.add_highlight_annot(rect)
        pix = pg.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), annots=True)
        return Response(pix.tobytes("png"), media_type="image/png", headers={"Cache-Control": "private, max-age=60"})


@api.get("/api/documents/{doc_id}/page/{page}/text")
def page_text(doc_id: int, page: int):
    with pymupdf.open(_pdf_path(doc_id)) as pdf:
        if not 1 <= page <= len(pdf):
            raise HTTPException(404, "Page out of range")
        return {"text": pdf[page - 1].get_text("text")}


@api.get("/api/documents/{doc_id}/insights")
def document_insights(doc_id: int):
    d = db.get_document(doc_id)
    if not d:
        raise HTTPException(404, "Document not found")
    d["reading_minutes"] = max(1, round(d["words"] / 200))
    return d


@api.post("/api/documents/{doc_id}/summarize")
def ai_summary(doc_id: int):
    d = db.get_document(doc_id)
    if not d:
        raise HTTPException(404, "Document not found")
    if not llm.available():
        raise HTTPException(400, "Connect an LLM provider to enable AI summaries (see README)")
    chunks = db.doc_chunks(doc_id)
    step = max(1, len(chunks) // 24)  # evenly sample long documents
    text = "\n\n".join(f"(p.{c['page']}) {c['text']}" for c in chunks[::step])[:24000]
    try:
        summary = llm.summarize(text, d["name"])
    except Exception as e:
        raise HTTPException(502, f"LLM error: {e}")
    db.set_ai_summary(doc_id, summary)
    return {"ai_summary": summary}


# ------------------------------------------------------------------- search
@api.get("/api/search")
def search(q: str, k: int = Query(10, ge=1, le=30), docs: str = "", mode: str = "hybrid"):
    doc_ids = [int(x) for x in docs.split(",") if x.strip().isdigit()] or None
    if mode not in ("hybrid", "keyword", "semantic"):
        raise HTTPException(400, "mode must be hybrid, keyword or semantic")
    hits = retrieval.search(q, k=k, doc_ids=doc_ids, mode=mode)
    return {"query": q, "mode": mode, "terms": query_terms(q), "hits": hits}


# --------------------------------------------------------------------- chat
OVERVIEW_RX = re.compile(
    r"\b(what('?s| is| are)?\s+(this|the|these)\s+(document|doc|pdf|file|paper|report)s?\s+(about|on)|"
    r"(summari[sz]e|summary|overview|tl;?dr|gist|main (points|ideas|topics)|key (points|takeaways)|explain (this|the) (document|pdf|file))|"
    r"what does (this|the) (document|pdf|file) (say|cover|contain))", re.I)


def overview_hits(doc_ids, limit=8):
    """Evenly sample passages across the selected documents (first chunk always included)."""
    ids = doc_ids or [d["id"] for d in db.list_documents()]
    per_doc = max(2, limit // max(1, len(ids)))
    hits = []
    for did in ids:
        d = db.get_document(did)
        if not d:
            continue
        chunks = db.doc_chunks(did)
        if not chunks:
            continue
        step = max(1, len(chunks) // per_doc)
        for c in chunks[::step][:per_doc]:
            hits.append({"chunk_id": c["id"], "doc_id": did, "doc_name": d["name"], "page": c["page"],
                         "text": c["text"], "snippet": c["text"][:300], "score": 1.0})
    return hits[:limit + 2]


class ChatReq(BaseModel):
    question: str
    chat_id: int | None = None
    doc_ids: list[int] | None = None
    top_k: int = 6


def _sse(obj) -> str:
    return f"data: {json.dumps(obj)}\n\n"


@api.post("/api/chat")
def chat(req: ChatReq):
    question = req.question.strip()
    if not question:
        raise HTTPException(400, "Empty question")
    if req.chat_id and not db.get_chat(req.chat_id):
        raise HTTPException(404, "Chat not found")
    chat_id = req.chat_id or db.create_chat(question)
    history = db.get_messages(chat_id) if req.chat_id else []
    db.add_message(chat_id, "user", question)

    # follow-ups like "and what about 2026?" retrieve better with the previous question as context
    retrieval_q = question
    if len(question.split()) < 6:
        prev = [m["content"] for m in history if m["role"] == "user"]
        if prev:
            retrieval_q = f"{prev[-1]} {question}"
    overview = bool(OVERVIEW_RX.search(question))
    special = None  # list-type questions (dates, amounts, rules, contacts) are answered from extracted facts when no LLM is connected
    if not overview and not llm.available():
        special = extract.answer_from_rows(question, req.doc_ids or [d["id"] for d in db.list_documents()])
    if special:
        hits, sources = [], special["sources"]
    else:
        hits = overview_hits(req.doc_ids, max(req.top_k, 6)) if overview else retrieval.search(retrieval_q, k=req.top_k, doc_ids=req.doc_ids)
        terms = [] if overview else query_terms(retrieval_q)
        sources = [{"n": i, "chunk_id": h["chunk_id"], "doc_id": h["doc_id"], "doc_name": h["doc_name"],
                    "page": h["page"], "snippet": h["snippet"], "text": h["text"], "score": h["score"],
                    "terms": terms} for i, h in enumerate(hits, 1)]

    def gen():
        yield _sse({"type": "meta", "chat_id": chat_id, "sources": sources})
        parts = []
        for tok in ([special["text"]] if special else llm.stream_answer(question, hits, history, overview)):
            parts.append(tok)
            yield _sse({"type": "token", "text": tok})
        mid = db.add_message(chat_id, "assistant", "".join(parts), sources)
        yield _sse({"type": "done", "message_id": mid})

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@api.get("/api/chats")
def chats():
    return db.list_chats()


@api.get("/api/chats/{chat_id}")
def chat_messages(chat_id: int):
    if not db.get_chat(chat_id):
        raise HTTPException(404, "Chat not found")
    return db.get_messages(chat_id)


@api.delete("/api/chats/{chat_id}")
def remove_chat(chat_id: int):
    db.delete_chat(chat_id)
    return {"ok": True}


@api.get("/api/chats/{chat_id}/export", response_class=PlainTextResponse)
def export_chat(chat_id: int):
    chat_row = db.get_chat(chat_id)
    if not chat_row:
        raise HTTPException(404, "Chat not found")
    lines = [f"# {chat_row['title']}", ""]
    for m in db.get_messages(chat_id):
        if m["role"] == "user":
            lines += [f"## Q: {m['content']}", ""]
        else:
            lines += [m["content"], ""]
            if m["sources"]:
                lines.append("**Sources**")
                lines += [f"{s['n']}. {s['doc_name']} — page {s['page']}" for s in m["sources"]]
                lines.append("")
    return PlainTextResponse("\n".join(lines), headers={
        "Content-Disposition": f'attachment; filename="chat-{chat_id}.md"'})


# ---------------------------------------------------------------- bookmarks
class BookmarkReq(BaseModel):
    doc_id: int
    page: int
    text: str
    note: str = ""


class NoteReq(BaseModel):
    note: str


@api.get("/api/bookmarks")
def bookmarks():
    return db.list_bookmarks()


@api.post("/api/bookmarks")
def create_bookmark(b: BookmarkReq):
    if not db.get_document(b.doc_id):
        raise HTTPException(404, "Document not found")
    return {"id": db.add_bookmark(b.doc_id, b.page, b.text, b.note)}


@api.patch("/api/bookmarks/{bid}")
def edit_bookmark(bid: int, n: NoteReq):
    db.update_bookmark(bid, n.note)
    return {"ok": True}


@api.delete("/api/bookmarks/{bid}")
def remove_bookmark(bid: int):
    db.delete_bookmark(bid)
    return {"ok": True}


@api.get("/api/bookmarks/export", response_class=PlainTextResponse)
def export_bookmarks():
    lines = ["# Saved passages", ""]
    for b in db.list_bookmarks():
        lines += [f"> {b['text']}", f"— *{b['doc_name']}, p.{b['page']}*", ""]
        if b["note"]:
            lines += [f"Note: {b['note']}", ""]
    return PlainTextResponse("\n".join(lines), headers={"Content-Disposition": 'attachment; filename="saved-passages.md"'})


# ------------------------------------------------------- page words + annotations
@api.get("/api/documents/{doc_id}/page/{page}/words")
def page_words(doc_id: int, page: int):
    """Word boxes normalised to 0..1 so the UI can map a drag selection onto text."""
    with pymupdf.open(_pdf_path(doc_id)) as pdf:
        if not 1 <= page <= len(pdf):
            raise HTTPException(404, "Page out of range")
        pg = pdf[page - 1]
        w, h = pg.rect.width, pg.rect.height
        words = [[round(x0 / w, 4), round(y0 / h, 4), round(x1 / w, 4), round(y1 / h, 4), t, b * 1000 + ln]
                 for x0, y0, x1, y1, t, b, ln, _ in pg.get_text("words")]
        return {"words": words, "ratio": round(h / w, 4)}


class AnnotReq(BaseModel):
    doc_id: int
    page: int
    text: str = ""
    rects: list[list[float]]
    color: str = "yellow"
    note: str = ""


class AnnotPatch(BaseModel):
    note: str | None = None
    color: str | None = None


COLORS = {"yellow", "green", "pink", "blue"}


@api.get("/api/annotations")
def annotations(doc_id: int | None = None, page: int | None = None):
    return db.list_annotations(doc_id, page)


@api.post("/api/annotations")
def create_annotation(a: AnnotReq):
    if not db.get_document(a.doc_id):
        raise HTTPException(404, "Document not found")
    if not a.rects or any(len(r) != 4 for r in a.rects):
        raise HTTPException(400, "rects must be [[x0,y0,x1,y1], ...]")
    color = a.color if a.color in COLORS else "yellow"
    aid = db.add_annotation(a.doc_id, a.page, a.text[:2000], a.rects, color, a.note[:2000])
    return db.get_annotation(aid)


@api.patch("/api/annotations/{aid}")
def edit_annotation(aid: int, p: AnnotPatch):
    if not db.get_annotation(aid):
        raise HTTPException(404, "Annotation not found")
    db.update_annotation(aid, p.note[:2000] if p.note is not None else None,
                         p.color if p.color in COLORS else None)
    return db.get_annotation(aid)


@api.delete("/api/annotations/{aid}")
def remove_annotation(aid: int):
    db.delete_annotation(aid)
    return {"ok": True}


HL_RGB = {"yellow": (1, 0.9, 0.1), "green": (0.45, 0.9, 0.5), "pink": (1, 0.55, 0.75), "blue": (0.5, 0.75, 1)}


@api.get("/api/documents/{doc_id}/annotated.pdf")
def annotated_pdf(doc_id: int):
    """The original PDF with your highlights and notes embedded as real PDF annotations."""
    d = db.get_document(doc_id)
    path = _pdf_path(doc_id)
    with pymupdf.open(path) as pdf:
        for a in db.list_annotations(doc_id):
            if not 1 <= a["page"] <= len(pdf):
                continue
            pg = pdf[a["page"] - 1]
            w, h = pg.rect.width, pg.rect.height
            rects = [pymupdf.Rect(r[0] * w, r[1] * h, r[2] * w, r[3] * h) for r in a["rects"]]
            if not rects:
                continue
            ann = pg.add_highlight_annot(quads=[r.quad for r in rects])
            ann.set_colors(stroke=HL_RGB.get(a["color"], HL_RGB["yellow"]))
            if a["note"]:
                ann.set_info(content=a["note"], title="DocIntel")
            ann.update()
        data = pdf.tobytes(garbage=3, deflate=True)
    name = re.sub(r"\.pdf$", "", d["name"], flags=re.I) + " (annotated).pdf"
    return Response(data, media_type="application/pdf",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"})


# ----------------------------------------------------------------- compare
class CompareReq(BaseModel):
    doc_a: int
    doc_b: int
    focus: str = ""


@api.post("/api/compare")
def compare_docs(r: CompareReq):
    if r.doc_a == r.doc_b:
        raise HTTPException(400, "Pick two different documents")
    try:
        return cmp.compare(r.doc_a, r.doc_b)
    except ValueError as e:
        raise HTTPException(404, str(e))


@api.post("/api/compare/ai")
def compare_ai(r: CompareReq):
    if r.doc_a == r.doc_b:
        raise HTTPException(400, "Pick two different documents")
    if not llm.available():
        raise HTTPException(400, "Connect an LLM provider to get an AI comparison (see README)")
    try:
        return {"summary": cmp.ai_summary(cmp.compare(r.doc_a, r.doc_b), r.focus)}
    except ValueError as e:
        raise HTTPException(404, str(e))
    except Exception as e:
        raise HTTPException(502, f"LLM error: {e}")


# ------------------------------------------------------------------ extract
class ExtractReq(BaseModel):
    doc_ids: list[int]
    groups: list[str] | None = None
    fields: list[str] | None = None
    format: str = "json"


@api.post("/api/extract")
def run_extract(r: ExtractReq):
    if not r.doc_ids:
        raise HTTPException(400, "Select at least one document")
    try:
        res = extract.run(r.doc_ids, r.groups, r.fields)
    except RuntimeError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(502, f"Extraction failed: {e}")
    if r.format == "csv":
        return Response("\ufeff" + extract.to_csv(res), media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="docintel-extract.csv"'})
    return res


# -------------------------------------------------------------------- study
def _need_doc(doc_id: int):
    if not db.get_document(doc_id):
        raise HTTPException(404, "Document not found")


class StudyReq(BaseModel):
    refresh: bool = False
    n: int = 8
    seed: int = 0


@api.get("/api/documents/{doc_id}/suggestions")
def suggestions(doc_id: int, refresh: bool = False):
    _need_doc(doc_id)
    return study.suggestions(doc_id, refresh)


@api.post("/api/documents/{doc_id}/faq")
def make_faq(doc_id: int, r: StudyReq):
    _need_doc(doc_id)
    return study.faq(doc_id, r.refresh)


@api.post("/api/documents/{doc_id}/quiz")
def make_quiz(doc_id: int, r: StudyReq):
    _need_doc(doc_id)
    res = study.quiz(doc_id, r.n, r.seed)
    if not res["items"]:
        raise HTTPException(422, "Couldn't build questions from this document (too little factual text). Try an LLM provider.")
    return res


# ------------------------------------------------------------------- report
class ReportReq(BaseModel):
    title: str = "DocIntel report"
    format: str = "pdf"
    doc_ids: list[int]
    chat_id: int | None = None
    include: dict = {}


@api.post("/api/report")
def make_report(r: ReportReq):
    if r.format not in report.FORMATS:
        raise HTTPException(400, "format must be pdf, docx, md or html")
    if not r.doc_ids:
        raise HTTPException(400, "Select at least one document")
    blocks = report.build(r.title, r.doc_ids, r.include, r.chat_id)
    data = report.render(r.format, blocks, r.title)
    mime, ext = report.FORMATS[r.format]
    name = re.sub(r'[\\/:*?"<>|]+', "", r.title).strip() or "report"
    return Response(data, media_type=mime, headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}.{ext}"})


# --------------------------------------------------------------------- demo
DEMO_EMAIL = "demo@docintel.local"


@app.post("/api/auth/demo")
def demo_login(response: Response):
    """Sign in to a shared demo account that comes with the sample documents, so a visitor
    can try the app without registering."""
    user = db.get_user(DEMO_EMAIL)
    user_id = user["id"] if user else db.add_user(DEMO_EMAIL, auth.hash_password(uuid.uuid4().hex))
    db.current_user.set(user_id)
    if not db.list_documents():
        load_samples()
    auth.start_session(response, user_id)
    return {"email": DEMO_EMAIL}


# -------------------------------------------------------------------- usage
@api.get("/api/usage")
def usage():
    """LLM calls, latency and tokens for the signed-in user, grouped by feature."""
    return db.llm_usage()


# ------------------------------------------------------------------- static
app.include_router(auth.router)
app.include_router(api)
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
