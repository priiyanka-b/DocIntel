"""Study tools: suggested questions, FAQ, and quizzes/flashcards. Everything has a rule-based
offline version; with an LLM connected the questions are written by the model instead."""
import hashlib
import json
import random
import re

from . import db, extract, llm, retrieval
from .insights import extractive_summary
from .pdf_parser import SENT_SPLIT

GENERIC_KW = {"document", "page", "section", "following", "include", "includes", "including", "also", "may",
              "will", "used", "use", "using", "year", "new", "one", "two", "three", "round"}


def _mode() -> str:
    p = llm.provider()
    return f"llm:{p['name']}:{p['model']}" if p else "local"


def _sample_text(doc_id: int, limit: int = 14000) -> str:
    chunks = db.doc_chunks(doc_id)
    step = max(1, len(chunks) * 900 // limit)
    out, n = [], 0
    for c in chunks[::step]:
        line = f"(p.{c['page']}) {c['text']}"
        if n + len(line) > limit:
            break
        out.append(line)
        n += len(line)
    return "\n".join(out)


def _json(text: str):
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I)
    for opener, closer in (("[", "]"), ("{", "}")):
        a, b = text.find(opener), text.rfind(closer)
        if a >= 0 and b > a:
            try:
                return json.loads(text[a:b + 1])
            except ValueError:
                continue
    return None


# ------------------------------------------------------------------ suggestions
def suggestions(doc_id: int, refresh: bool = False) -> dict:
    mode = _mode()
    key = f"suggest:{mode}"
    if not refresh and (c := db.cache_get(doc_id, key)):
        return c
    doc = db.get_document(doc_id)
    qs = None
    if mode != "local":
        try:
            reply = llm.complete("You write helpful questions a reader would ask about a document. Reply only with JSON.",
                                 "Write 8 specific, varied questions that this document can answer (facts, dates, rules, "
                                 "numbers, how/why). Return ONLY a JSON array of strings.\n\n" + _sample_text(doc_id, 9000), 600)
            data = _json(reply)
            if isinstance(data, list):
                qs = [str(x).strip() for x in data if str(x).strip()][:8]
        except Exception:
            qs = None
    if not qs:
        qs = _local_questions(doc)
        mode = "local"
    out = {"mode": "llm" if mode != "local" else "local", "questions": qs}
    db.cache_set(doc_id, key, out)
    return out


def _local_questions(doc: dict) -> list[str]:
    rows = extract.rows_for_doc(doc, ["dates", "amounts", "contacts", "rules"])
    kinds = {r["type"] for r in rows}
    qs = ["What is this document about?"]
    if "Date" in kinds:
        qs.append("What are the important dates and deadlines?")
    if "Requirement" in kinds:
        qs.append("What are the requirements and rules?")
    if "Prohibition" in kinds:
        qs.append("What is prohibited or penalised?")
    if "Amount" in kinds:
        qs.append("What amounts, costs or prizes are mentioned?")
    if kinds & {"Email", "Phone", "Link"}:
        qs.append("Who can I contact, and how?")
    for kw in doc["keywords"]:
        if len(qs) >= 8:
            break
        if kw.lower() in GENERIC_KW or len(kw) < 4:
            continue
        qs.append(f"What does it say about {kw}?")
    return qs[:8]


# ------------------------------------------------------------------ FAQ
FAQ_ROUTES = [  # question text -> row types used to answer it locally
    (re.compile(r"dates and deadlines", re.I), ["Date"]),
    (re.compile(r"requirements and rules", re.I), ["Requirement"]),
    (re.compile(r"prohibited or penal", re.I), ["Prohibition"]),
    (re.compile(r"amounts, costs", re.I), ["Amount", "Percentage"]),
    (re.compile(r"contact", re.I), ["Email", "Phone", "Link"]),
]


