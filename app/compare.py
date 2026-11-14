"""Document comparison: align passages of two PDFs by similarity, classify them as same / changed /
only-in-one, produce word-level diffs, and diff the extracted facts (dates, amounts, percentages)."""
import difflib
import re

import numpy as np
from sklearn.feature_extraction.text import TfidfVectorizer

from . import db, extract, llm

CHANGED = 0.30  # minimum similarity for two passages to be treated as the same passage
TOKEN = re.compile(r"\s+|\w+|[^\w\s]", re.UNICODE)


def word_diff(a: str, b: str) -> tuple[list, list]:
    """Return (ops_a, ops_b): lists of [kind, text] with kind in {'eq','del'} / {'eq','ins'}."""
    ta, tb = TOKEN.findall(a), TOKEN.findall(b)
    sm = difflib.SequenceMatcher(a=ta, b=tb, autojunk=False)
    da, db_ = [], []
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            da.append(["eq", "".join(ta[i1:i2])])
            db_.append(["eq", "".join(tb[j1:j2])])
        else:
            if i2 > i1:
                da.append(["del", "".join(ta[i1:i2])])
            if j2 > j1:
                db_.append(["ins", "".join(tb[j1:j2])])
    return da, db_


def _squash(t: str) -> str:
    return re.sub(r"\s+", " ", t).strip()


def _pack(c):
    return {"page": c["page"], "text": c["text"]}


def compare(a_id: int, b_id: int) -> dict:
    da, dbb = db.get_document(a_id), db.get_document(b_id)
    if not da or not dbb:
        raise ValueError("Document not found")
    ca, cb = db.doc_chunks(a_id), db.doc_chunks(b_id)
    if not ca or not cb:
        raise ValueError("A document has no indexed text")

    vec = TfidfVectorizer(sublinear_tf=True, ngram_range=(1, 2), stop_words="english")
    m = vec.fit_transform([c["text"] for c in ca] + [c["text"] for c in cb])
    sim = (m[:len(ca)] @ m[len(ca):].T).toarray()

    # greedy one-to-one alignment, strongest pairs first
    pairs, used_a, used_b = [], set(), set()
    flat = np.dstack(np.unravel_index(np.argsort(-sim, axis=None), sim.shape))[0]
    for i, j in flat:
        if sim[i, j] < CHANGED:
            break
        if i in used_a or j in used_b:
            continue
        used_a.add(i)
        used_b.add(j)
        pairs.append((int(i), int(j), float(sim[i, j])))

    items = []
    for i, j, s in sorted(pairs):
        identical = _squash(ca[i]["text"]) == _squash(cb[j]["text"])
        kind = "same" if identical else "changed"  # a single changed number must still show up as a change
        item = {"kind": kind, "similarity": round(s, 2), "a": _pack(ca[i]), "b": _pack(cb[j])}
        if not identical:
            item["diff_a"], item["diff_b"] = word_diff(ca[i]["text"], cb[j]["text"])
        items.append(item)
    for i, c in enumerate(ca):
        if i not in used_a:
            items.append({"kind": "only_a", "a": _pack(c), "b": None, "similarity": 0, "_o": i})
    for j, c in enumerate(cb):
        if j not in used_b:
            items.append({"kind": "only_b", "a": None, "b": _pack(c), "similarity": 0, "_o": j})
    # reading order: A-side items by A position, B-only items by B position, matched pairs by A position
    pos_a = {id(x): k for k, x in enumerate(items)}
    items.sort(key=lambda x: (x["a"]["page"] if x["a"] else x["b"]["page"] + 0.5,
                              pos_a[id(x)]))
    for x in items:
        x.pop("_o", None)

    counts = {k: sum(1 for x in items if x["kind"] == k) for k in ("same", "changed", "only_a", "only_b")}
    matched = sum(p[2] for p in pairs)
    overall = round(100 * 2 * matched / (len(ca) + len(cb)), 1)

    fa, fb = extract.fact_sets(a_id), extract.fact_sets(b_id)
    facts = {}
    for label in fa:
        facts[label] = {"both": sorted(fa[label] & fb[label]), "only_a": sorted(fa[label] - fb[label]),
                        "only_b": sorted(fb[label] - fa[label])}
    ka, kb = set(da["keywords"]), set(dbb["keywords"])

    def info(d):
        return {"id": d["id"], "name": d["name"], "pages": d["pages"], "words": d["words"]}

    return {"a": info(da), "b": info(dbb), "similarity": overall, "counts": counts, "items": items,
            "facts": facts, "keywords": {"shared": sorted(ka & kb), "only_a": sorted(ka - kb), "only_b": sorted(kb - ka)}}


def ai_summary(result: dict, focus: str = "") -> str:
    """Ask the LLM to explain the differences, grounded in the aligned passages."""
    lines, n = [], 0
    for x in result["items"]:
        if x["kind"] == "same" or n >= 14:
            continue
        n += 1
        if x["kind"] == "changed":
            lines.append(f"CHANGED  A(p.{x['a']['page']}): {x['a']['text'][:420]}\n         B(p.{x['b']['page']}): {x['b']['text'][:420]}")
        elif x["kind"] == "only_a":
            lines.append(f"ONLY IN A (p.{x['a']['page']}): {x['a']['text'][:420]}")
        else:
            lines.append(f"ONLY IN B (p.{x['b']['page']}): {x['b']['text'][:420]}")
    if not lines:
        return "The two documents are essentially identical — no meaningful differences were found."
    a, b = result["a"]["name"], result["b"]["name"]
    prompt = (f"Document A is '{a}', document B is '{b}'. Below are the passages that differ between them.\n"
              f"{'Focus especially on: ' + focus + chr(10) if focus else ''}"
              "Write a concise comparison: a one-sentence verdict, then a bulleted list of the key differences "
              "(what changed, from what to what, or what exists in only one). Cite like (A p.2) or (B p.3). "
              "Do not mention anything not in the passages.\n\n" + "\n\n".join(lines))
    return llm.complete("You are a precise document-comparison analyst.", prompt, 900, "compare")
