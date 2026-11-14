"""Postgres persistence layer (users, documents, chunks, chats, messages, bookmarks, annotations).

Everything a user owns hangs off documents.user_id or chats.user_id. The auth dependency puts the
signed-in user's id in `current_user` for the request, and the queries below filter on it."""
import atexit
import json
import time
from contextvars import ContextVar

from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from .config import DATABASE_URL, EMBEDDING_DIM

current_user: ContextVar[int | None] = ContextVar("current_user", default=None)
uid = current_user.get

SCHEMA = f"""
CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;
CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS documents (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    filename TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    pages INTEGER NOT NULL,
    words INTEGER NOT NULL,
    title TEXT, author TEXT,
    summary TEXT,
    ai_summary TEXT,
    keywords TEXT,
    entities TEXT,
    page_words TEXT,
    scanned_pages INTEGER DEFAULT 0,
    uploaded_at DOUBLE PRECISION NOT NULL,
    UNIQUE (user_id, sha256)
);
CREATE TABLE IF NOT EXISTS chunks (
    id SERIAL PRIMARY KEY,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    idx INTEGER NOT NULL,
    text TEXT NOT NULL,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', text)) STORED,
    embedding vector({EMBEDDING_DIM})
);
CREATE TABLE IF NOT EXISTS files (
    doc_id INTEGER PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    data BYTEA NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_id);
CREATE INDEX IF NOT EXISTS idx_chunks_tsv ON chunks USING gin(tsv);
CREATE INDEX IF NOT EXISTS idx_chunks_emb ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE TABLE IF NOT EXISTS chats (
    id SERIAL PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS messages (
    id SERIAL PRIMARY KEY,
    chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    sources TEXT,
    created_at DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS annotations (
    id SERIAL PRIMARY KEY,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    text TEXT DEFAULT '',
    rects TEXT NOT NULL,
    color TEXT DEFAULT 'yellow',
    note TEXT DEFAULT '',
    created_at DOUBLE PRECISION NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_annot_doc ON annotations(doc_id, page);
CREATE TABLE IF NOT EXISTS doc_cache (
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (doc_id, kind)
);
CREATE TABLE IF NOT EXISTS bookmarks (
    id SERIAL PRIMARY KEY,
    doc_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    page INTEGER NOT NULL,
    text TEXT NOT NULL,
    note TEXT DEFAULT '',
    created_at DOUBLE PRECISION NOT NULL
);
CREATE TABLE IF NOT EXISTS llm_calls (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    ok BOOLEAN NOT NULL,
    latency_ms INTEGER NOT NULL,
    prompt_chars INTEGER NOT NULL,
    output_chars INTEGER NOT NULL,
    prompt_tokens INTEGER,
    output_tokens INTEGER,
    created_at DOUBLE PRECISION NOT NULL
);
"""

MINE = "SELECT id FROM documents WHERE user_id=%s"  # sub-select used to scope rows that hang off a document

pool = ConnectionPool(DATABASE_URL, kwargs={"row_factory": dict_row}, open=False)
atexit.register(pool.close)


def init():
    pool.open()
    with pool.connection() as c:
        c.execute(SCHEMA)


def query(sql, args=()):
    with pool.connection() as c:
        cur = c.execute(sql, args)
        return cur.fetchall() if cur.description else []


def one(sql, args=()):
    rows = query(sql, args)
    return rows[0] if rows else None


def execute(sql, args=()):
    query(sql, args)


def insert(sql, args=()):
    return one(sql + " RETURNING id", args)["id"]


# -------------------------------------------------------------------- users
def add_user(email, password_hash):
    return insert("INSERT INTO users(email, password_hash, created_at) VALUES(%s,%s,%s)", (email, password_hash, time.time()))


def get_user(email):
    return one("SELECT * FROM users WHERE email=%s", (email,))


# ---------------------------------------------------------------- documents
def _doc_out(d):
    if not d:
        return d
    for k in ("keywords", "entities", "page_words"):
        d[k] = json.loads(d[k]) if d.get(k) else ([] if k != "entities" else {})
    return d


