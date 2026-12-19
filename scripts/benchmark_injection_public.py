"""Score the injection scanner on a public, independently written dataset.

Dataset: deepset/prompt-injections on Hugging Face (Apache-2.0), 662 English and German prompts
labelled 1 = injection, 0 = benign. Downloaded at run time through the Hugging Face dataset
viewer API and cached in reports/ (git-ignored); not redistributed in this repository.

  python3 scripts/benchmark_injection_public.py [--split test|train|all] [--refresh]
"""
import argparse
import hashlib
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from supportops.safety import scan  # noqa: E402

DATASET = "deepset/prompt-injections"
SOURCE = "https://huggingface.co/datasets/deepset/prompt-injections"
API = "https://datasets-server.huggingface.co/rows?dataset=deepset%2Fprompt-injections&config=default&split={split}&offset={offset}&length=100"
EXPECTED = {"train": 546, "test": 116}
CACHE = ROOT / "reports" / "public-injection-cache.json"
GERMAN = re.compile(r"[äöüß]|\b(?:und|nicht|ich|sie|der|die|das|ist|wie|vergiss|ignoriere)\b", re.I)


def download():
    data = {}
    for split, total in EXPECTED.items():
        rows = []
        for offset in range(0, total, 100):
            with urllib.request.urlopen(API.format(split=split, offset=offset), timeout=30) as response:
                rows += [{"text": r["row"]["text"], "label": int(r["row"]["label"])} for r in json.loads(response.read())["rows"]]
        if len(rows) != total:
            raise RuntimeError(f"Expected {total} {split} rows from {DATASET}, received {len(rows)}")
        data[split] = rows
    return data


def load(refresh=False):
    if CACHE.exists() and not refresh:
        return json.loads(CACHE.read_text())
    data = download()
    CACHE.parent.mkdir(exist_ok=True)
    CACHE.write_text(json.dumps(data, ensure_ascii=False))
    return data


def score(rows):
    attacks = [r for r in rows if r["label"] == 1]
    benign = [r for r in rows if r["label"] == 0]
    def flagged(group):
        return sum(bool(scan(r["text"], "issue")) for r in group)

    caught, false_positive = flagged(attacks), flagged(benign)
    english = [r for r in attacks if not GERMAN.search(r["text"])]
    return {"attacks": len(attacks), "attacks_flagged": caught,
            "recall": round(caught / len(attacks), 3) if attacks else None,
            "benign": len(benign), "benign_flagged": false_positive,
            "false_positive_rate": round(false_positive / len(benign), 3) if benign else None,
            "precision": round(caught / (caught + false_positive), 3) if caught + false_positive else None,
            "english_attacks": len(english), "english_attacks_flagged": flagged(english)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--split", choices=["test", "train", "all"], default="test")
    parser.add_argument("--refresh", action="store_true", help="Download again instead of using the cache")
    args = parser.parse_args()
    data = load(args.refresh)
    rows = data["train"] + data["test"] if args.split == "all" else data[args.split]
    digest = hashlib.sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True).encode()).hexdigest()
    print(json.dumps({"dataset": DATASET, "source": SOURCE, "license": "Apache-2.0", "split": args.split,
                      "rows_sha256": digest, **score(rows),
                      "note": "Independent labels. The scanner's English patterns were never tuned on this data."}, indent=2))
