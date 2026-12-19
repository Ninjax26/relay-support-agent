import csv
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from scripts.score_replies import score

from scripts import benchmark_external_routes as external


class ExternalRouteTests(unittest.TestCase):
    def test_reject_unpinned_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.csv"
            path.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "pinned"):
                external.sample(path)

    def test_selection_and_no_reference_answer_leakage(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "data.csv"
            with path.open("w", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["instruction", "intent", "response"])
                for intent in external.STRATA:
                    for number in range(10):
                        writer.writerow([f"Example {intent} {number}", intent, "secret reference"])
            with patch.object(external, "SHA", hashlib.sha256(path.read_bytes()).hexdigest()):
                cases = external.sample(path)
                self.assertEqual(cases, external.sample(path))
            self.assertEqual(len({c["issue"] for c in cases}), 24)
            self.assertNotIn("secret reference", str(cases))
            for route in ["support_review", "billing_review", "identity_review"]:
                self.assertEqual(sum(c["expected_actions"] == [route] for c in cases), 8)

    def test_judge_sees_only_cited_evidence_and_completed_replies(self):
        judge = Mock(model="test")
        judge.judge.return_value = {"grounded": False, "unsupported": ["test"]}
        report = {"attempted": 2, "results": [{"completed": False}, {
            "case_id": "x", "completed": True, "repeat": 1,
            "run": {"answer": {"citations": ["A"], "summary": "test"},
                    "evidence": [{"id": "A"}, {"id": "B"}]}}]}
        stream = io.StringIO()
        self.assertEqual(score(report, judge, stream, 0), {"grounded": 0, "judged": 1, "attempted": 2})
        judge.judge.assert_called_once_with("test", {"A": {"id": "A"}})
        self.assertFalse(json.loads(stream.getvalue())["grounded"])
