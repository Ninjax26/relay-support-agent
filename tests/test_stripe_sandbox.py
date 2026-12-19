import io
import json
import os
import unittest
import urllib.error
from copy import deepcopy
from unittest.mock import patch

from supportops.agent import investigate
from supportops.connectors.stripe_sandbox import StripeEvidenceError, configured_invoices, get_record, invoice_evidence
from supportops.tools import Tools


INVOICE = {
    "id": "in_fixtureA",
    "object": "invoice",
    "livemode": False,
    "currency": "usd",
    "amount_due": 4900,
    "customer_email": "fixture@example.invalid",
    "customer_address": {"line1": "Fixture Street"},
}
CASE = {"name": "Stripe sandbox test", "stripe_invoice": INVOICE["id"]}
TEST_KEY = "rk_" + "test_" + "x" * 18


def row(suffix, amount, state="paid"):
    return {
        "id": "inpay_fixture" + suffix, "object": "invoice_payment", "invoice": INVOICE["id"],
        "livemode": False, "currency": "usd", "status": state, "amount_paid": amount, "amount_requested": 4900,
        "payment": {"type": "payment_intent", "payment_intent": "pi_fixture" + suffix},
    }


def ledger(*rows, has_more=False):
    return {"object": "list", "data": list(rows), "has_more": has_more}


