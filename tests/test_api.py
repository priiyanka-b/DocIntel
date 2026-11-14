import json
import os
import sys
import tempfile
from pathlib import Path

import pytest

import psycopg

_tmp = tempfile.mkdtemp()
os.environ["DOCINTEL_DATA"] = _tmp
os.environ.pop("ANTHROPIC_API_KEY", None)
# Tests need a Postgres with pgvector (docker compose up -d db). They wipe this database, so it is a separate one.
TEST_DB = os.environ.setdefault("DATABASE_URL", "postgresql://postgres:postgres@localhost:5432/docintel_test")
assert TEST_DB.endswith("_test"), "refusing to wipe a database whose name does not end in _test"
with psycopg.connect(TEST_DB, autocommit=True) as _c:
    _c.execute("DROP SCHEMA public CASCADE; CREATE SCHEMA public")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402
from app.samples import make_samples  # noqa: E402

client = TestClient(app)
assert client.post("/api/auth/register", json={"email": "tester@example.com", "password": "password123"}).status_code == 200


@pytest.fixture(scope="module")
def pdfs():
    return make_samples(Path(tempfile.mkdtemp()))


def _upload(paths):
    files = [("files", (p.name, p.read_bytes(), "application/pdf")) for p in paths]
    return client.post("/api/documents", files=files).json()["results"]


def test_upload_and_duplicates(pdfs):
    res = _upload(pdfs)
    assert [r["status"] for r in res] == ["ok"] * len(pdfs)
    assert all(r["chunks"] > 0 for r in res)
    dup = _upload(pdfs[:1])[0]
    assert dup["status"] == "duplicate"
    assert len(client.get("/api/documents").json()) == len(pdfs)


def test_rejects_non_pdf():
    r = client.post("/api/documents", files=[("files", ("x.pdf", b"hello", "application/pdf"))]).json()["results"][0]
    assert r["status"] == "error"


def test_search_routes_to_right_document():
    hits = client.get("/api/search", params={"q": "how many weeks of parental leave"}).json()["hits"]
    assert hits and "Leave_Policy" in hits[0]["doc_name"]
    hits = client.get("/api/search", params={"q": "operating margin fiscal 2025"}).json()["hits"]
    assert "Annual_Report" in hits[0]["doc_name"]
    hits = client.get("/api/search", params={"q": "reciprocal rank fusion"}).json()["hits"]
    assert "RAG_Primer" in hits[0]["doc_name"]


def test_typo_tolerance():
    hits = client.get("/api/search", params={"q": "parantal leev wekks"}).json()["hits"]
    assert hits and "Leave_Policy" in hits[0]["doc_name"]


def test_doc_filter_and_modes():
    docs = client.get("/api/documents").json()
    rag = next(d for d in docs if "RAG" in d["name"])
    hits = client.get("/api/search", params={"q": "revenue", "docs": str(rag["id"])}).json()["hits"]
    assert all(h["doc_id"] == rag["id"] for h in hits)
    for mode in ("keyword", "semantic", "hybrid"):
        assert client.get("/api/search", params={"q": "chunking", "mode": mode}).status_code == 200
    assert client.get("/api/search", params={"q": "x", "mode": "bogus"}).status_code == 400


def _stream(body):
    out = {"tokens": [], "sources": [], "chat_id": None}
    with client.stream("POST", "/api/chat", json=body) as r:
        assert r.status_code == 200
        for line in r.iter_lines():
            if line.startswith("data: "):
                ev = json.loads(line[6:])
                if ev["type"] == "meta":
                    out["sources"], out["chat_id"] = ev["sources"], ev["chat_id"]
                elif ev["type"] == "token":
                    out["tokens"].append(ev["text"])
    out["answer"] = "".join(out["tokens"])
    return out


def test_chat_with_citations_and_history():
    r = _stream({"question": "What was the total revenue growth in 2025?"})
    assert r["sources"] and r["sources"][0]["page"] >= 1
    assert "18%" in r["answer"] and "[1]" in r["answer"]
    follow = _stream({"question": "and net income?", "chat_id": r["chat_id"]})
    assert "712" in follow["answer"]
    msgs = client.get(f"/api/chats/{r['chat_id']}").json()
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert client.get(f"/api/chats/{r['chat_id']}/export").text.startswith("# ")


def test_chat_no_results():
    r = _stream({"question": "zzzqqq xylophone", "doc_ids": [client.get('/api/documents').json()[0]["id"]]})
    assert "couldn't find" in r["answer"]


