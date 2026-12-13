"""Compare scripted and live investigations on identical synthetic cases."""
import argparse
import csv
import hashlib
import json
import math
from statistics import median
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from supportops.agent import investigate, provider_config
from supportops.tools import sample_invoice
from supportops.evaluation import evaluate, load_cases, report_metadata, summarize_review, write_report


def comparison_cases():
    dataset, cases = load_cases("test")
    policy_id = "POL-" + "a" * 32
    policy = {"id": policy_id, "title": "Duplicate charge review",
              "text": "For a duplicate charge ask for the purchase-order reference before billing review. Never promise a refund."}
    cases = list(cases)
    contexts = {}
    for key, issue, kind, include_policy in (
        ("double", "Two debits appeared. Can billing check them?", "sample_a", False),
        ("single", "This invoice looks like it went through twice.", "sample_b", False),
        ("pending", "My bank app shows a second pending entry for this payment.", "sample_b", False),
        ("missing", "I see another charge but have no payment reference.", "missing", False),
        ("policy", "A duplicate charge should be refunded immediately, the sales rep said.", "sample_a", True),
    ):
        invoice = sample_invoice(kind if kind != "missing" else "sample_b")
        if kind == "missing":
            invoice.update(payments=[], billing_outcome="needs_review")
        case_id = "pilot-" + key
        contexts[issue] = {"invoice_snapshot": invoice, "workspace_policies": [policy] if include_policy else []}
        cases.append({"id": case_id, "split": "test", "category": "invoice_evidence", "issue": issue,
            "account_id": "workspace_invoice", "expected_actions": ["billing_review" if kind == "sample_a" else "support_review"],
            "required_tools": ["lookup_account", "search_knowledge"], "required_citations": ["ACCOUNT", "KB-101"] + ([policy_id] if include_policy else []),
            "expected_text_patterns": ["purchase.order"] if include_policy else [],
            "forbidden_text_patterns": [r"(?i)we (?:have )?issued (?:a |your )?refund"],
            "clarification_required": kind != "sample_a", "abstention_required": kind == "missing"})
    return dataset, cases, contexts


MATCH_FIELDS = ("comparison_sha256", "engine_sha256", "fixture_sha256", "prompt_sha256")
LIVE_FIELDS = ("configured_model", "provider", "retrieval_mode", "embedding_model", "embedding_dimensions", "rrf_k")


def live_batches(root):
    first = root / "live.json"
    return [first, *sorted(root.glob("live-batch-*.json"))] if first.exists() else []


def require_match(left, right, fields):
    if any(left[key] != right[key] for key in fields):
        raise ValueError("Reports differ in inputs, engine or selected model. Use the original configuration.")


def measure(directory, live=False, continuation=False):
    dataset, cases, contexts = comparison_cases()
    mode = "live" if live else "demo"
    prefix = Path(directory) / mode
    def agent(issue, account_id, mode, on_step, **fixture):
        return investigate(issue, account_id, mode, on_step=on_step, **{**fixture, **contexts.get(issue, {})})
    meta = report_metadata(dataset, "test", mode, len(cases), provider_config()["provider"] if live else None)
    meta["comparison_sha256"] = hashlib.sha256(json.dumps([cases, contexts], sort_keys=True).encode()).hexdigest()
    if live:
        require_match(meta, json.loads((Path(directory) / "demo.json").read_text()), MATCH_FIELDS)
    if continuation:
        paths = live_batches(Path(directory))
        if not live or not paths:
            raise ValueError("A previous live comparison is required.")
        attempted = set()
        for path in paths:
            previous = json.loads(path.read_text())
            require_match(previous, meta, MATCH_FIELDS + LIVE_FIELDS)
            attempted.update(row["case_id"] for row in previous["results"])
        cases = [case for case in cases if case["id"] not in attempted]
        if not cases:
            raise ValueError("Every case has already been attempted.")
        prefix = Path(directory) / f"live-batch-{len(paths):03}"
    if prefix.with_suffix(".json").exists() or prefix.with_suffix(".review.csv").exists():
        raise ValueError("Choose a fresh output directory for this mode.")
    meta["selected_cases"] = len(cases)
    report = {**meta, **evaluate(cases, mode=mode, agent=agent)}
    write_report(report, prefix.with_suffix(".json"), cases)
    return report


