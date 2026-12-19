"""Score completed replies against only their cited evidence. Never uses reference answers."""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from supportops.groundedness import GeminiJudge


def score(report, judge, stream, spacing):
    count = grounded = 0
    last = None
    for row in report["results"]:
        if not row["completed"]:
            continue
        run = row["run"]
        answer = run["answer"]
        evidence = {item["id"]: item for item in run["evidence"] if item["id"] in answer["citations"]}
        if last is not None:
            time.sleep(max(0, spacing - (time.monotonic() - last)))
        last = time.monotonic()
        result = judge.judge(answer["summary"], evidence)
        print(json.dumps({"case": row["case_id"], "repeat": row["repeat"], "judge": judge.model,
                          **result}), file=stream, flush=True)
        count += 1
        grounded += result["grounded"]
    return {"grounded": grounded, "judged": count, "attempted": report["attempted"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--model", default="gemini-3.1-flash-lite")
    parser.add_argument("--spacing", type=float, default=4.3)
    args = parser.parse_args()
    if not 0 <= args.spacing <= 60:
        parser.error("Spacing must be 0 to 60 seconds")
    raw = args.report.read_bytes()
    judge = GeminiJudge(model=args.model, timeout=20)
    with args.output.open("x") as stream:
        summary = score(json.loads(raw), judge, stream, args.spacing)
    print(json.dumps({**summary, "judge": judge.model, "report_sha256": hashlib.sha256(raw).hexdigest()}))
