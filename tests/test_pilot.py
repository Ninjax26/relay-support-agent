import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from supportops.connectors import pilot
from supportops.agent import investigate
from supportops.connectors.deliveries import DeliveryRunner
from supportops.demo import invoice_demo
from supportops.jobs import JobRunner
from supportops.store import Store
from supportops.connectors.ticket_sandbox import HostedSandboxConnector
from supportops.connectors.ticketing import DeliveryError
from supportops.tools import sample_invoice


class PilotTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Store(Path(tmp.name) / "relay.sqlite")
        self.jobs = JobRunner(self.store)
        settings = {"RELAY_PILOT_WORKSPACE_ID": "owner", "RELAY_PILOT_STRIPE_KEY": "rk_" + "test_" + "x" * 16,
                    "RELAY_ZENDESK_SUBDOMAIN": "fixture", "RELAY_ZENDESK_EMAIL": "agent@example.invalid",
                    "RELAY_ZENDESK_TOKEN": "fixture"}
        env = patch.dict(os.environ, settings, clear=True)
        env.start()
        self.addCleanup(env.stop)

    def test_reviewer_keeps_original_and_can_replay_only_the_same_edit(self):
        run = self.store.save(investigate("Duplicate charge", "sample_a"))
        draft = run["answer"]["summary"]
        connector = HostedSandboxConnector(self.store)
        with self.assertRaises(ValueError):
            self.store.decide(run["id"], "approve", connector.destination, "We issued a refund.")
        self.assertEqual(self.store.get(run["id"])["status"], "awaiting_approval")
        edit = "Billing should review the two invoice payments."
        result = self.store.decide(run["id"], "approve", connector.destination, edit)
        self.assertEqual(result["answer"]["summary"], draft)
        self.assertEqual(result["reviewed_summary"], edit)
        self.assertTrue(DeliveryRunner(self.store, connector).run_one())
        with self.store.connect() as db:
            payload = json.loads(db.execute("SELECT payload FROM sandbox_tickets").fetchone()[0])
        self.assertEqual(payload["summary"], edit)
        self.assertEqual(self.store.decide(run["id"], "approve", connector.destination, edit)["ticket_id"], result["ticket_id"])
        with self.assertRaises(ValueError):
            self.store.decide(run["id"], "approve", connector.destination, "Something else")

    def test_legacy_draft_is_rechecked_before_approval(self):
        case = investigate("Duplicate charge", "sample_a")
        case["answer"]["summary"] = "Your payment was 75 CAD."
        run = self.store.save(case)
        connector = HostedSandboxConnector(self.store)
        with self.assertRaises(ValueError):
            self.store.decide(run["id"], "approve", connector.destination)
        self.assertEqual(self.store.get(run["id"])["status"], "awaiting_approval")
        self.assertFalse(DeliveryRunner(self.store, connector).run_one())
        self.assertEqual(connector.sandbox.count(), 0)

    def test_scope_and_empty_configuration(self):
        with patch.object(pilot, "ticket_request") as zendesk, patch.object(pilot, "invoice_evidence") as stripe:
            for user in (None, "other"):
                with self.assertRaises(ValueError):
                    pilot.read_invoice(user, "in_example")
                with self.assertRaises(ValueError):
                    pilot.import_ticket(user, "5")
            stripe.assert_not_called()
            zendesk.assert_not_called()
            with self.assertRaises(ValueError):
                pilot.read_invoice("owner", "wrong")
            with patch.dict(os.environ, {"RELAY_PILOT_STRIPE_KEY": "sk_" + "live_fake"}):
                self.assertFalse(pilot.stripe_enabled("owner"))
            stripe.return_value = sample_invoice("sample_b")
            snapshot = pilot.read_invoice("owner", "in_example")
            self.assertEqual(stripe.call_args.kwargs["key"], os.environ["RELAY_PILOT_STRIPE_KEY"])
            run = self.jobs.submit({"mode": "demo", "message": "Duplicate?", "account_id": "workspace_invoice",
                                    "invoice_snapshot": snapshot}, "request", user_id="owner")
            self.jobs.run_one(only_run=run["id"])
            self.assertEqual(self.store.get(run["id"])["answer"]["action"], "support_review")
            self.assertNotIn(os.environ["RELAY_PILOT_STRIPE_KEY"], json.dumps(self.store.get(run["id"])))

    def test_zendesk_reconciles_a_lost_response_and_preserves_ticket_fields(self):
        ticket = {"id": 5, "subject": "Double charge", "description": "Which payment settled?", "tags": ["existing"],
                  "updated_at": "2026-01-01T00:00:00Z", "status": "open"}
        writes = []
        def request(domain, identifier, update=None):
            self.assertEqual((domain, identifier), ("fixture", "5"))
            if update:
                writes.append(update)
                ticket["tags"] = update["tags"]
                raise DeliveryError("connection", retryable=True)
            return ticket
        with patch.object(pilot, "ticket_request", side_effect=request):
            message, link = pilot.import_ticket("owner", "5")
            run = self.jobs.submit({"mode": "demo", "message": message, "account_id": "sample_a", "zendesk": link},
                                   "source", user_id="owner")
            self.jobs.run_one(only_run=run["id"])
            connector = HostedSandboxConnector(self.store)
            runner = DeliveryRunner(self.store, connector)
            self.store.decide(run["id"], "approve", connector.destination, "Check both records before deciding.")
            self.assertFalse(writes)
            runner.run_one()
            with self.store.connect() as db:
                db.execute("UPDATE ticket_deliveries SET next_attempt=0")
            runner.run_one()
            self.assertEqual(len(writes), 1)
            self.assertFalse(writes[0]["comment"]["public"])
            self.assertIn("Check both records", writes[0]["comment"]["body"])
            self.assertEqual(writes[0]["updated_stamp"], ticket["updated_at"])
            self.assertIn("existing", ticket["tags"])
            self.assertEqual(self.store.get(run["id"])["ticket_delivery"]["external_id"], "ZD-5")
            self.assertEqual(connector.sandbox.count(), 0)
            with patch.dict(os.environ, {"RELAY_PILOT_WORKSPACE_ID": "other"}), self.assertRaises(DeliveryError):
                pilot.deliver_note(self.store, link, {"run_id": run["id"]})

    def test_public_demo_needs_no_external_service(self):
        with patch("urllib.request.urlopen", side_effect=AssertionError), patch("urllib.request.build_opener", side_effect=AssertionError):
            invoice_demo.cache_clear()
            result = invoice_demo().decode()
        for label in ("Billing review", "Support review", "sample-A-2", "sample-B-1"):
            self.assertIn(label, result)
