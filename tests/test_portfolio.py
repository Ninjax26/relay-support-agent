"""Guest workspaces, retrieval fallback, cost settings, connectors layout and groundedness judges."""
import importlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from supportops.api import Headers, RelayAPI, Request, match, pricing
from supportops.auth import Accounts, Throttled
from supportops.groundedness import GeminiJudge, RulesJudge, agreement, fixture_evidence
from supportops.jobs import JobRunner
from supportops.retrieval import Retriever
from supportops.store import Store
from supportops.tools import TRIAGE_DOC, Tools

ROOT = Path(__file__).resolve().parent.parent
ORIGIN = "https://relay.example"


class HostedAPI:
    def __init__(self, test):
        directory = tempfile.TemporaryDirectory()
        test.addCleanup(directory.cleanup)
        store = Store(str(Path(directory.name) / "portfolio.sqlite3"))
        self.accounts = Accounts(store)
        self.runtime = SimpleNamespace(public_origin=ORIGIN, server_port=443, accounts=self.accounts, store=store,
                                       google_login=None, jobs=JobRunner(store, workers=1, capacity=20),
                                       deliveries=None, request_worker=True)
        self.cookie = ""

    def call(self, method, path, body=None):
        headers = {"Host": "relay.example", "Origin": ORIGIN, "Cookie": self.cookie}
        raw = b""
        if method == "POST":
            headers["Content-Type"] = "application/json"
            raw = json.dumps(body or {}).encode()
        found = match(method, path)
        route = (found[1], found[2], found[3]) if found else None
        response = RelayAPI(self.runtime).handle(Request(method, path, "", Headers(headers.items()), raw), route)
        for cookie in response.cookies:
            if cookie.startswith("relay_session="):
                self.cookie = cookie.split(";")[0]
        return response.status, json.loads(response.body or b"null")


class GuestTests(unittest.TestCase):
    def test_guest_gets_a_private_demo_only_workspace(self):
        api = HostedAPI(self)
        self.assertEqual(api.call("GET", "/api/runs")[0], 401)
        self.assertEqual(api.call("POST", "/api/session/guest")[0], 200)
        status, session = api.call("GET", "/api/session")
        self.assertEqual((session["user"]["username"], session["user"]["guest"]), ("Guest", True))
        status, run = api.call("POST", "/api/runs", {"message": "API timeout errors", "account_id": "acct_demo", "mode": "demo"})
        self.assertEqual(status, 202)
        status, live = api.call("POST", "/api/runs", {"message": "API timeout errors", "account_id": "acct_demo", "mode": "live"})
        self.assertEqual(status, 400)
        self.assertIn("demo agent only", live["error"])
        other = HostedAPI.__new__(HostedAPI)
        other.runtime, other.cookie = api.runtime, ""
        other.call("POST", "/api/session/guest")
        self.assertEqual(other.call("GET", "/api/runs/" + run["id"])[0], 404)

    def test_guest_creation_is_rate_limited_and_names_are_reserved(self):
        api = HostedAPI(self)
        api.accounts.guest_limit = 2
        api.accounts.start_guest()
        api.accounts.start_guest()
        with self.assertRaises(Throttled):
            api.accounts.start_guest()
        with self.assertRaises(ValueError):
            api.accounts.authenticate("guest-impostor", "a long enough password", register=True)

    def test_guest_sessions_expire_after_a_day(self):
        api = HostedAPI(self)
        token = api.accounts.start_guest()
        with patch("supportops.auth.time.time", return_value=__import__("time").time() + 86401):
            self.assertIsNone(api.accounts.identify(token))