class StripeSandboxTests(unittest.TestCase):
    def test_configuration_refuses_live_keys_and_duplicate_ids(self):
        with patch.dict(os.environ, {"RELAY_STRIPE_SANDBOX_KEY": "rk_" + "live_" + "x" * 18,
                                     "RELAY_STRIPE_INVOICE_A": INVOICE["id"]}, clear=True):
            self.assertEqual(configured_invoices(), {})
        with patch.dict(os.environ, {"RELAY_STRIPE_SANDBOX_KEY": TEST_KEY,
                                     "RELAY_STRIPE_INVOICE_A": INVOICE["id"],
                                     "RELAY_STRIPE_INVOICE_B": INVOICE["id"]}, clear=True):
            self.assertEqual(configured_invoices(), {})

    def test_uses_only_bounded_stripe_get_requests(self):
        with patch.dict(os.environ, {"RELAY_STRIPE_SANDBOX_KEY": TEST_KEY}, clear=True), patch(
            "supportops.connectors.stripe_sandbox.urllib.request.build_opener"
        ) as build:
            send = build.return_value.open
            send.side_effect = [io.BytesIO(json.dumps(INVOICE).encode()),
                                io.BytesIO(json.dumps(ledger(row("One", 4900), row("Two", 4900))).encode())]
            evidence = invoice_evidence(CASE)
        self.assertEqual(evidence["billing_outcome"], "duplicate")
        self.assertEqual([p["amount"] for p in evidence["payments"]], ["49.00", "49.00"])
        expected = ["/invoices/in_fixtureA", "/invoice_payments?invoice=in_fixtureA&limit=20"]
        for call, path in zip(send.call_args_list, expected, strict=True):
            request = call.args[0]
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.full_url, "https://api.stripe.com/v1" + path)
            self.assertEqual(call.kwargs["timeout"], 8)
        self.assertNotIn(TEST_KEY, json.dumps(evidence))
        self.assertNotIn(INVOICE["customer_email"], json.dumps(evidence))
        self.assertNotIn("Fixture Street", json.dumps(evidence))

    def test_one_full_payment_and_two_partial_payments_are_distinct(self):
        for rows, expected in (
            ((row("One", 4900), row("Open", None, state="open")), "single"),
            ((row("One", 2400), row("Two", 2500)), "needs_review"),
        ):
            with self.subTest(expected=expected), patch(
                "supportops.connectors.stripe_sandbox.get_record", side_effect=[INVOICE, ledger(*rows)]
            ):
                self.assertEqual(invoice_evidence(CASE)["billing_outcome"], expected)

    def test_stripe_reports_extra_payment_as_overpaid_with_zero_applied_to_invoice(self):
        invoice = {**INVOICE, "amount_overpaid": 4900}
        rows = ledger(row("One", 4900), row("Two", 0))
        with patch("supportops.connectors.stripe_sandbox.get_record", side_effect=[invoice, rows]):
            evidence = invoice_evidence(CASE)
        self.assertEqual(evidence["billing_outcome"], "duplicate")
        self.assertEqual(evidence["invoice_overpaid"], "49.00")
        with patch("supportops.connectors.stripe_sandbox.get_record", side_effect=[INVOICE, rows]):
            self.assertEqual(invoice_evidence(CASE)["billing_outcome"], "needs_review")
        env = {"RELAY_STRIPE_SANDBOX_KEY": TEST_KEY, "RELAY_STRIPE_INVOICE_A": INVOICE["id"]}
        with patch.dict(os.environ, env, clear=True), patch(
            "supportops.connectors.stripe_sandbox.get_record", side_effect=[invoice, rows]
        ):
            run = investigate("Please investigate a duplicate charge.", "stripe_a")
        self.assertEqual(run["answer"]["action"], "billing_review")
        self.assertIn("overpayment", run["answer"]["summary"])
        self.assertTrue(run["verification"]["passed"])

    def test_incomplete_live_or_duplicate_source_records_are_rejected(self):
        same = deepcopy(row("Two", 4900))
        same["payment"]["payment_intent"] = "pi_fixtureOne"
        for invoice, payments in (
            ({**INVOICE, "livemode": True}, ledger()),
            (INVOICE, ledger(row("One", 4900), has_more=True)),
            (INVOICE, ledger({**row("One", 4900), "invoice": "in_other"})),
            (INVOICE, ledger(row("One", 4900), same)),
        ):
            with patch("supportops.connectors.stripe_sandbox.get_record", side_effect=[invoice, payments]):
                with self.assertRaises(StripeEvidenceError):
                    invoice_evidence(CASE)

    def test_upstream_errors_expose_no_provider_body(self):
        error = urllib.error.HTTPError("https://api.stripe.com/v1/invoices", 403, "test", {},
                                      io.BytesIO(b"private provider payload"))
        with patch.dict(os.environ, {"RELAY_STRIPE_SANDBOX_KEY": TEST_KEY}), patch(
            "supportops.connectors.stripe_sandbox.urllib.request.build_opener"
        ) as build:
            build.return_value.open.side_effect = error
            with self.assertRaisesRegex(StripeEvidenceError, "read access") as caught:
                get_record("/invoices/in_fixtureA")
        self.assertNotIn("private provider payload", str(caught.exception))

    def test_full_investigations_cite_stripe_and_keep_human_review(self):
        env = {"RELAY_STRIPE_SANDBOX_KEY": TEST_KEY, "RELAY_STRIPE_INVOICE_A": INVOICE["id"]}
        message = "Please investigate a possible duplicate charge."
        policy = {"id": "POL-billing", "title": "Duplicate charge policy", "text": "Ask for the payment date."}
        for rows, expected in (
            ((row("One", 4900), row("Two", 4900)), "billing_review"),
            ((row("One", 4900),), "support_review"),
        ):
            with self.subTest(expected=expected), patch.dict(os.environ, env, clear=True), patch(
                "supportops.connectors.stripe_sandbox.get_record", side_effect=[INVOICE, ledger(*rows)]
            ):
                run = investigate(message, "stripe_a", workspace_policies=[policy])
            self.assertEqual(run["status"], "awaiting_approval")
            self.assertTrue(run["verification"]["passed"])
            self.assertEqual(run["answer"]["action"], expected)
            self.assertIn("ACCOUNT", run["answer"]["citations"])
            self.assertIn("POL-billing", run["answer"]["citations"])
            self.assertNotIn("ticket_id", run)

    def test_missing_external_evidence_cannot_be_replaced_with_playbook_only(self):
        env = {"RELAY_STRIPE_SANDBOX_KEY": TEST_KEY, "RELAY_STRIPE_INVOICE_A": INVOICE["id"]}
        with patch.dict(os.environ, env, clear=True):
            tools = Tools("stripe_a")
            tools.call("update_plan", {"objective": "Investigate", "steps": ["Inspect payments"], "missing_information": []})
            tools.call("search_knowledge", {"query": "Duplicate payment investigation"})
            proposal = {"action": "support_review", "summary": "Please provide the payment date.",
                        "reason": "Review the report.", "citations": ["KB-101"]}
            self.assertFalse(tools.call("verify_case", proposal)["passed"])
