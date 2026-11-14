"""Evaluate retrieval and answers on the sample documents.

    python -m eval.run_eval              retrieval only: recall@1/3/5 and MRR for each search mode
    python -m eval.run_eval --answers    also grade written answers (needs an LLM provider key)

A question counts as retrieved at k if one of the top k passages comes from the expected document
and contains the expected text. Uses its own account, so it does not touch your documents."""
import argparse
import json
import re
import tempfile
from pathlib import Path

from app import auth, db, llm, retrieval
from app.main import _ingest
from app.samples import make_samples

QUESTIONS = json.loads((Path(__file__).parent / "questions.json").read_text(encoding="utf-8"))
EMAIL = "eval@docintel.local"


def setup():
    user = db.get_user(EMAIL)
    db.current_user.set(user["id"] if user else db.add_user(EMAIL, auth.hash_password("not-used")))
    with tempfile.TemporaryDirectory() as tmp:
        for p in make_samples(Path(tmp)):
            _ingest(p.name, p.read_bytes())  # already-loaded files come back as duplicates


def is_gold(hit, item):
    return item["doc"] in hit["doc_name"] and item["expect"] in hit["text"]


def eval_retrieval(mode, k=5):
    items = [x for x in QUESTIONS if not x.get("unanswerable")]
    ranks = []
    for item in items:
        hits = retrieval.search(item["q"], k=k, mode=mode)
        ranks.append(next((i for i, h in enumerate(hits, 1) if is_gold(h, item)), None))
    recall = {n: sum(r is not None and r <= n for r in ranks) / len(items) for n in (1, 3, k)}
    mrr = sum(1 / r for r in ranks if r) / len(items)
    missed = [item["q"] for item, r in zip(items, ranks) if r is None]
    return recall, mrr, missed


def eval_answers(k=5):
    """correct: the answer contains an accepted value. cited: every [n] points at a real passage and
    at least one of them is the gold passage. abstained: an unanswerable question got no citation."""
    correct = cited = abstained = 0
    answerable = [x for x in QUESTIONS if not x.get("unanswerable")]
    for item in QUESTIONS:
        hits = retrieval.search(item["q"], k=k)
        answer = "".join(llm.stream_answer(item["q"], hits))
        refs = {int(n) for n in re.findall(r"\[(\d+)\]", answer)}
        if item.get("unanswerable"):
            abstained += not refs
            continue
        correct += any(a.lower() in answer.lower() for a in item["answer"])
        cited += bool(refs) and all(1 <= n <= len(hits) for n in refs) and any(is_gold(hits[n - 1], item) for n in refs)
    n, u = len(answerable), len(QUESTIONS) - len(answerable)
    print(f"\nAnswers ({llm.label()})")
    print(f"  correct             {correct}/{n}  ({correct / n:.0%})")
    print(f"  cites gold passage  {cited}/{n}  ({cited / n:.0%})")
    print(f"  abstains correctly  {abstained}/{u}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", action="store_true")
    args = ap.parse_args()
    setup()
    print(f"Retrieval: {retrieval.describe()}")
    print(f"{'mode':<10}{'recall@1':>10}{'recall@3':>10}{'recall@5':>10}{'MRR':>8}")
    for mode in ("keyword", "semantic", "hybrid"):
        recall, mrr, missed = eval_retrieval(mode)
        print(f"{mode:<10}{recall[1]:>10.0%}{recall[3]:>10.0%}{recall[5]:>10.0%}{mrr:>8.2f}")
    if missed:
        print("\nMissed in hybrid mode:")
        for q in missed:
            print("  -", q)
    if args.answers:
        if not llm.available():
            raise SystemExit("\n--answers needs an LLM provider (see README)")
        eval_answers()