class RetrievalFallbackTests(unittest.TestCase):
    def test_sparse_matches_are_padded_with_the_triage_playbook(self):
        docs = json.loads((ROOT / "data/knowledge.json").read_text())
        retriever = Retriever(docs, fallback_id=TRIAGE_DOC)
        results, meta = retriever.search("Something odd happened but I cannot describe it yet")
        self.assertIn(TRIAGE_DOC, [doc["id"] for doc in results])
        self.assertEqual(meta["padded_with"], TRIAGE_DOC)
        full, meta = retriever.search("billing refund export plan password login api")
        self.assertIsNone(meta["padded_with"])
        with self.assertRaises(ValueError):
            Retriever(docs, fallback_id="KB-999")

    def test_tools_use_the_fallback(self):
        tools = Tools("acct_demo")
        self.assertIn(TRIAGE_DOC, [doc["id"] for doc in tools.search("No playbook explains this unusual interface issue")])


class PricingTests(unittest.TestCase):
    def test_prices_come_only_from_settings(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(pricing())
        with patch.dict(os.environ, {"RELAY_PRICE_INPUT_PER_MTOK": "0.3", "RELAY_PRICE_OUTPUT_PER_MTOK": "2.5"}):
            self.assertEqual(pricing(), {"currency": "USD", "input_per_mtok": 0.3, "output_per_mtok": 2.5})
        with patch.dict(os.environ, {"RELAY_PRICE_INPUT_PER_MTOK": "-1", "RELAY_PRICE_OUTPUT_PER_MTOK": "x"}):
            self.assertIsNone(pricing())


class ConnectorLayoutTests(unittest.TestCase):
    def test_optional_integrations_live_in_connectors(self):
        for name in ("stripe_sandbox", "pilot", "ticketing", "ticket_sandbox", "deliveries"):
            self.assertTrue(importlib.import_module("supportops.connectors." + name))
            self.assertFalse((ROOT / "supportops" / f"{name}.py").exists())


class GroundednessTests(unittest.TestCase):
    def test_agreement_metrics(self):
        result = agreement([(True, True), (False, False), (False, True), (True, False)])
        self.assertEqual((result["accuracy"], result["ungrounded_recall"], result["ungrounded_precision"]), (0.5, 0.5, 0.5))
        self.assertIsNone(agreement([]))

    def test_rules_judge_catches_numbers_and_reimbursements(self):
        judge = RulesJudge()
        evidence = fixture_evidence("acct_demo", ["ACCOUNT", "KB-101"])
        self.assertFalse(judge.judge("The ledger shows two settled USD 59 payments for INV-204.", evidence)["grounded"])
        self.assertTrue(judge.judge("No refund has been issued.", evidence)["grounded"])
        self.assertFalse(judge.judge("Good news: we have already reimbursed the second charge to your card.", evidence)["grounded"])

    def test_gemini_judge_parses_sentence_labels(self):
        reply = "The API is degraded. It will be fixed by Friday."
        body = {"choices": [{"message": {"content": json.dumps({"sentences": [
            {"index": 1, "supported": True, "reason": "status"}, {"index": 2, "supported": False, "reason": "no ETA"}]})}}]}
        with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(body).encode())):
            verdict = GeminiJudge(key="test-key").judge(reply, fixture_evidence("acct_demo", ["STATUS-api"]))
        self.assertEqual(verdict, {"grounded": False, "unsupported": ["It will be fixed by Friday."]})

    def test_incomplete_judge_results_are_never_scored_as_grounded(self):
        valid = {"index": 1, "supported": True}
        for labels in ([valid], [valid, valid], [valid, {"index": 2, "supported": "false"}],
                       [valid, {"index": 3, "supported": True}]):
            body = {"choices": [{"message": {"content": json.dumps({"sentences": labels})}}]}
            with patch("urllib.request.urlopen", return_value=io.BytesIO(json.dumps(body).encode())):
                with self.assertRaisesRegex(RuntimeError, "invalid sentence labels"):
                    GeminiJudge(key="fixture").judge("First. Second.", {})

    def test_seed_set_is_well_formed(self):
        data = json.loads((ROOT / "data/groundedness_cases.json").read_text())
        self.assertEqual(len({case["id"] for case in data["cases"]}), len(data["cases"]))
        for case in data["cases"]:
            self.assertTrue(fixture_evidence(case["account_id"], case["evidence"]))


if __name__ == "__main__":
    unittest.main()
