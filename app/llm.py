"""Answer generation with pluggable providers.

Anthropic (Claude) or any OpenAI-compatible endpoint: Google Gemini (free tier), Groq (free tier),
OpenRouter (free models), Ollama (local, fully offline), OpenAI. With no provider configured the app
falls back to an extractive answer that quotes the best matching sentences with citations.
"""
import json
import time
from typing import Iterator

import httpx

from . import config as C, db
from .insights import extractive_summary
from .pdf_parser import SENT_SPLIT
from .retrieval import tokenize

SYSTEM = """You are DocIntel, a careful document-intelligence assistant.
Answer the user's question using ONLY the numbered context passages taken from their PDFs.
Rules:
- Cite every factual claim with the passage number in square brackets, e.g. [1] or [2][3].
- If the passages do not contain the answer, say so plainly; never invent facts, figures or quotes.
- Be concise and well structured. Use short bullet lists for multiple points and compare/contrast across documents when relevant.
- Quote numbers and names exactly as they appear."""

# name -> (base_url, api_key, default_model)  — for OpenAI-compatible providers
_OPENAI_STYLE = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", lambda: C.GEMINI_API_KEY, "gemini-2.5-flash"),
    "groq": ("https://api.groq.com/openai/v1", lambda: C.GROQ_API_KEY, "llama-3.3-70b-versatile"),
    "openrouter": ("https://openrouter.ai/api/v1", lambda: C.OPENROUTER_API_KEY, "meta-llama/llama-3.3-70b-instruct:free"),
    "openai": (C.OPENAI_BASE_URL, lambda: C.OPENAI_API_KEY, "gpt-4o-mini"),
}
_ORDER = ["anthropic", "gemini", "groq", "openrouter", "openai", "ollama"]
_cache: dict = {}
_client = None


def _ollama_model() -> str | None:
    """Return a locally installed Ollama model name, or None if Ollama isn't running."""
    if C.LLM_MODEL and C.LLM_PROVIDER == "ollama":
        return C.LLM_MODEL
    try:
        r = httpx.get(f"{C.OLLAMA_URL}/api/tags", timeout=0.6)
        models = [m["name"] for m in r.json().get("models", [])]
    except Exception:
        return None
    for pref in ("llama3", "qwen", "mistral", "gemma", "phi"):
        for m in models:
            if pref in m.lower():
                return m
    return models[0] if models else None


def _resolve(name: str):
    if name == "anthropic":
        return {"name": name, "model": C.LLM_MODEL or "claude-sonnet-5-5"} if C.ANTHROPIC_API_KEY else None
    if name == "ollama":
        m = _ollama_model()
        return {"name": name, "base": f"{C.OLLAMA_URL}/v1", "key": "ollama", "model": m} if m else None
    base, key_fn, default = _OPENAI_STYLE[name]
    key = key_fn()
    return {"name": name, "base": base, "key": key, "model": C.LLM_MODEL or default} if key else None


def provider(refresh: bool = False):
    """The active provider dict, or None. Cached (Ollama detection does a network probe)."""
    if refresh or "p" not in _cache:
        names = [C.LLM_PROVIDER] if C.LLM_PROVIDER in _ORDER else _ORDER
        _cache["p"] = next((p for n in names if (p := _resolve(n))), None)
    return _cache["p"]


def available() -> bool:
    return provider() is not None


def label() -> str:
    p = provider()
    return f"{p['name'].capitalize()} · {p['model']}" if p else "Extractive mode"


def build_context(hits: list[dict]) -> str:
    return "\n\n".join(f"[{i}] (source: {h['doc_name']}, page {h['page']})\n{h['text']}" for i, h in enumerate(hits, 1))


# ------------------------------------------------------------------ provider calls
def _stream_anthropic(p, system, msgs, max_tokens, usage) -> Iterator[str]:
    global _client
    if _client is None:
        import anthropic
        _client = anthropic.Anthropic(api_key=C.ANTHROPIC_API_KEY)
    with _client.messages.stream(model=p["model"], max_tokens=max_tokens, system=system, messages=msgs) as s:
        yield from s.text_stream
        u = s.get_final_message().usage
        usage.update(prompt=u.input_tokens, output=u.output_tokens)


def _stream_openai_style(p, system, msgs, max_tokens, usage) -> Iterator[str]:
    body = {"model": p["model"], "stream": True, "max_tokens": max_tokens, "temperature": 0.2,
            "messages": [{"role": "system", "content": system}, *msgs]}
    headers = {"Authorization": f"Bearer {p['key']}", "Content-Type": "application/json"}
    with httpx.stream("POST", f"{p['base'].rstrip('/')}/chat/completions", json=body, headers=headers,
                      timeout=httpx.Timeout(120, connect=10)) as r:
        if r.status_code >= 400:
            detail = r.read().decode("utf-8", "replace")[:300]
            raise RuntimeError(f"HTTP {r.status_code}: {detail}")
        for line in r.iter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
                if chunk.get("usage"):  # sent on the last chunk by providers that report it
                    usage.update(prompt=chunk["usage"].get("prompt_tokens"), output=chunk["usage"].get("completion_tokens"))
                delta = chunk["choices"][0].get("delta", {}).get("content")
            except (ValueError, KeyError, IndexError):
                continue
            if delta:
                yield delta