def faq(doc_id: int, refresh: bool = False) -> dict:
    mode = _mode()
    key = f"faq:{mode}"
    if not refresh and (c := db.cache_get(doc_id, key)):
        return c
    doc = db.get_document(doc_id)
    items = None
    if mode != "local":
        try:
            reply = llm.complete(
                "You write accurate FAQs from documents. Reply only with JSON.",
                "Write 8 frequently-asked questions with short, accurate answers (1-3 sentences) using ONLY the text below. "
                "Return ONLY a JSON array of objects {\"q\": string, \"a\": string, \"page\": integer from the (p.N) tag}.\n\n"
                + _sample_text(doc_id, 12000), 1800)
            data = _json(reply)
            if isinstance(data, list):
                items = [{"q": str(x["q"]), "a": str(x["a"]), "page": x.get("page") if isinstance(x.get("page"), int) else None}
                         for x in data if isinstance(x, dict) and x.get("q") and x.get("a")][:10]
        except Exception:
            items = None
    if not items:
        items, mode = _local_faq(doc), "local"
    out = {"mode": "llm" if mode != "local" else "local", "items": items}
    db.cache_set(doc_id, key, out)
    return out


def _local_faq(doc: dict) -> list[dict]:
    items = []
    all_rows = extract.rows_for_doc(doc, ["dates", "amounts", "percentages", "contacts", "rules"])
    for q in _local_questions(doc):
        if q.startswith("What is this document"):
            items.append({"q": q, "a": doc.get("summary") or extractive_summary(" ".join(c["text"] for c in db.doc_chunks(doc["id"]))),
                          "page": 1})
            continue
        route = next((types for rx, types in FAQ_ROUTES if rx.search(q)), None)
        if route:
            rows = [r for r in all_rows if r["type"] in route]
            if rows:
                lines, seen = [], set()
                for r in rows:
                    ctx = r["context"]
                    if ctx[:50] in seen:
                        continue
                    seen.add(ctx[:50])
                    lines.append(f"• {ctx}")
                    if len(lines) >= 5:
                        break
                items.append({"q": q, "a": "\n".join(lines), "page": rows[0]["page"]})
            continue
        hits = retrieval.search(q, k=4, doc_ids=[doc["id"]])
        best = llm.best_sentences(q, hits, 2)
        if best:
            items.append({"q": q, "a": " ".join(s for _, s, _ in best), "page": best[0][2]})
    return items


# ------------------------------------------------------------------ quiz
NUM_RX = re.compile(r"(?<![\d:.,])\d+(?:,\d{3})*(?:\.\d+)?(?![\d:])")  # skips times like 10:00


def _seed(doc_id, n, seed) -> random.Random:
    return random.Random(int(hashlib.md5(f"{doc_id}:{n}:{seed}".encode()).hexdigest()[:8], 16))


def quiz(doc_id: int, n: int = 8, seed: int = 0) -> dict:
    n = max(3, min(20, n))
    mode = _mode()
    doc = db.get_document(doc_id)
    rng = _seed(doc_id, n, seed)
    items = None
    if mode != "local":
        try:
            reply = llm.complete(
                "You write fair multiple-choice quiz questions from documents. Reply only with JSON.",
                f"Write {n} multiple-choice questions that test understanding of the document text below. Each has exactly 4 "
                "options, one correct. Vary difficulty; avoid trick questions; wrong options must be plausible. Return ONLY a JSON "
                "array of objects {\"q\": string, \"options\": [4 strings], \"answer\": integer 0-3, \"explanation\": string, "
                "\"page\": integer from the (p.N) tag}.\n\n" + _sample_text(doc_id, 12000), 2600)
            data = _json(reply)
            items = _clean_llm_quiz(data, rng) if isinstance(data, list) else None
        except Exception:
            items = None
    if not items:
        items, mode = _local_quiz(doc, n, rng), "local"
    return {"mode": "llm" if mode != "local" else "local", "doc_id": doc_id, "items": items[:n]}


def _clean_llm_quiz(data, rng) -> list[dict]:
    out = []
    for x in data:
        try:
            opts = [str(o).strip() for o in x["options"]]
            ans = int(x["answer"])
            if len(opts) != 4 or len(set(opts)) != 4 or not 0 <= ans < 4 or not str(x["q"]).strip():
                continue
        except (KeyError, TypeError, ValueError):
            continue
        correct = opts[ans]
        rng.shuffle(opts)
        out.append({"q": str(x["q"]).strip(), "options": opts, "answer": opts.index(correct),
                    "explanation": str(x.get("explanation", "")).strip(),
                    "page": x.get("page") if isinstance(x.get("page"), int) else None})
    return out


