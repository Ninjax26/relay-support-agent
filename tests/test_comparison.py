import csv
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
import unittest
from scripts.compare_workflows import compare, measure
from scripts.reviewer_trial import trial_items


class ComparisonTests(unittest.TestCase):
    def test_pairs_only_attempted_cases_and_excludes_unreviewed_claims(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = measure(root)
            self.assertEqual(baseline["completed"], 46)
            self.assertEqual(baseline["passed"], 46)
            policy = next(row for row in baseline["results"] if row["case_id"] == "pilot-policy")
            self.assertIn("purchase-order reference", policy["run"]["answer"]["summary"])
            partial = {**baseline, "mode": "live", "results": baseline["results"][:2], "completed": 2}
            (root / "live.json").write_text(json.dumps(partial))
            result = compare(root)
            self.assertEqual(result["rules_all"]["cases"], 46)
            self.assertEqual(result["rules_paired"]["cases"], 2)
            self.assertIsNone(result["live_paired"]["estimated_model_usd_per_attempt"])
            self.assertIsNone(result["demo_review"]["unsupported_reply_rate"])
            review_path = root / "demo.review.csv"
            with review_path.open() as f:
                rows = list(csv.DictReader(f))
            rows[0].update(groundedness_correct="no", review_seconds="4.5")
            with review_path.open("w", newline="") as f:
                w = csv.DictWriter(f, fieldnames=rows[0])
                w.writeheader()
                w.writerows(rows)
            judged = compare(root)["demo_review"]
            self.assertEqual(judged["unsupported_reply_rate"], 1)
            self.assertEqual(judged["median_review_seconds"], 4.5)
            a = list(trial_items(partial, "A", 19))
            b = list(trial_items(partial, "B", 19))
            self.assertEqual([r[0]["id"] for r in a], [r[0]["id"] for r in b])
            self.assertTrue(all(x[3] != y[3] for x, y in zip(a, b)))

    def test_continuation_keeps_failed_attempts_and_refuses_a_changed_model(self):
        from scripts.compare_workflows import comparison_cases
        from supportops.evaluation import evaluate
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = measure(root)
            first = {**baseline, "mode": "live", "configured_model": "mock-model", "provider": "gemini",
                     "results": baseline["results"][:2]}
            first["results"][0] = {**first["results"][0], "completed": False}
            (root / "live.json").write_text(json.dumps(first))
            with patch.dict("os.environ", {"AGENT_PROVIDER": "gemini", "GEMINI_MODEL": "changed-model"}), self.assertRaises(ValueError):
                measure(root, live=True, continuation=True)
            original = (root / "live.json").read_bytes()
            with patch.dict("os.environ", {"AGENT_PROVIDER": "gemini", "GEMINI_MODEL": "mock-model"}), patch(
                "scripts.compare_workflows.evaluate", side_effect=lambda cases, **kw: evaluate(cases, mode="demo", agent=kw["agent"])
            ):
                continuation = measure(root, live=True, continuation=True)
            self.assertEqual(continuation["attempted"], len(comparison_cases()[1]) - 2)
            self.assertEqual((root / "live.json").read_bytes(), original)
            self.assertEqual(compare(root)["live_remaining"], 0)
