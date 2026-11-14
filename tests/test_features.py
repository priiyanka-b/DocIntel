"""Tests for compare, extraction, study tools, annotations and report export."""
import io
import json
import zipfile

import pymupdf
import pytest

import test_api as T
from test_api import _mock_server, client

N_DOCS = 4  # Acme, Policy v1, Policy v2, RAG primer


@pytest.fixture(scope="module", autouse=True)
def docs():
    client.post("/api/samples")
    ds = {d["name"]: d for d in client.get("/api/documents").json()}
    return ds


def _id(docs, part):
    return next(d["id"] for n, d in docs.items() if part in n)


def _llm(monkeypatch, port):
    return T._use_provider(monkeypatch, port)


# ---------------------------------------------------------------- extraction
def test_extract_rules_based(docs):
    v2 = _id(docs, "Policy_v2")
    res = client.post("/api/extract", json={"doc_ids": [v2]}).json()
    by = {}
    for r in res["rows"]:
        by.setdefault(r["type"], []).append(r["value"])
    assert "July 1, 2026" in by["Date"]
    assert "$900" in by["Amount"] and "$1,200" in by["Amount"]
    assert "people-ops@northwind.example" in by["Email"]
    assert res["counts"]["Requirement"] >= 1
    assert all(r["page"] >= 1 and r["context"] for r in res["rows"])
    only = client.post("/api/extract", json={"doc_ids": [v2], "groups": ["amounts"]}).json()
    assert {r["type"] for r in only["rows"]} == {"Amount"}


def test_extract_dates_in_many_formats():
    from app.extract import DATE_RX
    text = "Results on 20th October 2026, submit by 9th November, final Oct 5, held 2026-12-01 or 14/02/2027; see Q3 2026."
    found = [m.group(0) for m in DATE_RX.finditer(text)]
    assert found == ["20th October 2026", "9th November", "Oct 5", "2026-12-01", "14/02/2027", "Q3 2026"]
    assert not DATE_RX.search("Unused days up to a maximum of 10 may be carried over")  # the verb, not the month
    assert DATE_RX.search("Registration closes 5 May 2026").group(0) == "5 May 2026"