def _perturb_number(tok: str, rng) -> str:
    plain = tok.replace(",", "")
    try:
        v = float(plain)
    except ValueError:
        return tok
    if "." in plain:
        cands = [v * 2, v / 2, v + 1.5, v - 1.5, v * 1.5]
        return str(round(rng.choice([c for c in cands if c > 0] or [v + 1]), 1))
    cands = {v + 1, v - 1, v + 2, v * 2, max(1, v // 2), v + 5, v + 10, v - 2}
    cands = [int(c) for c in cands if c > 0 and int(c) != int(v)]
    pick = rng.choice(cands) if cands else int(v) + 3
    return f"{pick:,}" if "," in tok else str(pick)


def _local_quiz(doc: dict, n: int, rng) -> list[dict]:
    chunks = db.doc_chunks(doc["id"])
    sentences = []  # (page, sentence)
    seen = set()
    for c in chunks:
        for s in SENT_SPLIT.split(c["text"]):
            s = s.strip()
            if 45 <= len(s) <= 260 and s[:50] not in seen and not s.lower().startswith(("figure", "table")):
                seen.add(s[:50])
                sentences.append((c["page"], s))
    pools = {"Amount": [], "Percentage": [], "Date": []}
    for r in extract.rows_for_doc(doc, ["dates", "amounts", "percentages"]):
        pools[r["type"]].append(r["value"])
    nums = sorted({m.group(0) for _, s in sentences for m in NUM_RX.finditer(s) if len(m.group(0)) <= 6})
    kws = [k for k in doc["keywords"] if k.lower() not in GENERIC_KW and len(k) >= 4]

    def pick_blank(s):
        for kind in ("Amount", "Percentage", "Date"):
            rx = extract.TYPES[{"Amount": "amounts", "Percentage": "percentages", "Date": "dates"}[kind]][1]
            m = rx.search(s)
            if m:
                return kind, m.group(0).rstrip(".,;"), m.start(), m.end()
        for m in NUM_RX.finditer(s):
            if len(m.group(0)) <= 6:
                return "Number", m.group(0), m.start(), m.end()
        low = s.lower()
        for kw in kws:
            i = low.find(kw.lower())
            if i >= 0 and (i == 0 or not low[i - 1].isalnum()):
                return "Term", s[i:i + len(kw)], i, i + len(kw)
        return None

    def distractors(kind, ans, s):
        pool = {"Amount": pools["Amount"], "Percentage": pools["Percentage"], "Date": pools["Date"],
                "Number": nums, "Term": kws}[kind]
        cands = [x for x in dict.fromkeys(pool) if x.lower() != ans.lower() and x.lower() not in s.lower()]
        if kind == "Number":  # keep distractors the same size as the answer (no years offered for "10 days")
            cands = [x for x in cands if len(x) == len(ans)]
        rng.shuffle(cands)
        out = cands[:2] if kind == "Number" else cands[:3]
        guard = 0
        while len(out) < 3 and kind in ("Number", "Amount", "Percentage", "Date") and guard < 12:
            guard += 1
            if kind == "Date":
                d = NUM_RX.search(ans)
                alt = ans.replace(d.group(0), _perturb_number(d.group(0), rng), 1) if d else None
            else:
                num = NUM_RX.search(ans)
                alt = ans.replace(num.group(0), _perturb_number(num.group(0), rng), 1) if num else None
            if alt and alt != ans and alt not in out:
                out.append(alt)
        return out if len(out) == 3 else None

    # spread across pages: round-robin through pages
    by_page: dict = {}
    for page, s in sentences:
        by_page.setdefault(page, []).append(s)
    for lst in by_page.values():
        rng.shuffle(lst)
    order = []
    while any(by_page.values()):
        for page in sorted(by_page):
            if by_page[page]:
                order.append((page, by_page[page].pop()))
    items = []
    for page, s in order:
        blank = pick_blank(s)
        if not blank:
            continue
        kind, ans, a, b = blank
        wrong = distractors(kind, ans, s)
        if not wrong:
            continue
        opts = wrong + [ans]
        rng.shuffle(opts)
        shown = s[:a] + "_____" + s[b:]
        if len(shown) > 230:
            lo = max(0, a - 110)
            shown = ("…" if lo else "") + shown[lo:lo + 230].strip() + "…"
        items.append({"q": f"Fill in the blank: “{shown}”", "options": opts, "answer": opts.index(ans),
                      "explanation": f"From the document: “{s}”", "page": page})
        if len(items) >= n:
            break
    return items