def test_page_image_and_insights():
    d = client.get("/api/documents").json()[0]
    img = client.get(f"/api/documents/{d['id']}/page/1", params={"q": "revenue leave"})
    assert img.status_code == 200 and img.content[:4] == b"\x89PNG"
    assert client.get(f"/api/documents/{d['id']}/page/99").status_code == 404
    ins = client.get(f"/api/documents/{d['id']}/insights").json()
    assert ins["keywords"] and ins["summary"] and ins["reading_minutes"] >= 1
    assert client.post(f"/api/documents/{d['id']}/summarize").status_code == 400  # no key


def test_entities_extracted():
    acme = next(d for d in client.get("/api/documents").json() if "Annual" in d["name"])
    ent = client.get(f"/api/documents/{acme['id']}/insights").json()["entities"]
    assert any("billion" in m for m in ent["money"]) and "emails" in ent and "percentages" in ent


def test_bookmarks_and_stats():
    d = client.get("/api/documents").json()[0]
    bid = client.post("/api/bookmarks", json={"doc_id": d["id"], "page": 1, "text": "key line"}).json()["id"]
    client.patch(f"/api/bookmarks/{bid}", json={"note": "check"})
    assert client.get("/api/bookmarks").json()[0]["note"] == "check"
    assert "key line" in client.get("/api/bookmarks/export").text
    assert client.get("/api/stats").json()["bookmarks"] == 1
    client.delete(f"/api/bookmarks/{bid}")
    assert client.get("/api/bookmarks").json() == []


def test_delete_document_reindexes():
    docs = client.get("/api/documents").json()
    rag = next(d for d in docs if "RAG" in d["name"])
    assert client.delete(f"/api/documents/{rag['id']}").status_code == 200
    hits = client.get("/api/search", params={"q": "reciprocal rank fusion"}).json()["hits"]
    assert all(h["doc_id"] != rag["id"] for h in hits)
    assert len(client.get("/api/documents").json()) == 3


# ---------------------------------------------------------------- providers / overview
def _mock_server(port, fail=False, reply=None):
    import threading
    import time

    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse, StreamingResponse

    m = FastAPI()
    seen = {}

    @m.post("/v1/chat/completions")
    async def comp(body: dict):
        seen["body"] = body
        if fail:
            return JSONResponse({"error": {"message": "model not found"}}, status_code=404)

        def gen():
            for t in ([reply] if reply else ["The leave policy ", "gives 18 weeks [1].", ""]):
                yield "data: " + json.dumps({"choices": [{"delta": {"content": t}}]}) + "\n\n"
            yield "data: [DONE]\n\n"
        return StreamingResponse(gen(), media_type="text/event-stream")

    srv = uvicorn.Server(uvicorn.Config(m, port=port, log_level="error"))
    threading.Thread(target=srv.run, daemon=True).start()
    time.sleep(1.2)
    return srv, seen


def _use_provider(monkeypatch, port):
    from app import config as C, llm
    monkeypatch.setattr(C, "LLM_PROVIDER", "openai")
    monkeypatch.setattr(C, "OPENAI_API_KEY", "test-key")
    monkeypatch.setitem(llm._OPENAI_STYLE, "openai", (f"http://127.0.0.1:{port}/v1", lambda: "test-key", "mock-model"))
    llm.provider(refresh=True)
    return llm


def test_openai_compatible_provider_streams(monkeypatch):
    srv, seen = _mock_server(8765)
    llm = _use_provider(monkeypatch, 8765)
    try:
        assert client.get("/api/config").json()["llm"] is True
        r = _stream({"question": "How many weeks of parental leave?"})
        assert r["answer"] == "The leave policy gives 18 weeks [1]."
        assert seen["body"]["model"] == "mock-model" and seen["body"]["stream"] is True
        assert "Context passages" in seen["body"]["messages"][-1]["content"]
    finally:
        srv.should_exit = True
        monkeypatch.undo()
        llm.provider(refresh=True)


def test_provider_failure_falls_back_to_extractive(monkeypatch):
    srv, _ = _mock_server(8766, fail=True)
    llm = _use_provider(monkeypatch, 8766)
    try:
        r = _stream({"question": "How many weeks of parental leave?"})
        assert "call failed" in r["answer"] and "404" in r["answer"] and "18 weeks" in r["answer"]
    finally:
        srv.should_exit = True
        monkeypatch.undo()
        llm.provider(refresh=True)


def test_overview_question_summarises_instead_of_keyword_match():
    docs = client.get("/api/documents").json()
    one = next(d for d in docs if "Annual" in d["name"])
    r = _stream({"question": "what is this document about ?", "doc_ids": [one["id"]]})
    assert r["answer"].startswith("**Overview") and "[1]" in r["answer"]
    assert {s["doc_id"] for s in r["sources"]} == {one["id"]}
    assert len({s["page"] for s in r["sources"]}) >= 2  # spread across pages, not keyword hits
