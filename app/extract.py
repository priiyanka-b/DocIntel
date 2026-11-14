"""Structured extraction: pull dates, amounts, percentages, contacts and rules/requirements out of
document text as table rows (works offline), plus optional LLM-driven custom-field extraction."""
import json
import re

from . import db, llm
from .pdf_parser import SENT_SPLIT
from .retrieval import tokenize

MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|(?-i:May)|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|"
         r"Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
ORD = r"(?:st|nd|rd|th)?"

DATE_RX = re.compile("|".join([
    rf"\b\d{{1,2}}{ORD}\s+(?:of\s+)?{MONTH}\.?,?\s+\d{{4}}\b",          # 20th October 2026
    rf"\b{MONTH}\.?\s+\d{{1,2}}{ORD},?\s+\d{{4}}\b",                     # October 20, 2026
    rf"\b\d{{1,2}}{ORD}\s+(?:of\s+)?{MONTH}\b",                          # 20th October
    rf"\b{MONTH}\.?\s+\d{{1,2}}{ORD}\b",                                 # Oct 20
    rf"\b{MONTH}\s+\d{{4}}\b",                                           # October 2026
    r"\b\d{4}-\d{2}-\d{2}\b",                                            # 2026-10-20
    r"\b\d{1,2}[/-]\d{1,2}[/-]\d{2,4}\b",                                # 20/10/2026
    r"\b(?:Q[1-4]|FY)\s?\d{2,4}\b",                                      # Q3 2026, FY25
]), re.I)
MONEY_RX = re.compile(
    r"(?:(?:₹|Rs\.?|INR|USD|US\$|\$|€|£)\s?\d[\d,]*(?:\.\d+)?(?:\s?(?:lakhs?|crores?|million|billion|thousand|bn|[kKmM])\b)?)"
    r"|(?:\b\d[\d,]*(?:\.\d+)?\s?(?:lakhs?|crores?|million|billion|thousand)\b(?:\s?(?:rupees|dollars|INR|USD))?)"
    r"|(?:\b\d[\d,]*(?:\.\d+)?\s?(?:rupees|dollars|USD|INR|euros)\b)", re.I)
PCT_RX = re.compile(r"\b\d+(?:\.\d+)?\s?%")
EMAIL_RX = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
URL_RX = re.compile(r"https?://[^\s)>\]]+|\bwww\.[^\s)>\]]+")
PHONE_RX = re.compile(r"\+\d{1,3}[\s-]?\d[\d\s-]{7,13}\d|\(\d{3}\)\s?\d{3}-\d{4}|\b\d{3}-\d{3}-\d{4}\b|\b\d{10}\b")
REQ_RX = re.compile(r"\b(must|shall|required|requires?|mandatory|should|need(?:s)? to|eligible|eligibility|only if|"
                    r"prohibited|not allowed|not permitted|may not|forbidden|strictly|disqualif\w*|penali[sz]\w*|"
                    r"flagged|violation)\b", re.I)
PROHIB_RX = re.compile(r"\b(prohibited|not allowed|not permitted|may not|forbidden|disqualif\w*|penali[sz]\w*|"
                       r"violation|must not|shall not|cannot|can not)\b", re.I)

TYPES = {  # key -> (label, regex)
    "dates": ("Date", DATE_RX), "amounts": ("Amount", MONEY_RX), "percentages": ("Percentage", PCT_RX),
    "emails": ("Email", EMAIL_RX), "urls": ("Link", URL_RX), "phones": ("Phone", PHONE_RX),
}
GROUPS = {  # what the UI offers -> underlying keys
    "dates": ["dates"], "amounts": ["amounts"], "percentages": ["percentages"],
    "contacts": ["emails", "phones", "urls"], "rules": ["rules"],
}
CAP_PER_TYPE = 250


