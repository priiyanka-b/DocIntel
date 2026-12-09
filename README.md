# DocIntel — Document Intelligence with RAG

[![tests](https://github.com/priiyanka-b/DocIntel/actions/workflows/tests.yml/badge.svg)](https://github.com/priiyanka-b/DocIntel/actions/workflows/tests.yml) [![license: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)

Upload contracts, policies and reports, then **search them and ask questions** with answers that cite the exact page — click a citation and the page opens with the matching words highlighted. Compare two versions of a document and pull dates, amounts and obligations into a table.

Multi-user: each account sees only its own documents. Storage and search run on PostgreSQL + pgvector. Self-hosted: your PDFs stay on your server (only retrieved passages are sent to an LLM, and only if you connect one).

![Ask with citations](docs/ask.png)

| Compare | Extract | Study | Annotate |
|---|---|---|---|
| ![](docs/compare.png) | ![](docs/extract.png) | ![](docs/study.png) | ![](docs/annotate.png) |

## Quick start

With Docker (app + Postgres):

```bash
docker compose up --build                              # → http://localhost:8000
```

Or run the app on your machine and only the database in Docker:

```bash
docker compose up -d db
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python run.py                                          # → http://127.0.0.1:8000
```

On the sign-in page, **Open the demo** signs you in to a shared account that already has sample documents. Or create your own account and upload PDFs.

**Live demo:** _add your link here_

## Deploy

`render.yaml` is a Render blueprint. Create a Postgres database with the pgvector extension (Neon's free tier has it), then set `DATABASE_URL` when Render asks. `GEMINI_API_KEY` is optional. Uploaded PDFs are stored in Postgres, so the app survives the host wiping its disk.

### Connect an LLM (optional, free options available)

Without one, DocIntel runs in **extractive mode**: it quotes the best-matching sentences with citations. To get written, synthesized answers, connect any one of these — **no paid key needed**:

| Option | Cost | Setup |
|---|---|---|
| **Google Gemini** | Free tier | Get a key at <https://aistudio.google.com/apikey> → put `GEMINI_API_KEY=...` in `.env` |
| **Groq** | Free tier | Key at <https://console.groq.com/keys> → `GROQ_API_KEY=...` |
| **OpenRouter** | Free models | Key at <https://openrouter.ai/keys> → `OPENROUTER_API_KEY=...` |
| **Ollama** | Free, fully offline | Install <https://ollama.com>, run `ollama pull llama3.2`, keep it running — auto-detected, no key |
| Anthropic / OpenAI | Paid | `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` |

Setup: copy `.env.example` to `.env` (same folder as `run.py`), paste your key after the `=`, restart `python run.py`. The badge in the sidebar shows what's connected. If a provider reports *model not found*, set `DOCINTEL_MODEL=` to a model your account offers. Note: with a cloud provider, the retrieved passages (not whole PDFs) are sent to it; Ollama keeps everything on your machine.

## Features

| Area | What you get |
|---|---|
| **Ingestion** | Multi-file drag-and-drop, duplicate detection (SHA-256), corrupt/non-PDF rejection, scanned-page warnings, sentence-aware chunking that preserves page numbers |
| **Accounts** | Email + password sign-in (scrypt hashes, signed HttpOnly session cookie). Documents, chats, saved passages and highlights are scoped to the signed-in user |
| **Hybrid retrieval** | Postgres full-text search + trigram similarity (typo tolerant: *“parantal leev”* still works) + optional pgvector embeddings, fused with **Reciprocal Rank Fusion**. No in-memory index: a chunk is searchable as soon as its row is inserted |
| **Usage tracking** | Every LLM call is logged with feature, provider, model, latency and tokens; `GET /api/usage` gives per-feature totals |
| **Ask (RAG)** | Streaming answers, `[n]` citation chips, source cards with relevance bars, follow-up questions that remember context, adjustable passage count, per-document scoping, Markdown export |
| **Search** | Hybrid / keyword / semantic modes, highlighted snippets, relevance scores, “Ask about this”, save passages |
| **Page viewer** | Real PDF page rendering with matched terms highlighted, zoom, page navigation (`[` `]`), toggle highlights, open original |
| **Insights** | Per-document extractive summary, key terms (click to search), extracted amounts / dates / percentages / emails / links, words-per-page chart, optional Claude “executive summary” |
| **Saved passages** | Bookmark quotes, add notes, export to Markdown |
| **Conversations** | Persistent history in SQLite, reopen / delete / export |
| **Compare** | Pick two PDFs (e.g. two versions of a policy): similarity score, side-by-side passages with word-level **<ins>added</ins> / <del>removed</del>** highlighting, dates / amounts / percentages that changed, shared vs unique key terms, and an optional AI "explain the differences" |
| **Extract** | Pull dates, amounts, percentages, contacts and rules/requirements into a filterable table (click a row to jump to the page) and **download as CSV** (opens in Excel). With an AI connected, define your own columns, e.g. `Round, Date, Description` |
| **Study** | Suggested questions per document (also shown on the Ask screen), an auto-built **FAQ**, a multiple-choice **quiz** with scoring and "retry missed", and **flashcards** with got-it / again tracking. Works offline; an AI makes the questions sharper |
| **Annotate** | On the page viewer press **Highlight** (or `H`) and drag over text: 4 colours, notes, recolour/delete, a "Highlights & notes" list in the Saved tab, and **⬇ Annotated PDF** which embeds them as real PDF highlights |
| **Reports** | **⤓ Report** exports summaries, key facts, the current conversation, saved passages and highlights as **PDF, Word (.docx), Markdown or HTML** |
| **UX** | Light & dark themes, responsive (mobile drawer), keyboard shortcuts (`/` focus, `T` theme, `[` `]` pages, `Esc` close), toasts, skeleton loaders |

## How it works

```
PDF ─► PyMuPDF text blocks ─► clean + sentence chunks (≈850 chars, 1-sentence overlap, page-aware)
                                   │
                                   └─► Postgres: chunks table with a tsvector column (GIN index)
                                       and a pgvector embedding column (HNSW index)

Question ─► (short follow-up? prepend previous question) ─► full-text · trigram (· vector) rankers,
            each limited to the user's documents ─► RRF fusion ─► top-k passages
        ─► Claude (grounded prompt, must cite [n], must abstain if unsupported) ─► streamed to UI via SSE
```

Key design choices:

- **RRF fusion** merges ranked lists without needing comparable score scales.
- **Page-bounded chunks** make every citation precisely verifiable.
- **Grounded prompting**: the model is told to use only the supplied passages, cite each claim, and say so when the answer isn’t there.
- **Graceful degradation**: no API key → extractive answers; LLM error mid-request → automatic fallback.
- **Search in the database**: ranking runs as SQL, so the app holds no state and can run as several instances.
- **Tenant isolation in one place**: the auth dependency stores the user id for the request and the queries in `db.py` filter on it.

## Evaluation

```bash
python -m eval.run_eval              # retrieval: recall@k and MRR for each search mode
python -m eval.run_eval --answers    # also grades written answers (needs an LLM key)
```

`eval/questions.json` holds 30 answerable questions about the sample documents (paraphrased, two with typos) and 3 that the documents cannot answer. A question counts as retrieved at k when one of the top k passages is from the right document and contains the expected text. `--answers` reports how often the answer has the right value, cites the gold passage, and declines the unanswerable questions.

Retrieval on the sample set, embeddings off:

| Mode | recall@1 | recall@3 | recall@5 | MRR |
|---|---|---|---|---|
| keyword (full-text) | 83% | 90% | 93% | 0.87 |
| semantic (trigram, no embeddings) | 97% | 100% | 100% | 0.98 |
| hybrid | 93% | 100% | 100% | 0.97 |

The sample set is 4 short documents, so treat these as a regression check rather than a benchmark; add your own questions for real documents.

## Configuration (environment variables)

| Variable | Default | Purpose |
|---|---|---|
| `GEMINI_API_KEY` / `GROQ_API_KEY` / `OPENROUTER_API_KEY` / `OPENAI_API_KEY` / `ANTHROPIC_API_KEY` | – | Enable LLM answers and AI summaries (first one found is used) |
| `DOCINTEL_PROVIDER` | auto | Force `anthropic`, `gemini`, `groq`, `openrouter`, `openai` or `ollama` |
| `DOCINTEL_MODEL` | provider default | Override the model name |
| `DATABASE_URL` | `postgresql://postgres:postgres@localhost:5432/docintel` | Postgres with the pgvector extension |
| `DOCINTEL_SECRET` | random per start | Signs the session cookie; set it so sign-ins survive a restart |
| `DOCINTEL_DATA` | `./data` | Where uploaded PDFs are stored |
| `DOCINTEL_CHUNK_CHARS` | `850` | Target chunk size |
| `DOCINTEL_MAX_UPLOAD_MB` | `50` | Per-file upload limit |
| `DOCINTEL_EMBEDDINGS` | `0` | `1` stores a 384-d embedding per chunk in pgvector and adds it to ranking (`pip install sentence-transformers`). Documents uploaded while it was off have no embedding; re-upload them |

## API

Interactive docs at `http://127.0.0.1:8000/docs`.

| Endpoint | Description |
|---|---|
| `POST /api/auth/register` · `login` · `logout` · `GET /api/auth/me` | Accounts. Everything below needs the session cookie |
| `POST /api/documents` | Upload PDFs (multipart `files`) |
| `GET /api/documents` · `DELETE /api/documents/{id}` | List / remove |
| `GET /api/documents/{id}/page/{n}?q=terms` | Page PNG with highlights |
| `GET /api/documents/{id}/insights` · `POST …/summarize` | Analytics / AI summary |
| `GET /api/search?q=&mode=&docs=1,2` | Hybrid search |
| `POST /api/chat` | Streaming (SSE) cited answers |
| `GET /api/chats/{id}/export` | Conversation as Markdown |
| `GET/POST/PATCH/DELETE /api/bookmarks` | Saved passages |
| `POST /api/compare` · `POST /api/compare/ai` | Align two documents, diff passages and facts / AI explanation |
| `POST /api/extract` | Structured extraction (`format: "csv"` returns a CSV file) |
| `GET /api/documents/{id}/suggestions` · `POST …/faq` · `POST …/quiz` | Study tools |
| `GET/POST/PATCH/DELETE /api/annotations` · `GET /api/documents/{id}/annotated.pdf` | Highlights and notes |
| `POST /api/report` | Export a report (`pdf`, `docx`, `md`, `html`) |
| `GET /api/usage` | LLM calls, latency and tokens per feature for the signed-in user |

## Tests

```bash
docker compose up -d db
pytest -q        # 41 tests: ingestion, retrieval, streaming chat, LLM providers + fallback, compare, extraction, study tools,
                 # annotations, reports, accounts, per-user isolation, usage logging, pgvector storage and search
```

The tests wipe and use a separate `docintel_test` database (created by `scripts/init.sql`). GitHub Actions runs them on every push against a pgvector service container.

## Project layout

```
app/        main.py (API) · auth.py · db.py · retrieval.py · llm.py · pdf_parser.py · insights.py · samples.py · config.py
            compare.py · extract.py · study.py · report.py
static/     index.html · login.html · style.css · features.css · app.js · features.js   (vanilla JS, no build step)
eval/       questions.json · run_eval.py
tests/      test_api.py · test_auth.py · test_features.py
Dockerfile · docker-compose.yml · .github/workflows/tests.yml
run.py      launcher
```

## Known limits & ideas for next steps

- **Scanned PDFs** (images only) need OCR first — they’re detected and flagged, not indexed. Adding `ocrmypdf` or Tesseract at ingestion is a natural extension.
- The trigram ranker scans the user's chunks (it is not index-backed), and full-text ranking uses `ts_rank`, which has no IDF term. Both are fine per user library; a very large shared corpus would want BM25 and an indexed fuzzy match.
- Sessions are stateless signed cookies: signing out clears the cookie but a copied token stays valid until it expires (7 days by default).
- PDFs are stored in Postgres as bytes, which is simple but would not suit very large libraries; object storage is the usual next step.
- The demo account is shared: every visitor sees the same documents and chats.
- Tables and multi-column layouts are extracted as text blocks; table-aware parsing would improve numeric questions.
- Ideas: cross-encoder reranking, shared workspaces with roles, an LLM-graded faithfulness score in the evaluation.
