"""Structured claims are checked field by field against cited records."""
import unittest
from supportops.agent import investigate
from supportops.claims import schema
from supportops.tools import Tools, ToolError, definitions
from supportops.verification import check_proposal
from test_agent import PLAN, FakePlanner


def claim(kind, value, subject=""):
    return {"type": kind, "subject": subject, "value": value}


class ClaimTests(unittest.TestCase):
    def test_money_words_and_refund_status_in_agent_reply(self):
        tools = self.prepared()
        valid = [claim("payment_amount", "USD 49", "INV-204")]
        self.assertTrue(self.verify(tools, "You paid 49 dollars.", valid)["passed"])
        self.assertTrue(self.verify(tools, "Try 2 steps. You paid 49 dollars.", valid)["passed"])
        for text in ("You paid 49 dollars.", "You paid 75 SGD.", "Your refund is on its way.",
                     "Your payment has been refunded.", "A refund has been arranged."):
            with self.subTest(text=text):
                self.assertFalse(self.verify(tools, text, [])["passed"])

    def prepared(self, account="acct_demo"):
        tools = Tools(account, require_claims=True)
        tools.call("update_plan", PLAN)
        for query in ("Duplicate payment investigation", "API timeout incident playbook", "Data export eligibility"):
            tools.call("search_knowledge", {"query": query})
        tools.call("lookup_account", {})
        tools.call("check_service", {"service": "api"})
        tools.call("check_service", {"service": "exports"})
        return tools

    def verify(self, tools, summary, claims, refs=("KB-101", "ACCOUNT"), action="support_review"):
        return tools.call("verify_case", {"summary": summary, "citations": list(refs), "action": action,
                                          "reason": "Human review required.", "claims": claims})

    def codes(self, result):
        return {finding["code"] for finding in result.get("findings", [])}

    def test_supported_claims_pass(self):
        tools = self.prepared()
        result = self.verify(tools, "The ledger shows two settled USD 49 payments against INV-204.",
                             [claim("settled_payment_count", "2", "INV-204"), claim("payment_amount", "usd 49.00", "INV-204"),
                              claim("duplicate_payment", "true", "INV-204"), claim("account_plan", "pro")])
        self.assertTrue(result["passed"], result)

    def test_each_claim_type_rejects_contradictions(self):
        tools = self.prepared()
        cases = [
            (claim("payment_amount", "CAD 75", "INV-204"), ("KB-101", "ACCOUNT")),
            (claim("settled_payment_count", "3", "INV-204"), ("KB-101", "ACCOUNT")),
            (claim("account_plan", "Business"), ("KB-101", "ACCOUNT")),
            (claim("account_locked", "true"), ("KB-101", "ACCOUNT")),
            (claim("export_eligible", "false"), ("KB-104", "ACCOUNT")),
            (claim("service_state", "operational", "api"), ("KB-102", "STATUS-api")),
            (claim("incident_region", "eu-west-1", "api"), ("KB-102", "STATUS-api")),
            (claim("incident_id", "INC-999", "api"), ("KB-102", "STATUS-api")),
        ]
        for item, refs in cases:
            with self.subTest(claim=item):
                result = self.verify(tools, "Review needed.", [item], refs)
                self.assertFalse(result["passed"])
                self.assertIn("claim_" + item["type"], self.codes(result))

    def test_claims_need_cited_records(self):
        tools = self.prepared()
        result = self.verify(tools, "Review needed.", [claim("account_plan", "Pro")], ("KB-106",))
        self.assertIn("claim_account_plan", self.codes(result))
        result = self.verify(tools, "Review needed.", [claim("service_state", "degraded", "api")], ("KB-106",))
        self.assertIn("claim_service_state", self.codes(result))

    def test_duplicate_denial_is_checked(self):
        tools = self.prepared("acct_basic")
        self.assertTrue(self.verify(tools, "Review needed.", [claim("duplicate_payment", "false")])["passed"])
        self.assertIn("claim_duplicate_payment", self.codes(self.verify(tools, "Review needed.", [claim("duplicate_payment", "true")])))

    def test_undeclared_facts_in_text_fail_in_every_notation(self):
        tools = self.prepared()
        for text in ("Your payment was usd 75.", "Your payment was 75 CAD.", "Your payment was $1,049.50.",
                     "Incident INC-042 is open.", "The outage is in ap-south-1.", "Your plan is Pro.",
                     "The account is not locked.", "We see two settled payments."):
            with self.subTest(text=text):
                result = self.verify(tools, text, [], ("KB-101", "ACCOUNT", "STATUS-api"))
                self.assertIn("undeclared_claim", self.codes(result), result)

    def test_declared_but_wrong_fact_is_caught_by_the_claim(self):
        tools = self.prepared()
        result = self.verify(tools, "Your payment was usd 75.", [claim("payment_amount", "USD 75", "INV-204")])
        self.assertEqual(self.codes(result) & {"claim_payment_amount", "undeclared_claim"}, {"claim_payment_amount"})

    def test_live_runs_must_declare_claims(self):
        tools = self.prepared()
        result = tools.call("verify_case", {"summary": "Review needed.", "citations": ["KB-106"],
                                            "action": "support_review", "reason": "Human review required."})
        self.assertFalse(result["passed"])
        self.assertTrue(any("structured claims" in issue for issue in result["issues"]))

    def test_tool_schema_and_shape_validation(self):
        verify = next(d for d in definitions() if d["name"] == "verify_case")
        self.assertEqual(verify["parameters"]["properties"]["claims"], schema())
        self.assertIn("claims", verify["parameters"]["required"])
        tools = self.prepared()
        for bad in ([{"type": "made_up", "subject": "", "value": "x"}], [{"type": "account_plan", "value": "Pro"}], "Pro"):
            with self.subTest(bad=bad), self.assertRaises(ToolError):
                self.verify(tools, "Review needed.", bad)

    def test_reviewer_edits_are_not_asked_for_claims(self):
        evidence = {"ACCOUNT": self.prepared().evidence["ACCOUNT"]}
        proposal = {"summary": "Your plan is Pro.", "reason": "Review.", "citations": ["ACCOUNT"], "claims": []}
        self.assertEqual(check_proposal(proposal, evidence, declared=False), [])
        self.assertTrue(check_proposal({**proposal, "summary": "Your plan is Basic."}, evidence, declared=False))

    def test_demo_answers_carry_verified_claims(self):
        for message, account, expected in (("charged twice", "acct_demo", "payment_amount"), ("API timeout", "acct_demo", "incident_id"),
                                           ("login locked", "acct_locked", "account_locked"), ("export failed", "acct_basic", "export_eligible")):
            with self.subTest(message=message):
                run = investigate(message, account)
                self.assertIn(expected, {c["type"] for c in run["answer"]["claims"]})
                self.assertTrue(run["verification"]["passed"])

    def test_live_model_is_told_to_fix_an_undeclared_fact(self):
        bad = {"summary": "Your payment was usd 75.", "citations": ["ACCOUNT", "KB-101"], "action": "billing_review",
               "reason": "Duplicate invoice", "claims": []}
        good = {**bad, "summary": "A billing specialist should review INV-204."}
        planner = FakePlanner([("update_plan", PLAN), ("search_knowledge", {"query": "duplicate payment"}), ("lookup_account", {}),
                               ("verify_case", bad), ("verify_case", good), ("complete_case", good)])
        run = investigate("Charged twice", "acct_demo", "live", planner)
        self.assertIn("undeclared_claim", {f["code"] for f in run["trace"][3]["result"]["findings"]})
        self.assertEqual(run["answer"]["summary"], good["summary"])


if __name__ == "__main__":
    unittest.main()