def test_extract_csv(docs):
    r = client.post("/api/extract", json={"doc_ids": [_id(docs, "Annual")], "format": "csv"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert r.content.startswith(b"\xef\xbb\xbf") and "Type,Value,Context,Document,Page" in r.text


def test_extract_custom_needs_llm(docs):
    r = client.post("/api/extract", json={"doc_ids": [_id(docs, "Policy_v2")], "fields": ["Benefit", "Amount"]})
    assert r.status_code == 400 and "LLM" in r.json()["detail"]


def test_extract_custom_with_llm(docs, monkeypatch):
    reply = '```json\n[{"Benefit": "Home office stipend", "Amount": "$900", "page": 1}, {"Benefit": "Learning budget", "Amount": "$1,200", "page": 2}]\n```'
    srv, _ = _mock_server(8767, reply=reply)
    llm = _llm(monkeypatch, 8767)
    try:
        res = client.post("/api/extract", json={"doc_ids": [_id(docs, "Policy_v2")], "fields": ["Benefit", "Amount"]}).json()
        assert res["mode"] == "custom" and res["columns"] == ["Benefit", "Amount", "document", "page"]
        assert {r["Benefit"] for r in res["rows"]} == {"Home office stipend", "Learning budget"}
    finally:
        srv.should_exit = True
        monkeypatch.undo()
        llm.provider(refresh=True)


# ---------------------------------------------------------------- compare
def test_compare_versions(docs):
    a, b = _id(docs, "Policy.pdf"), _id(docs, "Policy_v2")
    r = client.post("/api/compare", json={"doc_a": a, "doc_b": b}).json()
    assert r["counts"]["changed"] >= 4 and r["similarity"] > 40
    assert any(op == "ins" and "Learning Budget" in t for x in r["items"] for op, t in x.get("diff_b", []))  # new section shows as an insertion
    assert "$750" in r["facts"]["Amount"]["only_a"] and "$900" in r["facts"]["Amount"]["only_b"]
    ch = next(x for x in r["items"] if x["kind"] == "changed" and "stipend" in x["a"]["text"])
    assert any(op == "del" and "750" in t for op, t in ch["diff_a"])
    assert any(op == "ins" and "900" in t for op, t in ch["diff_b"])
    assert "".join(t for _, t in ch["diff_a"]) == ch["a"]["text"]  # diff reconstructs the original text


def test_compare_unrelated_and_errors(docs):
    r = client.post("/api/compare", json={"doc_a": _id(docs, "Annual"), "doc_b": _id(docs, "Policy_v2")}).json()
    assert r["similarity"] < 25 and r["counts"]["only_a"] >= 1 and r["counts"]["only_b"] >= 1
    assert client.post("/api/compare", json={"doc_a": 1, "doc_b": 1}).status_code == 400
    assert client.post("/api/compare", json={"doc_a": 1, "doc_b": 99999}).status_code == 404
    assert client.post("/api/compare/ai", json={"doc_a": 1, "doc_b": 2}).status_code == 400  # no LLM


def test_compare_ai_with_llm(docs, monkeypatch):
    srv, seen = _mock_server(8768, reply="- Stipend rose from $750 to $900 (A p.1, B p.1)")
    llm = _llm(monkeypatch, 8768)
    try:
        r = client.post("/api/compare/ai", json={"doc_a": _id(docs, "Policy.pdf"), "doc_b": _id(docs, "Policy_v2"), "focus": "money"})
        assert r.status_code == 200 and "$900" in r.json()["summary"]
        assert "CHANGED" in seen["body"]["messages"][-1]["content"] and "money" in seen["body"]["messages"][-1]["content"]
    finally:
        srv.should_exit = True
        monkeypatch.undo()
        llm.provider(refresh=True)


# ---------------------------------------------------------------- study
def test_suggestions_local(docs):
    r = client.get(f"/api/documents/{_id(docs, 'Policy_v2')}/suggestions").json()
    assert r["mode"] == "local" and r["questions"][0] == "What is this document about?"
    assert any("dates" in q for q in r["questions"]) and len(r["questions"]) <= 8


def test_faq_local_answers_come_from_document(docs):
    r = client.post(f"/api/documents/{_id(docs, 'Policy_v2')}/faq", json={}).json()
    assert r["mode"] == "local" and len(r["items"]) >= 4
    assert all(i["q"] and i["a"] and i["page"] for i in r["items"])
    dates = next(i for i in r["items"] if "dates" in i["q"])
    assert "July 1, 2026" in dates["a"]


def test_quiz_local_is_valid(docs):
    d = _id(docs, "Policy_v2")
    r = client.post(f"/api/documents/{d}/quiz", json={"n": 8}).json()
    assert r["mode"] == "local" and len(r["items"]) >= 4
    for it in r["items"]:
        assert len(it["options"]) == 4 and len(set(it["options"])) == 4 and "_____" in it["q"]
        assert it["options"][it["answer"]] in it["explanation"]  # the keyed answer is really in the source sentence
    again = client.post(f"/api/documents/{d}/quiz", json={"n": 8}).json()
    assert [i["q"] for i in again["items"]] == [i["q"] for i in r["items"]]  # deterministic per seed
    other = client.post(f"/api/documents/{d}/quiz", json={"n": 8, "seed": 5}).json()
    assert [i["q"] for i in other["items"]] != [i["q"] for i in r["items"]]


def test_quiz_with_llm(docs, monkeypatch):
    reply = json.dumps([{"q": "How many weeks do primary caregivers get?", "options": ["8", "20", "10", "12"],
                         "answer": 1, "explanation": "Primary caregivers get 20 weeks.", "page": 2},
                        {"q": "bad: duplicate options", "options": ["a", "a", "b", "c"], "answer": 0}])
    srv, _ = _mock_server(8769, reply=reply)
    llm = _llm(monkeypatch, 8769)
    try:
        r = client.post(f"/api/documents/{_id(docs, 'Policy_v2')}/quiz", json={"n": 5}).json()
        assert r["mode"] == "llm" and len(r["items"]) == 1  # malformed question dropped
        it = r["items"][0]
        assert it["options"][it["answer"]] == "20" and it["page"] == 2
    finally:
        srv.should_exit = True
        monkeypatch.undo()
        llm.provider(refresh=True)


# ---------------------------------------------------------------- annotations
def test_page_words_and_annotations(docs):
    d = _id(docs, "Policy_v2")
    w = client.get(f"/api/documents/{d}/page/1/words").json()
    assert w["words"] and all(0 <= x[0] <= 1 and 0 <= x[1] <= 1 and len(x) == 6 for x in w["words"])
    assert client.get(f"/api/documents/{d}/page/99/words").status_code == 404
    body = {"doc_id": d, "page": 1, "text": "home office stipend", "rects": [[0.1, 0.2, 0.5, 0.23]], "color": "green", "note": "check this"}
    a = client.post("/api/annotations", json=body).json()
    assert a["id"] and a["color"] == "green" and a["rects"] == [[0.1, 0.2, 0.5, 0.23]] and a["doc_name"]
    assert client.post("/api/annotations", json={**body, "rects": [[1, 2]]}).status_code == 400
    assert client.post("/api/annotations", json={**body, "doc_id": 9999}).status_code == 404
    p = client.patch(f"/api/annotations/{a['id']}", json={"note": "updated", "color": "bogus"}).json()
    assert p["note"] == "updated" and p["color"] == "green"  # invalid colour ignored
    assert [x["id"] for x in client.get("/api/annotations", params={"doc_id": d, "page": 1}).json()] == [a["id"]]
    assert client.get("/api/stats").json()["annotations"] == 1

    pdf = client.get(f"/api/documents/{d}/annotated.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
        annots = list(doc[0].annots())
        assert len(annots) == 1 and annots[0].info["content"] == "updated"


# ---------------------------------------------------------------- report
def _report(docs, fmt, **inc):
    include = {"summaries": True, "facts": True, "bookmarks": True, "annotations": True, **inc}
    return client.post("/api/report", json={"title": "My Report: Q&A", "format": fmt, "doc_ids": [_id(docs, "Policy_v2")],
                                            "include": include})


def test_report_formats(docs):
    chat = T._stream({"question": "What is the home office stipend?", "doc_ids": [_id(docs, "Policy_v2")]})["chat_id"]
    md = client.post("/api/report", json={"title": "R", "format": "md", "doc_ids": [_id(docs, "Policy_v2")], "chat_id": chat,
                                          "include": {"summaries": True, "facts": True, "chat": True, "annotations": True}})
    assert md.status_code == 200 and "# R" in md.text and "## Key facts" in md.text and "$900" in md.text
    assert "Q: What is the home office stipend?" in md.text and "check" in md.text.lower() or "updated" in md.text

    html = _report(docs, "html")
    assert html.text.startswith("<!doctype html>") and "<table>" in html.text and "&amp;" in html.text

    pdf = _report(docs, "pdf")
    assert pdf.content[:4] == b"%PDF"
    with pymupdf.open(stream=pdf.content, filetype="pdf") as doc:
        text = "".join(p.get_text() for p in doc)
    assert "Key facts" in text and "Highlights" in text

    docx = _report(docs, "docx")
    z = zipfile.ZipFile(io.BytesIO(docx.content))
    assert {"[Content_Types].xml", "word/document.xml", "word/styles.xml"} <= set(z.namelist())
    try:
        import docx as pydocx
    except ImportError:
        return
    d = pydocx.Document(io.BytesIO(docx.content))
    assert d.paragraphs[0].text == "My Report: Q&A" and len(d.tables) >= 2
    assert any("Key facts" in p.text for p in d.paragraphs)


def test_report_validation(docs):
    assert client.post("/api/report", json={"format": "exe", "doc_ids": [1]}).status_code == 400
    assert client.post("/api/report", json={"format": "pdf", "doc_ids": []}).status_code == 400


def test_report_handles_odd_characters(docs):
    d = _id(docs, "Policy_v2")
    client.post("/api/annotations", json={"doc_id": d, "page": 1, "text": "Weird ● ○ → ≥ \x0b control", "rects": [[0, 0, 1, 0.1]]})
    for fmt in ("pdf", "docx", "html", "md"):
        assert _report(docs, fmt).status_code == 200, fmt


# ---------------------------------------------------------------- list-type questions without an LLM
def test_list_questions_answered_from_extracted_facts(docs):
    v2 = _id(docs, "Policy_v2")
    r = T._stream({"question": "What are the important dates and deadlines?", "doc_ids": [v2]})
    assert r["answer"].startswith("**Dates & deadlines**") and "July 1, 2026" in r["answer"]
    assert r["sources"] and all(s["page"] >= 1 and s["doc_id"] == v2 for s in r["sources"])
    assert "10 may" not in r["answer"].lower()
    r = T._stream({"question": "What is the home office stipend?", "doc_ids": [v2]})
    assert r["answer"].startswith("**Amounts") and "$900" in r["answer"] and "$1,200" not in r["answer"]  # filtered to the question
    r = T._stream({"question": "Who can I contact?", "doc_ids": [v2]})
    assert "people-ops@northwind.example" in r["answer"]


def test_list_questions_use_the_llm_when_connected(docs, monkeypatch):
    srv, _ = _mock_server(8770, reply="Written by the model [1].")
    llm = _llm(monkeypatch, 8770)
    try:
        r = T._stream({"question": "What are the important dates and deadlines?", "doc_ids": [_id(docs, "Policy_v2")]})
        assert r["answer"] == "Written by the model [1]."
    finally:
        srv.should_exit = True
        monkeypatch.undo()
        llm.provider(refresh=True)


def test_quiz_never_blanks_part_of_a_time(docs):
    for seed in range(6):
        r = client.post(f"/api/documents/{_id(docs, 'Policy_v2')}/quiz", json={"n": 12, "seed": seed}).json()
        for it in r["items"]:
            assert ":_____" not in it["q"] and "_____:" not in it["q"], it["q"]


# (kept last: it deletes a document the tests above rely on)
def test_delete_document_removes_annotations_and_cache(docs):
    d = _id(docs, "Policy_v2")
    client.get(f"/api/documents/{d}/suggestions")
    assert client.get("/api/annotations", params={"doc_id": d}).json()
    client.delete(f"/api/documents/{d}")
    assert client.get("/api/annotations", params={"doc_id": d}).json() == []