def _stream(system, msgs, max_tokens, kind) -> Iterator[str]:
    """Stream from the active provider and record the call (latency, size, tokens) when it ends."""
    p = provider()
    fn = _stream_anthropic if p["name"] == "anthropic" else _stream_openai_style
    usage, out_chars, ok, started = {}, 0, False, time.perf_counter()
    try:
        for tok in fn(p, system, msgs, max_tokens, usage):
            out_chars += len(tok)
            yield tok
        ok = True
    finally:
        db.log_llm_call(kind, p["name"], p["model"], ok, int((time.perf_counter() - started) * 1000),
                        len(system) + sum(len(m["content"]) for m in msgs), out_chars,
                        usage.get("prompt"), usage.get("output"))


# ------------------------------------------------------------------ public API
def stream_answer(question: str, hits: list[dict], history: list[dict] | None = None, overview: bool = False) -> Iterator[str]:
    if not hits:
        yield ("I couldn't find anything relevant in the selected documents. "
               "Try rephrasing, or check that the right documents are selected.")
        return
    if available():
        started = False
        try:
            msgs = [{"role": m["role"], "content": m["content"]} for m in (history or [])[-6:]]
            msgs.append({"role": "user", "content": f"Context passages:\n\n{build_context(hits)}\n\nQuestion: {question}"})
            for tok in _stream(SYSTEM, msgs, C.LLM_MAX_TOKENS, "chat"):
                started = True
                yield tok
            return
        except Exception as e:
            msg = str(e).replace("\n", " ")[:220]
            prefix = "\n\n" if started else ""
            yield f"{prefix}> ⚠️ {provider()['name']} call failed: {msg}. Showing an extractive answer instead.\n\n"
    yield from extractive_answer(question, hits, overview)


def extractive_answer(question: str, hits: list[dict], overview: bool = False, max_sents: int = 4) -> Iterator[str]:
    note = "*(extractive mode — connect a free LLM for written answers, see README)*"
    if overview:
        yield f"**Overview of the document** {note}\n\n"
        seen = set()
        for rank, h in enumerate(hits[:8], 1):
            s = extractive_summary(h["text"], 1) or h["snippet"]
            if s[:50] not in seen:
                seen.add(s[:50])
                yield f"- {s} [{rank}]\n"
        return
    q = set(tokenize(question))
    scored = []
    for rank, h in enumerate(hits[:5], 1):
        for s in SENT_SPLIT.split(h["text"]):
            toks = set(tokenize(s))
            if len(s) < 25 or not toks:
                continue
            overlap = len(q & toks)
            if overlap:
                scored.append((overlap / (len(toks) ** 0.5) + 0.3 / rank, rank, s.strip()))
    scored.sort(reverse=True)
    top = scored[0][0] if scored else 0
    picked, seen = [], set()
    for score, rank, s in scored:
        key = s[:60].lower()
        if key in seen or score < 0.55 * top:
            continue
        seen.add(key)
        picked.append((rank, s))
        if len(picked) >= max_sents:
            break
    if not picked:
        picked = [(1, hits[0]["snippet"])]
    yield f"**Most relevant passages** {note}\n\n"
    for rank, s in picked:
        yield f"- {s} [{rank}]\n"


def complete(system: str, prompt: str, max_tokens: int = 1200, kind: str = "other") -> str:
    """One-shot (non-streaming) completion with the active provider. Raises if none configured."""
    if not available():
        raise RuntimeError("No LLM provider configured (see README)")
    return "".join(_stream(system, [{"role": "user", "content": prompt}], max_tokens, kind))


def best_sentences(question: str, hits: list[dict], max_sents: int = 3, pool: int = 5) -> list[tuple[int, str, int]]:
    """Top sentences from the hits for a question -> [(rank, sentence, page)] in rank order."""
    q = set(tokenize(question))
    scored = []
    for rank, h in enumerate(hits[:pool], 1):
        for s in SENT_SPLIT.split(h["text"]):
            toks = set(tokenize(s))
            if len(s) < 25 or not toks:
                continue
            overlap = len(q & toks)
            if overlap:
                scored.append((overlap / (len(toks) ** 0.5) + 0.3 / rank, rank, s.strip(), h["page"]))
    scored.sort(reverse=True)
    top = scored[0][0] if scored else 0
    out, seen = [], set()
    for score, rank, s, page in scored:
        key = s[:60].lower()
        if key in seen or score < 0.55 * top:
            continue
        seen.add(key)
        out.append((rank, s, page))
        if len(out) >= max_sents:
            break
    return sorted(out)


def summarize(text: str, name: str) -> str:
    """Executive summary via the active provider. Raises if none configured."""
    if not available():
        raise RuntimeError("No LLM provider configured (see README)")
    prompt = (f"Summarize the document '{name}'. Give: a 2-3 sentence overview, then 5-7 key points as bullets, "
              f"then any notable figures/dates/obligations. Use only the text below.\n\n{text}")
    return "".join(_stream("You are a precise summarizer.", [{"role": "user", "content": prompt}], 900, "summary"))
