"""Time a local manual-versus-assisted routing exercise with synthetic evidence."""
import argparse
import json
import random
from pathlib import Path
from statistics import median
import time

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.compare_workflows import comparison_cases
from supportops.tools import ROOT

ROUTES = ("billing_review", "engineering_escalation", "identity_review", "support_review")


def trial_items(report, group, seed):
    _, cases, contexts = comparison_cases()
    runs = {row["case_id"]: row for row in report["results"] if row["completed"]}
    cases = [case for case in cases if case["id"] in runs]
    random.Random(seed).shuffle(cases)
    for index, case in enumerate(cases):
        assisted = (index + (group == "B")) % 2 == 0
        yield case, runs[case["id"]]["run"], contexts.get(case["issue"], {}), assisted


def study(report, output, group, seed, limit):
    accounts = json.loads((ROOT / "data/accounts.json").read_text())
    services = json.loads((ROOT / "data/services.json").read_text())
    policies = json.loads((ROOT / "data/knowledge.json").read_text())
    items = list(trial_items(report, group, seed))[:limit]
    if not items:
        raise ValueError("The report contains no completed cases for a reviewer.")
    with output.open("x") as log:
        for case, run, context, assisted in items:
            input("Press Enter when ready for the next case. ")
            start = time.monotonic()
            print("\nCustomer issue:", case["issue"])
            record = context.get("invoice_snapshot") or accounts.get(case["account_id"], {})
            # Remove the computed route signal from the manual evidence presentation.
            raw = {k: v for k, v in record.items() if k != "billing_outcome"}
            print("Account and service records:", json.dumps([raw, services], indent=2))
            for source in policies + context.get("workspace_policies", []):
                print(source["id"], source["title"], "—", source["text"])
            if assisted:
                print("\nRelay recommendation:", run["answer"]["action"], run["answer"]["summary"], run["answer"]["citations"])
            choice = ""
            while choice not in ("1", "2", "3", "4"):
                choice = input("\n" + "  ".join(f"{i}. {r}" for i, r in enumerate(ROUTES, 1)) + "\nChoose a route: ").strip()
            seconds = round(time.monotonic() - start, 3)
            row = {"case_id": case["id"], "group": group, "seed": seed, "mode": report["mode"],
                   "comparison_sha256": report["comparison_sha256"], "assisted": assisted, "route": ROUTES[int(choice)-1],
                   "correct": ROUTES[int(choice)-1] in case["expected_actions"], "seconds": seconds}
            log.write(json.dumps(row) + "\n")
            log.flush()
    return summarize([output])


def summarize(paths):
    rows = [json.loads(line) for path in paths for line in path.read_text().splitlines() if line.strip()]
    if len({(r["comparison_sha256"], r["mode"], r["seed"]) for r in rows}) > 1:
        raise ValueError("Use the same dataset, workflow and case order for this trial.")
    results = {}
    for assisted, label in ((False, "manual"), (True, "assisted")):
        subset = [r for r in rows if r["assisted"] == assisted]
        results[label] = {"decisions": len(subset), "correct_routes": sum(r["correct"] for r in subset),
                          "median_decision_seconds": median(r["seconds"] for r in subset) if subset else None}
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--group", choices=["A", "B"], default="A")
    parser.add_argument("--seed", type=int, default=19)
    parser.add_argument("--limit", type=int, default=40)
    parser.add_argument("--summarize", nargs="+", type=Path)
    args = parser.parse_args()
    if args.summarize:
        result = summarize(args.summarize)
    elif args.report and args.output and args.limit > 0:
        result = study(json.loads(args.report.read_text()), args.output, args.group, args.seed, args.limit)
    else:
        parser.error("Provide a comparison report and a new local output file, or --summarize with trial logs.")
    print(json.dumps(result, indent=2))
