"""Accounts, per-user isolation, LLM usage logging and the pgvector path."""
import tempfile
import zlib
from pathlib import Path

import numpy as np
from fastapi.testclient import TestClient

import test_api as T
from test_api import app, client


def _user(email):
    c = TestClient(app)
    assert c.post("/api/auth/register", json={"email": email, "password": "password123"}).status_code == 200
    return c


def _upload(c, paths):
    files = [("files", (p.name, p.read_bytes(), "application/pdf")) for p in paths]
    return c.post("/api/documents", files=files).json()["results"]


def test_api_requires_login():
    anon = TestClient(app)
    for path in ("/api/documents", "/api/search?q=leave", "/api/chats", "/api/usage", "/api/auth/me"):
        assert anon.get(path).status_code == 401, path
    anon.cookies.set("docintel_session", "1.9999999999.forged")
    assert anon.get("/api/documents").status_code == 401
    assert anon.get("/login.html").status_code == 200  # the sign-in page itself is public


def test_register_and_login_rules():
    c = _user("rules@example.com")
    assert c.get("/api/auth/me").json() == {"email": "rules@example.com"}
    new = TestClient(app)
    assert new.post("/api/auth/register", json={"email": "rules@example.com", "password": "password123"}).status_code == 409
    assert new.post("/api/auth/register", json={"email": "x@example.com", "password": "short"}).status_code == 400
    assert new.post("/api/auth/register", json={"email": "not-an-email", "password": "password123"}).status_code == 400
    assert new.post("/api/auth/login", json={"email": "rules@example.com", "password": "wrong-password"}).status_code == 401
    assert new.post("/api/auth/login", json={"email": "Rules@Example.com", "password": "password123"}).status_code == 200
    new.post("/api/auth/logout")
    assert new.get("/api/documents").status_code == 401


def test_users_cannot_see_each_other():
    mine = client.get("/api/documents").json()
    assert mine
    doc = mine[0]["id"]
    chat = T._stream({"question": "What was net income?"})["chat_id"]
    bid = client.post("/api/bookmarks", json={"doc_id": doc, "page": 1, "text": "private"}).json()["id"]

    other = _user("other@example.com")
    assert other.get("/api/documents").json() == []
    assert other.get("/api/search", params={"q": "parental leave"}).json()["hits"] == []
    assert other.get("/api/search", params={"q": "parental leave", "docs": str(doc)}).json()["hits"] == []
    for path in (f"/api/documents/{doc}/insights", f"/api/documents/{doc}/page/1", f"/api/documents/{doc}/file",
                 f"/api/chats/{chat}", f"/api/chats/{chat}/export"):
        assert other.get(path).status_code == 404, path
    assert other.post("/api/chat", json={"question": "and revenue?", "chat_id": chat}).status_code == 404
    assert other.post("/api/bookmarks", json={"doc_id": doc, "page": 1, "text": "x"}).status_code == 404
    assert other.post("/api/extract", json={"doc_ids": [doc]}).json()["rows"] == []
    other.delete(f"/api/bookmarks/{bid}")
    other.delete(f"/api/documents/{doc}")
    assert [b["id"] for b in client.get("/api/bookmarks").json()] == [bid]  # still there
    assert len(client.get("/api/documents").json()) == len(mine)
    client.delete(f"/api/bookmarks/{bid}")

    # the same file is a new document for another user, not a duplicate of mine
    pdfs = T.make_samples(Path(tempfile.mkdtemp()))
    assert _upload(other, pdfs[:1])[0]["status"] == "ok"
    assert len(other.get("/api/documents").json()) == 1


def test_llm_calls_are_logged_per_user(monkeypatch):
    srv, _ = T._mock_server(8771)
    llm = T._use_provider(monkeypatch, 8771)
    try:
        before = {u["kind"]: u["calls"] for u in client.get("/api/usage").json()}
        T._stream({"question": "How many weeks of parental leave?"})
        usage = {u["kind"]: u for u in client.get("/api/usage").json()}
        assert usage["chat"]["calls"] == before.get("chat", 0) + 1
        assert usage["chat"]["avg_latency_ms"] >= 0 and usage["chat"]["output_chars"] > 0
        assert _user("quiet@example.com").get("/api/usage").json() == []
    finally:
        srv.should_exit = True
        monkeypatch.undo()
        llm.provider(refresh=True)


def _fake_embed(texts):
    """Bag-of-words hashed into 384 buckets: enough to exercise storage and search without a model download."""
    from app.retrieval import tokenize
    out = np.zeros((len(texts), 384))
    for i, t in enumerate(texts):
        for w in tokenize(t):
            out[i, zlib.crc32(w.encode()) % 384] += 1
        out[i] /= np.linalg.norm(out[i]) or 1
    return out


def test_embeddings_are_stored_and_searched(monkeypatch):
    from app import db, retrieval
    monkeypatch.setattr(retrieval, "USE_EMBEDDINGS", True)
    monkeypatch.setattr(retrieval, "embed", _fake_embed)
    c = _user("vectors@example.com")
    res = _upload(c, T.make_samples(Path(tempfile.mkdtemp())))
    assert all(r["status"] == "ok" for r in res)
    ids = [r["doc_id"] for r in res]
    stored = db.one("SELECT COUNT(*) AS n, COUNT(embedding) AS e FROM chunks WHERE doc_id = ANY(%s)", (ids,))
    assert stored["n"] > 0 and stored["e"] == stored["n"]
    assert "pgvector" in c.get("/api/config").json()["retrieval"]
    hits = c.get("/api/search", params={"q": "weeks of paid parental leave", "mode": "semantic"}).json()["hits"]
    assert hits and "Leave_Policy" in hits[0]["doc_name"]
    hits = c.get("/api/search", params={"q": "operating margin", "mode": "hybrid"}).json()["hits"]
    assert "Annual_Report" in hits[0]["doc_name"]


def test_demo_account_opens_with_sample_documents():
    c = TestClient(app)
    assert c.post("/api/auth/demo").json() == {"email": "demo@docintel.local"}
    docs = c.get("/api/documents").json()
    assert len(docs) == 4
    assert TestClient(app).post("/api/auth/demo").status_code == 200       # a second visitor shares it
    assert len(c.get("/api/documents").json()) == 4                        # and samples are not loaded twice


def test_pdf_is_restored_from_the_database_when_the_disk_copy_is_gone():
    from app.config import PDF_DIR
    doc = client.get("/api/documents").json()[0]
    (PDF_DIR / doc["filename"]).unlink()                                   # what a host does on restart
    assert client.get(f"/api/documents/{doc['id']}/page/1").status_code == 200
    assert (PDF_DIR / doc["filename"]).exists()