def _context(text: str, start: int, end: int, width: int = 230) -> str:
    """The sentence around a match, trimmed to a readable window."""
    pos = 0
    for s in SENT_SPLIT.split(text):
        i = text.find(s, pos)
        if i < 0:
            continue
        pos = i + len(s)
        if i <= start < i + len(s):
            if len(s) <= width:
                return s.strip()
            a = max(0, start - i - width // 2)
            b = min(len(s), a + width)
            return ("…" if a else "") + s[a:b].strip() + ("…" if b < len(s) else "")
    a = max(0, start - width // 2)
    return text[a:a + width].strip()


def _norm_ctx(s: str) -> str:
    return re.sub(r"\W+", "", s.lower())[:60]


def rows_for_doc(doc: dict, groups: list[str]) -> list[dict]:
    keys = []
    for g in groups:
        keys += GROUPS.get(g, [])
    chunks = db.doc_chunks(doc["id"])
    rows, seen = [], set()
    counts: dict = {}

    def add(kind, value, ctx, page):
        k = (kind, value.lower().strip(), _norm_ctx(ctx))
        if k in seen or counts.get(kind, 0) >= CAP_PER_TYPE:
            return
        seen.add(k)
        counts[kind] = counts.get(kind, 0) + 1
        rows.append({"doc_id": doc["id"], "document": doc["name"], "type": kind, "value": value.strip(),
                     "context": ctx, "page": page})

    for c in chunks:
        text = c["text"]
        taken: list[tuple[int, int]] = []
        for key in keys:
            if key == "rules":
                continue
            label, rx = TYPES[key]
            for m in rx.finditer(text):
                if key in ("dates", "amounts") and any(a <= m.start() < b for a, b in taken):
                    continue  # a number already consumed by a longer date/amount
                if key == "phones" and any(a <= m.start() < b for a, b in taken):
                    continue
                taken.append((m.start(), m.end()))
                val = m.group(0).rstrip(".,;")
                if key == "urls":
                    val = val.rstrip(")")
                add(label, val, _context(text, m.start(), m.end()), c["page"])
        if "rules" in keys:
            for s in SENT_SPLIT.split(text):
                s = s.strip()
                if 30 <= len(s) <= 400 and REQ_RX.search(s):
                    m = REQ_RX.search(s)
                    kind = "Prohibition" if PROHIB_RX.search(s) else "Requirement"
                    add(kind, m.group(0).lower(), s if len(s) <= 260 else s[:257] + "…", c["page"])
    order = {"Date": 0, "Amount": 1, "Percentage": 2, "Email": 3, "Phone": 4, "Link": 5, "Requirement": 6, "Prohibition": 7}
    rows.sort(key=lambda r: (r["page"], order.get(r["type"], 9)))
    return rows


def run(doc_ids: list[int], groups: list[str] | None = None, fields: list[str] | None = None) -> dict:
    docs = [d for d in (db.get_document(i) for i in doc_ids) if d]
    if fields:
        return run_custom(docs, fields)
    groups = [g for g in (groups or list(GROUPS)) if g in GROUPS] or list(GROUPS)
    rows = []
    for d in docs:
        rows += rows_for_doc(d, groups)
    counts: dict = {}
    for r in rows:
        counts[r["type"]] = counts.get(r["type"], 0) + 1
    return {"mode": "rules", "columns": ["type", "value", "context", "document", "page"], "rows": rows, "counts": counts}


# ------------------------------------------------------------ custom fields (LLM)
def _parse_json_array(text: str):
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.I)
    a, b = text.find("["), text.rfind("]")
    if a >= 0 and b > a:
        try:
            return json.loads(text[a:b + 1])
        except ValueError:
            pass
    out = []
    for m in re.finditer(r"\{[^{}]*\}", text):  # salvage individual objects from a truncated reply
        try:
            out.append(json.loads(m.group(0)))
        except ValueError:
            continue
    return out


def _windows(chunks: list[dict], size: int = 9000, max_windows: int = 4) -> list[str]:
    wins, cur, n = [], [], 0
    for c in chunks:
        line = f"(p.{c['page']}) {c['text']}"
        if n + len(line) > size and cur:
            wins.append("\n".join(cur))
            cur, n = [], 0
        cur.append(line)
        n += len(line)
    if cur:
        wins.append("\n".join(cur))
    if len(wins) > max_windows:  # keep evenly spaced windows for very long documents
        step = len(wins) / max_windows
        wins = [wins[int(i * step)] for i in range(max_windows)]
    return wins


def run_custom(docs: list[dict], fields: list[str]) -> dict:
    if not llm.available():
        raise RuntimeError("Custom fields need an LLM. Connect a free one (Gemini/Groq/Ollama), see README.")
    fields = [f.strip() for f in fields if f.strip()][:10]
    rows = []
    for d in docs:
        for win in _windows(db.doc_chunks(d["id"])):
            prompt = (f"From the document excerpt below, extract every record as a table with these columns: "
                      f"{', '.join(fields)}.\nReturn ONLY a JSON array of objects. Use exactly these keys: "
                      f"{json.dumps(fields)} plus an integer key \"page\" (the (p.N) the record came from). "
                      f"Use null when a value is missing. Do not invent data.\n\nExcerpt:\n{win}")
            reply = llm.complete("You extract structured data from documents and answer only with JSON.", prompt, 1800, "extract")
            for obj in _parse_json_array(reply):
                if isinstance(obj, dict):
                    row = {f: ("" if obj.get(f) is None else str(obj.get(f))) for f in fields}
                    row["document"], row["page"] = d["name"], obj.get("page") if isinstance(obj.get("page"), int) else ""
                    row["doc_id"] = d["id"]
                    if any(row[f] for f in fields) and row not in rows:
                        rows.append(row)
    return {"mode": "custom", "columns": fields + ["document", "page"], "rows": rows, "counts": {"Records": len(rows)}}


def to_csv(result: dict) -> str:
    import csv
    import io
    buf = io.StringIO()
    cols = result["columns"]
    w = csv.writer(buf)
    w.writerow([c.capitalize() for c in cols])
    for r in result["rows"]:
        w.writerow([r.get(c, "") for c in cols])
    return buf.getvalue()


def fact_sets(doc_id: int) -> dict:
    """{label: set(values)} for dates/amounts/percentages — used by document comparison."""
    doc = db.get_document(doc_id)
    out: dict = {"Date": set(), "Amount": set(), "Percentage": set()}
    for r in rows_for_doc(doc, ["dates", "amounts", "percentages"]):
        out[r["type"]].add(r["value"])
    return out


# ------------------------------------------------- answers to list-type questions (no LLM needed)
INTENTS = [
    (re.compile(r"\b(rules?|requirements?|eligib\w*|prohibit\w*|allowed|penalt\w*|disqualif\w*|restrictions?|must|obligations?)\b", re.I),
     ["rules"], "Rules & requirements"),
    (re.compile(r"\b(dates?|deadlines?|schedule|timeline|due|calendar|when)\b", re.I), ["dates"], "Dates & deadlines"),
    (re.compile(r"\b(costs?|prices?|fees?|amounts?|prizes?|budgets?|salary|salaries|how much|money|payments?|stipends?|allowances?)\b", re.I),
     ["amounts", "percentages"], "Amounts & figures"),
    (re.compile(r"\b(contact|e-?mail|phone|reach|website|links?)\b", re.I), ["contacts"], "Contact details"),
]
_GENERIC = set(tokenize("important dates deadlines deadline schedule timeline when due calendar amounts costs fees prices prize "
                        "budget money payment contact email phone reach website link requirements rules eligibility prohibited "
                        "allowed penalties restrictions obligations document mentioned list what which who how much are the"))


def answer_from_rows(question: str, doc_ids: list[int], limit: int = 8):
    """For questions like 'what are the deadlines?' answer straight from extracted facts.
    Returns {"text", "sources"} or None when the question isn't a list-type question."""
    intent = next(((g, label) for rx, g, label in INTENTS if rx.search(question)), None)
    if not intent:
        return None
    groups, label = intent
    docs = [d for d in (db.get_document(i) for i in doc_ids) if d]
    rows = []
    for d in docs:
        rows += rows_for_doc(d, groups)
    if not rows:
        return None
    content = {t for t in tokenize(question) if t not in _GENERIC}
    if content:
        scored = [(len(content & set(tokenize(r["context"] + " " + r["value"]))), r) for r in rows]
        if any(sc for sc, _ in scored):
            rows = [r for sc, r in sorted(scored, key=lambda x: -x[0]) if sc]
    lines, sources, seen, idx = [], [], set(), {}
    for r in rows:
        key = _norm_ctx(r["context"])
        if key in seen:
            continue
        seen.add(key)
        sk = (r["doc_id"], r["page"])
        if sk not in idx:
            if len(sources) >= limit:
                continue
            idx[sk] = len(sources) + 1
            sources.append({"n": idx[sk], "chunk_id": 0, "doc_id": r["doc_id"], "doc_name": r["document"], "page": r["page"],
                            "snippet": r["context"], "text": r["context"], "score": 1.0, "terms": [r["value"]]})
        prefix = f"**{r['document'].rsplit('.', 1)[0].replace('_', ' ')}** — " if len(docs) > 1 else ""
        lines.append(f"- {prefix}{r['context']} [{idx[sk]}]")
        if len(lines) >= limit:
            break
    if not lines:
        return None
    head = f"**{label}** *(extractive mode — connect a free LLM for written answers, see README)*\n\n"
    return {"text": head + "\n".join(lines) + "\n", "sources": sources}