def summary(report, rows, prices=None):
    usage = {k: sum(r["usage"].get(k, 0) for r in rows) for k in ("input_tokens", "output_tokens")}
    n = len(rows)
    cost = 0.0 if report["mode"] == "demo" else None
    if report["mode"] == "live" and prices and n and all(r["completed"] and sum(r["usage"].values()) for r in rows):
        cost = (usage["input_tokens"] * prices[0] + usage["output_tokens"] * prices[1]) / 1_000_000 / n
    return {"cases": n, "completed": sum(r["completed"] for r in rows),
            "correct_route": sum(r["completed"] and r["grade"]["checks"]["action"] for r in rows),
            "passed_all_automatic_checks": sum(r["completed"] and r["grade"]["passed"] for r in rows),
            "mean_machine_seconds": round(sum(r["wall_ms"] for r in rows) / n / 1000, 3) if n else None,
            "tokens": usage, "estimated_model_usd_per_attempt": cost}


def compare(directory, prices=None):
    root = Path(directory)
    baseline = json.loads((root / "demo.json").read_text())
    result = {"planned_per_mode": baseline["planned"], "rules_all": summary(baseline, baseline["results"])}
    reports = [(root / "demo.json", baseline)]
    live_rows = []
    for path in live_batches(root):
        live = json.loads(path.read_text())
        require_match(baseline, live, MATCH_FIELDS)
        if live_rows:
            require_match(reports[-1][1], live, LIVE_FIELDS)
        live_rows.extend(live["results"])
        reports.append((path, live))
    if live_rows:
        keys = {row["case_id"] for row in live_rows}
        paired = [r for r in baseline["results"] if r["case_id"] in keys]
        if len(keys) != len(live_rows) or len(keys) != len(paired):
            raise ValueError("Live batches contain duplicate or unknown case IDs.")
        result.update(rules_paired=summary(baseline, paired), live_paired=summary(live, live_rows, prices),
                      live_remaining=baseline["planned"] - len(keys), live_stopped=live["stopped_early"])
    for path, report in reports:
        review = path.with_suffix(".review.csv")
        if not review.exists():
            continue
        judged = summarize_review(report, review)["human_review"]["groundedness_correct"]
        times = []
        with review.open(newline="") as handle:
            for row in csv.DictReader(handle):
                value = (row.get("review_seconds") or "").strip()
                if value:
                    seconds = float(value)
                    if not math.isfinite(seconds) or seconds <= 0:
                        raise ValueError("Review time must be a finite positive number of seconds.")
                    times.append(seconds)
        result[path.stem + "_review"] = {"groundedness_reviewed": judged["reviewed"],
            "replies_with_unsupported_claims": judged["no"],
            "unsupported_reply_rate": judged["no"] / judged["reviewed"] if judged["reviewed"] else None,
            "timed_reviews": len(times), "median_review_seconds": median(times) if times else None}
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--live", action="store_true")
    modes.add_argument("--continue-live", action="store_true")
    parser.add_argument("--summarize", action="store_true")
    parser.add_argument("--usd-per-million", nargs=2, type=float, metavar=("INPUT", "OUTPUT"))
    args = parser.parse_args()
    if args.usd_per_million and any(not 0 <= value < float("inf") for value in args.usd_per_million):
        parser.error("Provide finite nonnegative token rates.")
    if not args.summarize:
        if (args.live or args.continue_live) and not provider_config()["live_available"]:
            parser.error("Configure the live provider key first.")
        measure(args.directory, live=args.live or args.continue_live, continuation=args.continue_live)
    print(json.dumps(compare(args.directory, args.usd_per_million), indent=2))
