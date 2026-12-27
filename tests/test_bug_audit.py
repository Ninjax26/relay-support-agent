"""Regression tests for the 2026-12-03 bug audit (server-side findings R01, R04, R10, R11, R15)."""
import http.client
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from server import create_server
from supportops.jobs import JobRunner
from supportops.store import Store

try:
    import flask  # noqa: F401
except ImportError:
    flask = None


class StoreAuditTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.store = Store(str(Path(directory.name) / "audit.sqlite3"))
        self.jobs = JobRunner(self.store, workers=1, capacity=10)

    def run_case(self, message, key, user="u1"):
        queued = self.jobs.submit({"message": message, "account_id": "acct_demo", "mode": "demo"}, key, user_id=user)
        self.jobs.run_one()
        return self.store.get(queued["id"])

    def test_r01_decision_is_bound_to_the_reviewed_version(self):
        run = self.run_case("API timeout errors", "k1")
        with self.assertRaisesRegex(ValueError, "changed after you opened it"):
            self.store.decide(run["id"], "approve", expected_version=run["version"] - 1)
        self.assertEqual(self.store.get(run["id"])["status"], "awaiting_approval")
        approved = self.store.decide(run["id"], "approve", expected_version=run["version"])
        self.assertEqual(approved["status"], "approved")
        # A retried request for the same decision stays idempotent after the version moves on.
        self.assertEqual(self.store.decide(run["id"], "approve", expected_version=run["version"])["ticket_id"], approved["ticket_id"])
        with self.assertRaises(ValueError):
            self.store.decide(run["id"], "approve", expected_version="3")

    def test_r10_policy_limit_counts_code_points(self):
        self.assertEqual(len(self.store.add_policy("u1", "Symbols", "📦" * 3000)["text"]), 3000)
        with self.assertRaises(ValueError):
            self.store.add_policy("u1", "Too long", "é" * 1500 + "📦" * 1501)

    def test_r11_search_folds_unicode_case(self):
        run = self.run_case("Étiquette de retour pour ma commande", "k2")
        for query in ("Étiquette", "étiquette", "ÉTIQUETTE", "tiquette"):
            with self.subTest(query=query):
                self.assertIn(run["id"], [item["id"] for item in self.store.page(10, user_id="u1", query=query)["items"]])
        self.assertEqual(self.store.page(10, user_id="u1", query="Straße")["items"], [])


class LocalAdapterAuditTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.server = create_server(0, store=Store(str(Path(directory.name) / "local.sqlite3")), start_workers=False)
        import threading
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def post(self, body):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        connection.request("POST", "/api/runs", body=body, headers={"Content-Type": "application/json",
                                                                    "Host": f"127.0.0.1:{self.server.server_port}"})
        return connection.getresponse().status

    def test_r15_oversized_json_is_413_and_the_exact_limit_is_accepted_for_parsing(self):
        self.assertEqual(self.post(b"x" * 20_001), 413)
        self.assertEqual(self.post(b" " * 19_998 + b"{}"), 400)  # parsed, then rejected as an empty issue
        self.assertEqual(self.post(b""), 400)