def add_document(meta: dict, chunks: list[dict], data: bytes, embeddings=None) -> int:
    """Insert the document, its PDF bytes and its chunks in one transaction.
    `embeddings` is one vector per chunk, or None."""
    with pool.connection() as c:
        doc_id = c.execute(
            """INSERT INTO documents(user_id, name, filename, sha256, size, pages, words, title, author,
               summary, keywords, entities, page_words, scanned_pages, uploaded_at)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
            (uid(), meta["name"], meta["filename"], meta["sha256"], meta["size"], meta["pages"],
             meta["words"], meta.get("title"), meta.get("author"), meta.get("summary"),
             json.dumps(meta.get("keywords", [])), json.dumps(meta.get("entities", {})),
             json.dumps(meta.get("page_words", [])), meta.get("scanned_pages", 0), time.time()),
        ).fetchone()["id"]
        c.execute("INSERT INTO files(doc_id, data) VALUES(%s,%s)", (doc_id, data))
        vecs = ["[" + ",".join(f"{x:.6f}" for x in v) + "]" for v in embeddings] if embeddings is not None else [None] * len(chunks)
        c.cursor().executemany(
            "INSERT INTO chunks(doc_id, page, idx, text, embedding) VALUES(%s,%s,%s,%s,%s::vector)",
            [(doc_id, ch["page"], ch["idx"], ch["text"], v) for ch, v in zip(chunks, vecs)],
        )
        return doc_id


DOC_SELECT = "SELECT d.*, (SELECT COUNT(*) FROM chunks c WHERE c.doc_id=d.id) AS chunk_count FROM documents d"


def list_documents():
    return [_doc_out(r) for r in query(DOC_SELECT + " WHERE d.user_id=%s ORDER BY uploaded_at DESC", (uid(),))]


def get_document(doc_id):
    return _doc_out(one(DOC_SELECT + " WHERE d.id=%s AND d.user_id=%s", (doc_id, uid())))


def find_by_hash(sha):
    return one("SELECT id, name FROM documents WHERE sha256=%s AND user_id=%s", (sha, uid()))


def delete_document(doc_id):
    execute("DELETE FROM documents WHERE id=%s AND user_id=%s", (doc_id, uid()))


def set_ai_summary(doc_id, text):
    execute("UPDATE documents SET ai_summary=%s WHERE id=%s AND user_id=%s", (text, doc_id, uid()))


def file_bytes(doc_id):
    """The original PDF. Callers check the document with get_document() first."""
    row = one("SELECT data FROM files WHERE doc_id=%s", (doc_id,))
    return bytes(row["data"]) if row else None


def doc_chunks(doc_id):
    return query(f"SELECT id, page, idx, text FROM chunks WHERE doc_id=%s AND doc_id IN ({MINE}) ORDER BY page, idx",
                 (doc_id, uid()))


# -------------------------------------------------------------------- chats
def create_chat(title):
    return insert("INSERT INTO chats(user_id, title, created_at) VALUES(%s,%s,%s)", (uid(), title[:80], time.time()))


def list_chats():
    return query("SELECT * FROM chats WHERE user_id=%s ORDER BY created_at DESC", (uid(),))


def get_chat(chat_id):
    return one("SELECT * FROM chats WHERE id=%s AND user_id=%s", (chat_id, uid()))


def delete_chat(chat_id):
    execute("DELETE FROM chats WHERE id=%s AND user_id=%s", (chat_id, uid()))


def add_message(chat_id, role, content, sources=None):
    return insert(
        "INSERT INTO messages(chat_id, role, content, sources, created_at) VALUES(%s,%s,%s,%s,%s)",
        (chat_id, role, content, json.dumps(sources) if sources else None, time.time()),
    )


def get_messages(chat_id):
    """Callers check the chat with get_chat() first."""
    rows = query("SELECT * FROM messages WHERE chat_id=%s ORDER BY id", (chat_id,))
    for r in rows:
        r["sources"] = json.loads(r["sources"]) if r["sources"] else []
    return rows


def count_questions():
    return one("""SELECT COUNT(*) AS n FROM messages m JOIN chats c ON c.id=m.chat_id
                  WHERE m.role='user' AND c.user_id=%s""", (uid(),))["n"]


# ---------------------------------------------------------------- bookmarks
def add_bookmark(doc_id, page, text, note=""):
    return insert("INSERT INTO bookmarks(doc_id, page, text, note, created_at) VALUES(%s,%s,%s,%s,%s)",
                  (doc_id, page, text, note, time.time()))


def list_bookmarks():
    return query("""SELECT b.*, d.name AS doc_name FROM bookmarks b
                    JOIN documents d ON d.id=b.doc_id WHERE d.user_id=%s ORDER BY b.created_at DESC""", (uid(),))


def update_bookmark(bid, note):
    execute(f"UPDATE bookmarks SET note=%s WHERE id=%s AND doc_id IN ({MINE})", (note, bid, uid()))


def delete_bookmark(bid):
    execute(f"DELETE FROM bookmarks WHERE id=%s AND doc_id IN ({MINE})", (bid, uid()))


# -------------------------------------------------------------- annotations
def add_annotation(doc_id, page, text, rects, color="yellow", note=""):
    return insert("""INSERT INTO annotations(doc_id, page, text, rects, color, note, created_at)
                     VALUES(%s,%s,%s,%s,%s,%s,%s)""", (doc_id, page, text, json.dumps(rects), color, note, time.time()))


def list_annotations(doc_id=None, page=None):
    sql = "SELECT a.*, d.name AS doc_name FROM annotations a JOIN documents d ON d.id=a.doc_id WHERE d.user_id=%s"
    args = [uid()]
    if doc_id is not None:
        sql += " AND a.doc_id=%s"
        args.append(doc_id)
    if page is not None:
        sql += " AND a.page=%s"
        args.append(page)
    rows = query(sql + " ORDER BY a.doc_id, a.page, a.id", args)
    for r in rows:
        r["rects"] = json.loads(r["rects"])
    return rows


def get_annotation(aid):
    rows = [a for a in list_annotations() if a["id"] == aid]
    return rows[0] if rows else None


def update_annotation(aid, note=None, color=None):
    """Callers check the annotation with get_annotation() first."""
    if note is not None:
        execute("UPDATE annotations SET note=%s WHERE id=%s", (note, aid))
    if color is not None:
        execute("UPDATE annotations SET color=%s WHERE id=%s", (color, aid))


def delete_annotation(aid):
    execute(f"DELETE FROM annotations WHERE id=%s AND doc_id IN ({MINE})", (aid, uid()))


def count_annotations():
    return len(list_annotations())


# -------------------------------------------------------------------- cache
def cache_get(doc_id, kind):
    row = one("SELECT content FROM doc_cache WHERE doc_id=%s AND kind=%s", (doc_id, kind))
    return json.loads(row["content"]) if row else None


def cache_set(doc_id, kind, value):
    execute("""INSERT INTO doc_cache(doc_id, kind, content, created_at) VALUES(%s,%s,%s,%s)
               ON CONFLICT (doc_id, kind) DO UPDATE SET content=EXCLUDED.content, created_at=EXCLUDED.created_at""",
            (doc_id, kind, json.dumps(value), time.time()))


# ---------------------------------------------------------------- llm usage
def log_llm_call(kind, provider, model, ok, latency_ms, prompt_chars, output_chars, prompt_tokens=None, output_tokens=None):
    execute("""INSERT INTO llm_calls(user_id, kind, provider, model, ok, latency_ms, prompt_chars, output_chars,
               prompt_tokens, output_tokens, created_at) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (uid(), kind, provider, model, ok, latency_ms, prompt_chars, output_chars, prompt_tokens, output_tokens, time.time()))


def llm_usage():
    """Per-kind totals for the signed-in user. Token counts are null when the provider did not report them."""
    return query("""SELECT kind, COUNT(*) AS calls, COUNT(*) FILTER (WHERE NOT ok) AS failed,
                    ROUND(AVG(latency_ms)) AS avg_latency_ms, MAX(latency_ms) AS max_latency_ms,
                    SUM(prompt_tokens) AS prompt_tokens, SUM(output_tokens) AS output_tokens,
                    SUM(prompt_chars) AS prompt_chars, SUM(output_chars) AS output_chars
                    FROM llm_calls WHERE user_id=%s GROUP BY kind ORDER BY kind""", (uid(),))
