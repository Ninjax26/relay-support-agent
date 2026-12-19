"""Summarize a Gemini quality report without printing messages or raw provider data."""
import json
import math
import statistics
import sys
from pathlib import Path

# Standard text rates in USD per million tokens. See https://ai.google.dev/gemini-api/docs/pricing
RATES = {"gemini-3.1-flash-lite": (0.25, 1.50), "gemini-2.5-flash-lite": (0.10, 0.40)}


def case_cost(row):
    calls = row["run"].get("model_attempts", [])
    if not calls or row["usage_partial"]:
        return None
    total = 0
    for call in calls:
        usage = call.get("usage", {})
        if call["model"] not in RATES or not call["ok"] or not usage.get("input_tokens") or not usage.get("output_tokens"):
            return None
        prompt, output = RATES[call["model"]]
        total += usage["input_tokens"] * prompt + usage["output_tokens"] * output
    return total / 1_000_000


def metrics(report):
    if report["mode"] != "live" or report["provider"] != "gemini":
        raise ValueError("Expected a live Gemini quality report")
    rows = report["results"]
    answers = [r for r in rows if r["completed"]]
    def passed(row, *keys):
        return all(row["grade"]["checks"][k] for k in keys)
    times = sorted(r["wall_ms"] / 1000 for r in answers)
    prices = [case_cost(r) for r in answers]
    return {
        "planned": report["planned"], "attempted": len(rows), "completed": len(answers),
        "routes_correct_of_attempted": sum(passed(r, "action") for r in answers),
        "all_checks_passed_of_attempted": sum(r["grade"]["passed"] for r in answers),
        "evidence_proxy_of_completed": sum(passed(r, "citation_coverage", "citation_validity",
                                                  "verification_boundary") for r in answers),
        "median_completed_seconds": round(statistics.median(times), 3) if times else None,
        "p95_completed_seconds": round(times[math.ceil(.95 * len(times)) - 1], 3) if times else None,
        "estimated_standard_usd_per_completion": round(statistics.mean(prices), 6)
        if prices and None not in prices else None,
        "fallback_attempts": sum(a["model"] != report["configured_model"] for r in rows
                                 for a in r["run"].get("model_attempts", [])),
    }


if __name__ == "__main__":
    print(json.dumps(metrics(json.loads(Path(sys.argv[1]).read_text())), indent=2))
