"""Score a groundedness judge against labelled replies.

  python3 scripts/judge_groundedness.py                       # rules judge on the seed set
  python3 scripts/judge_groundedness.py --judge gemini        # needs GEMINI_API_KEY
  python3 scripts/judge_groundedness.py --report reports/x.json --labels reports/x.review.csv
The last form uses human groundedness_correct labels (yes/no) from a quality report's review CSV.
"""
import argparse
import csv
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from supportops.groundedness import GeminiJudge, RulesJudge, agreement, fixture_evidence  # noqa: E402


def seed_items(path):
    data = json.loads(Path(path).read_text())
    for case in data["cases"]:
        yield case["id"], case["reply"], fixture_evidence(case["account_id"], case["evidence"]), case["grounded"]


def review_items(report_path, labels_path):
    report = json.loads(Path(report_path).read_text())
    runs = {row["case_id"]: row["run"] for row in report["results"] if row.get("run") and row["run"].get("answer")}
    for row in csv.DictReader(open(labels_path, newline="")):
        label = (row.get("groundedness_correct") or "").strip().lower()
        run = runs.get(row["case_id"])
        if label in {"yes", "no"} and run:
            cited = set(run["answer"]["citations"])
            evidence = {item["id"]: item for item in run["evidence"] if item["id"] in cited}
            yield row["case_id"], run.get("reviewed_summary") or run["answer"]["summary"], evidence, label == "yes"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--judge", choices=["rules", "gemini"], default="rules")
    parser.add_argument("--cases", default=str(ROOT / "data/groundedness_cases.json"))
    parser.add_argument("--report")
    parser.add_argument("--labels")
    args = parser.parse_args()
    if bool(args.report) != bool(args.labels):
        parser.error("--report and --labels go together")
    judge = GeminiJudge() if args.judge == "gemini" else RulesJudge()
    items = list(review_items(args.report, args.labels) if args.report else seed_items(args.cases))
    rows, pairs = [], []
    for case_id, reply, evidence, human in items:
        try:
            verdict = judge.judge(reply, evidence)
        except RuntimeError as exc:
            rows.append({"case_id": case_id, "error": str(exc)})
            continue
        pairs.append((human, verdict["grounded"]))
        rows.append({"case_id": case_id, "human_grounded": human, "judge_grounded": verdict["grounded"],
                     "unsupported": verdict["unsupported"]})
    print(json.dumps({"judge": judge.name, "source": args.report or args.cases, "metrics": agreement(pairs),
                      "errors": sum("error" in row for row in rows),
                      "disagreements": [row for row in rows if "error" not in row and row["human_grounded"] != row["judge_grounded"]]},
                     indent=2, ensure_ascii=False))