@unittest.skipIf(flask is None, "Flask is not installed")
class HostedAuditTests(unittest.TestCase):
    def setUp(self):
        from tests.test_flask_app import FlaskAppTests
        self.case = FlaskAppTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        assert self.case.post("/api/session/register", {"username": "auditor", "password": "temporary review password"}).status_code == 200

    def billing_draft(self):
        from supportops.connectors.deliveries import DeliveryRunner
        from supportops.connectors.ticket_sandbox import HostedSandboxConnector
        runtime = self.case.runtime
        runtime.deliveries = DeliveryRunner(runtime.store, HostedSandboxConnector(runtime.store))
        run = self.case.post("/api/runs", {"message": "Duplicate charge on my invoice"}).get_json()
        path = "/api/runs/" + run["id"]
        ready = self.case.post(path + "/process", {}).get_json()
        return path + "/decision", ready

    def test_final_review_rechecks_money_refunds_and_wording_before_delivery(self):
        url, run = self.billing_draft()
        store = self.case.runtime.store
        for text in ("You paid 75 dollars.", "You paid 75 euros.", "You paid 75 SGD.",
                     "You paid 49 Canadian dollars.", "Your payment was seventy-five dollars.",
                     "A refund has been arranged.", "The customer has been refunded.",
                     "Your refund is on its way.", "We’ve refunded your payment.",
                     "You'll receive a refund.", "I have requested more details from the user.",
                     "Requesting clarification on your issue."):
            with self.subTest(text=text):
                response = self.case.post(url, {"decision": "approve", "edited_summary": text})
                self.assertEqual(response.status_code, 400)
                self.assertEqual(store.get(run["id"])["status"], "awaiting_approval")
                self.assertEqual(store.metrics()["tickets"], 0)
                self.assertEqual(store.metrics()["ticket_deliveries"], {})
        valid = self.case.post(url, {"decision": "approve", "edited_summary":
                              "A payment of 49 US dollars is recorded. No refund has been arranged. I recommend review."})
        self.assertEqual(valid.get_json()["ticket_delivery"]["state"], "delivered")

    def test_edited_money_checked_before_any_ticket_is_saved(self):
        url, run = self.billing_draft()
        store = self.case.runtime.store
        for amount in ("usd 75", "75 CAD", "75.00 UsD", "1,075.00 CHF"):
            response = self.case.post(url, {"decision": "approve", "edited_summary": f"Payment was {amount}."})
            self.assertEqual(response.status_code, 400)
            self.assertEqual(store.get(run["id"])["status"], "awaiting_approval")
            self.assertEqual(store.metrics()["tickets"], 0)
            self.assertEqual(store.metrics()["ticket_deliveries"], {})
        valid = self.case.post(url, {"decision": "approve", "edited_summary": "Payment was 49.00 usd."})
        self.assertEqual(valid.get_json()["ticket_delivery"]["state"], "delivered")

    def test_approval_replay_compares_effective_text_in_both_orders(self):
        edit = {"edited_summary": "Please contact our billing team for review."}
        for first, other in ((edit, {}), ({}, edit)):
            url, run = self.billing_draft()
            base = {"decision": "approve", "expected_version": run["version"]}
            saved = self.case.post(url, {**base, **first}).get_json()
            replay = self.case.post(url, {**base, **first})
            self.assertEqual(replay.get_json()["ticket_id"], saved["ticket_id"])
            conflict = self.case.post(url, {**base, **other})
            self.assertEqual(conflict.status_code, 409)
            self.assertEqual(conflict.get_json()["current"], saved)
            self.assertEqual(saved["ticket_delivery"]["state"], "delivered")
        self.assertEqual(self.case.runtime.deliveries.connector.sandbox.count(), 2)

    def test_r04_retry_returns_the_original_run_even_if_the_ticket_changed(self):
        request = {"message": "", "zendesk_ticket": "17", "account_id": "acct_demo", "mode": "demo", "request_id": "stable-receipt"}
        link = {"ticket_id": "17", "subdomain": "example"}
        with patch("supportops.connectors.pilot.import_ticket", side_effect=[("Invoice needs help", link),
                                                                  ("Invoice still needs help after update", link)]) as imported:
            first = self.case.post("/api/runs", request)
            retry = self.case.post("/api/runs", request)
        self.assertEqual((first.status_code, retry.status_code), (202, 202))
        self.assertEqual(first.get_json()["id"], retry.get_json()["id"])
        self.assertEqual(imported.call_count, 1)
        different = self.case.post("/api/runs", {**request, "zendesk_ticket": "18"})
        self.assertEqual(different.status_code, 400)

    def test_import_receipts_from_before_the_upgrade(self):
        runtime = self.case.runtime
        user = self.case.client.get("/api/session", headers=self.case.headers).get_json()["user"]
        # Pre-upgrade enqueue hashed resolved imports without a client_input snapshot.
        ticket = {"message": "Imported text", "account_id": "acct_demo", "mode": "demo",
                  "zendesk": {"ticket_id": "17", "subdomain": "example"}}
        invoice = {"message": "Check charges", "account_id": "workspace_invoice", "mode": "live",
                   "provider": "gemini", "use_policies": True, "invoice_snapshot": {"invoice": "in_example"}}
        cases = [
            (ticket, {"zendesk_ticket": "17"}, {"zendesk_ticket": "18"}),
            (invoice, {"account_id": "workspace_invoice", "message": "Check charges", "invoice_id": "in_example",
                       "use_policies": True, "mode": "live"}, {"invoice_id": "in_other"}),
        ]
        with patch("supportops.connectors.pilot.import_ticket") as zendesk, patch("supportops.connectors.pilot.read_invoice") as stripe:
            for index, (original, request, changed) in enumerate(cases):
                key = f"old-import-{index}"
                run = runtime.store.enqueue(original, key, user_id=user["id"])
                request["request_id"] = key
                replay = self.case.post("/api/runs", request)
                self.assertEqual(replay.status_code, 202)
                self.assertEqual(replay.get_json()["id"], run["id"])
                for change in (changed, {"use_policies": not request.get("use_policies", False)},
                               {"account_id": "acct_basic"}):
                    self.assertEqual(self.case.post("/api/runs", {**request, **change}).status_code, 400)
            self.assertEqual(runtime.store.stats(user["id"])["total"], 2)
            zendesk.assert_not_called()
            stripe.assert_not_called()

    def test_health_reports_the_deployed_revision(self):
        for key in ("RELAY_RELEASE_SHA", "VERCEL_GIT_COMMIT_SHA", "RENDER_GIT_COMMIT"):
            with self.subTest(key=key), patch.dict(os.environ, {key: "a" * 40}, clear=True):
                response = self.case.client.get("/api/health", headers=self.case.headers)
                self.assertEqual(response.get_json()["revision"], "a" * 40)

    def test_r15_hosted_exact_limit_is_not_413(self):
        response = self.case.client.post("/api/runs", data=b" " * 19_998 + b"{}", content_type="application/json", headers=self.case.headers)
        self.assertNotEqual(response.status_code, 413)


if __name__ == "__main__":
    unittest.main()
