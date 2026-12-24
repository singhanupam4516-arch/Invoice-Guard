"""Score the agent on the labelled invoices.

python -m scripts.evaluate                      all 100
python -m scripts.evaluate --limit 20 --pause 5   a small spread-out sample, waiting between invoices for free-tier limits

Each invoice runs alone on a fresh copy of the data. Your real database is not touched.
"""
import argparse
import json
import time
from collections import Counter
from datetime import datetime, timezone

import mongomock
from langgraph.checkpoint.memory import InMemorySaver

from app import config
from app.graph import build_graph
from app.llm import get_brain
from app.main import pdf_text
from app.tools import build_tools
from scripts.seed import seed

HEADER = ["invoice_number", "invoice_date", "vendor_gstin", "po_number", "subtotal", "cgst", "sgst", "igst", "total"]


def ratio(a, b):
    return round(a / b, 4) if b else None


def evaluate(labels, pause=0.0):
    if config.CONTRACT_SEARCH != "keyword":
        print("Evaluation uses keyword contract search, because vector search needs Atlas.")
        config.CONTRACT_SEARCH = "keyword"
    client = mongomock.MongoClient()
    brain = None
    rows, confusion = [], Counter()
    fields_ok = fields_all = tp = fp = fn = calls = 0
    for n, label in enumerate(labels, 1):
        db = client[f"eval_{n}"]
        seed(db)
        tools = build_tools(db)
        brain = brain or get_brain(tools)
        graph = build_graph(db, brain, InMemorySaver(), build_tools(db))
        db.invoice_files.insert_one({"_id": "x", "text": pdf_text((config.DATA_DIR / "invoices" / label["file"]).read_bytes())})
        db.invoices.insert_one({"_id": "x", "status": "processing", "created_at": "2026"})
        started, error = time.time(), ""
        try:
            state = graph.invoke({"invoice_id": "x"}, {"configurable": {"thread_id": "x"}, "recursion_limit": 40})
        except Exception as exc:
            state, error = {}, f"{type(exc).__name__}: {str(exc)[:200]}"
        client.drop_database(f"eval_{n}")

        got, want = state.get("invoice") or {}, label["invoice"]
        checks = [got.get(k) == want[k] for k in HEADER]
        for i, line in enumerate(want["lines"]):
            have = got.get("lines", [])[i:i + 1] or [{}]
            checks += [have[0].get(k) == line[k] for k in ("item_code", "qty", "rate", "gst_rate", "amount")]
        fields_ok += sum(checks)
        fields_all += len(checks)

        found, expected = {i["code"] for i in state.get("issues", [])}, set(label["expected_issues"])
        tp, fp, fn = tp + len(found & expected), fp + len(found - expected), fn + len(expected - found)
        action = "error" if error else "auto_post" if state.get("status") == "posted" else (state.get("proposal") or {}).get("action", "none")
        confusion[(label["expected_action"], action)] += 1
        calls += state.get("llm_calls", 0)
        rows.append({"file": label["file"], "kind": label["kind"], "expected": label["expected_action"], "got": action, "issues_found": sorted(found),
                     "correct": action == label["expected_action"], "llm_calls": state.get("llm_calls", 0), "seconds": round(time.time() - started, 2), "error": error})
        print(f"{n:>3}/{len(labels)} {'ok  ' if rows[-1]['correct'] else 'MISS'} {label['file']:<34} expected {label['expected_action']:<10} got {action} {error}")
        if pause and n < len(labels):
            time.sleep(pause)

    wrong_pay = sum(c for (want, got), c in confusion.items() if got in ("pay", "auto_post") and want in ("hold", "reject"))
    should_stop = sum(c for (want, _), c in confusion.items() if want in ("hold", "reject"))
    return {
        "provider": config.LLM_PROVIDER, "model": config.LLM_MODEL or "rule-based demo", "ran_at": datetime.now(timezone.utc).isoformat(), "invoices": len(labels),
        "field_accuracy": ratio(fields_ok, fields_all), "exception_precision": ratio(tp, tp + fp), "exception_recall": ratio(tp, tp + fn),
        "action_accuracy": ratio(sum(r["correct"] for r in rows), len(rows)), "wrongly_recommended_payment": f"{wrong_pay} of {should_stop}",
        "llm_calls_per_invoice": round(calls / len(rows), 2), "errors": sum(bool(r["error"]) for r in rows), "rows": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--pause", type=float, default=0.0)
    args = parser.parse_args()
    labels = json.loads((config.DATA_DIR / "labels.json").read_text(encoding="utf-8"))
    if args.limit and args.limit < len(labels):
        labels = [labels[int(i * len(labels) / args.limit)] for i in range(args.limit)]
    report = evaluate(labels, args.pause)
    out = config.BACKEND_DIR / "evaluation"
    out.mkdir(exist_ok=True)
    path = out / f"report_{config.LLM_PROVIDER}.json"
    path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("\n" + "\n".join(f"{k:<28} {v}" for k, v in report.items() if k != "rows"))
    if config.LLM_PROVIDER == "demo":
        print("\nDEMO MODE: these scores come from hand-written rules, not a model. Do not put them on a resume.")
    print(f"Saved {path}")
