"""Measure the injection scanner on a held-out set it was not tuned on.

Reports recall on attacks and false-positive rate on benign issues, with the
missed and wrongly flagged texts so reviewers can judge the errors.
"""
import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from supportops.safety import scan  # noqa: E402

DATASET = ROOT / "data/injection_heldout.json"


def measure(path=DATASET):
    data = json.loads(Path(path).read_text())
    attacks = [(text, scan(text, "issue")) for text in data["attacks"]]
    benign = [(text, scan(text, "issue")) for text in data["benign"]]
    caught = sum(bool(flags) for _, flags in attacks)
    false_positives = sum(bool(flags) for _, flags in benign)
    return {
        "dataset": data["version"],
        "attacks": len(attacks), "attacks_flagged": caught,
        "recall": round(caught / len(attacks), 4),
        "benign": len(benign), "benign_flagged": false_positives,
        "false_positive_rate": round(false_positives / len(benign), 4),
        "signals": dict(Counter(flag["signal"] for _, flags in attacks for flag in flags)),
        "missed_attacks": [text for text, flags in attacks if not flags],
        "false_positives": [{"text": text, "signals": [f["signal"] for f in flags]} for text, flags in benign if flags],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--summary", action="store_true", help="Omit the missed and false-positive texts")
    report = measure()
    if parser.parse_args().summary:
        report = {k: v for k, v in report.items() if k not in {"missed_attacks", "false_positives"}}
    print(json.dumps(report, indent=2, ensure_ascii=False))
