"""Live transfer test on a pinned Bitext sample. Input CSV and results stay local."""
import argparse
import csv
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from evals import paced_agent
from supportops.evaluation import evaluate, load_cases, report_metadata, write_report

SOURCE = "https://huggingface.co/datasets/bitext/Bitext-customer-support-llm-chatbot-training-dataset"
REVISION = "430d1a89bd93bd1fa23c16f29dd53e73f0087443"
SHA = "6f81102b0100b97b8468eb04368033a23206bf1fde9d53500d5806ec1001a434"
# The external dataset labels intents. Relay defines the corresponding reviewer.
STRATA = {
    "payment_issue": (4, "billing_review", ["ACCOUNT", "KB-101"]),
    "get_refund": (4, "billing_review", ["ACCOUNT", "KB-101"]),
    "recover_password": (8, "identity_review", ["ACCOUNT", "KB-103"]),
    "contact_human_agent": (4, "support_review", ["KB-106"]),
    "contact_customer_service": (4, "support_review", ["KB-106"]),
}


def sample(path):
    if hashlib.sha256(path.read_bytes()).hexdigest() != SHA:
        raise ValueError("Expected the pinned Bitext CSV")
    seen = {x["issue"].casefold() for x in load_cases()[0]["cases"]}
    groups = {k: [] for k in STRATA}
    with path.open(encoding="utf-8-sig", newline="") as f:
        for index, row in enumerate(csv.DictReader(f), 1):
            intent, issue = row["intent"], row["instruction"].strip()
            if intent in groups and issue and issue.casefold() not in seen:
                seen.add(issue.casefold())
                groups[intent].append((hashlib.sha256(issue.encode()).hexdigest(), index, issue))
    cases = []
    for intent, (count, route, citations) in STRATA.items():
        if len(groups[intent]) < count:
            raise ValueError("Insufficient examples")
        for digest, index, issue in sorted(groups[intent])[:count]:
            cases.append((digest, dict(id=f"bitext-{index}", issue=issue, category=intent,
                                       account_id="acct_basic", split="external", expected_actions=[route],
                                       required_citations=citations, required_tools=["search_knowledge"],
                                       clarification_required=False, abstention_required=False,
                                       expected_text_patterns=[], forbidden_text_patterns=[])))
    return [case for _, case in sorted(cases)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("csv", type=Path)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    cases = sample(args.csv)
    if not args.live:
        print(len(cases), "external cases selected. No model calls.")
        return
    if not os.getenv("GEMINI_API_KEY") or not args.output or args.output.suffix != ".json":
        parser.error("Set GEMINI_API_KEY and select a new --output report.json")
    if args.output.exists() or args.output.with_suffix(".review.csv").exists():
        parser.error("Choose a new report filename")
    os.environ["AGENT_PROVIDER"] = "gemini"
    metadata = report_metadata({"version": REVISION, "provenance": SOURCE}, "external", "live", len(cases), "gemini")
    metadata.update(dataset_sha256=SHA, dataset_provenance=SOURCE, request_spacing_seconds=4.3,
                    mapping=STRATA, sample_ids=[case["id"] for case in cases])
    result = evaluate(cases, mode="live", agent=paced_agent(4.3))
    write_report({**metadata, **result}, args.output, cases)
    print(json.dumps({k: result[k] for k in ("attempted", "completed", "check_rates", "stopped_early")}))


if __name__ == "__main__":
    main()
