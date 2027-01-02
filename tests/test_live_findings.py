"""Regressions for problems found in the December live runs and the guest demo."""
import io
import json
import os
import tempfile
import time
import unittest
import urllib.error
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from supportops.agent import GeminiPlanner, investigate, model_view
from supportops.auth import Accounts
from supportops.connectors.deliveries import DeliveryRunner
from supportops.connectors.ticket_sandbox import HostedSandboxConnector
from supportops.jobs import JobRunner
from supportops.recovery import recover
from supportops.store import Store
from supportops.tools import ToolError, Tools
from supportops.verification import check_reply


class DemoRoutingTests(unittest.TestCase):
    def test_topics_match_whole_words(self):
        cases = [
            ("I paid with my Capital One card and the invoice total looks wrong.", "billing_review"),
            ("Please send a rapid reply, my password reset email never came.", "identity_review"),
            ("My therapist account shows a wrong name", "support_review"),
            ("Can I get an API key?", "support_review"),
            ("How do I add a teammate to my workspace?", "support_review"),
            ("I was not charged twice, I just want to change my billing email.", "support_review"),
            ("My export timed out", "support_review"),
            ("The login page times out", "identity_review"),
            ("I can't log in", "identity_review"),
            ("I was not refunded for the second payment", "billing_review"),
            ("The API keeps failing", "engineering_escalation"),
            ("API calls are slow", "engineering_escalation"),
            ("Requests return 503", "engineering_escalation"),
        ]
        for message, action in cases:
            with self.subTest(message=message):
                run = investigate(message, "acct_demo")
                self.assertEqual(run["answer"]["action"], action)
                if action != "engineering_escalation":
                    self.assertNotIn("INC-042", run["answer"]["summary"])

    def test_denied_duplicate_is_not_reported_as_one(self):
        summary = investigate("I was not charged twice, I just want to change my billing email.", "acct_demo")["answer"]["summary"]
        self.assertNotIn("INV-204", summary)


    def test_billing_replies_answer_the_question_that_was_asked(self):
        def reply(message, account="acct_demo"):
            return investigate(message, account)["answer"]["summary"]
        self.assertIn("verify the duplicate charge", reply("I was charged twice"))
        self.assertIn("verify the duplicate charge", reply("I want a refund"))
        wrong = reply("The invoice total looks wrong")
        self.assertIn("which amount you expected", wrong)
        self.assertNotIn("duplicate", wrong)
        self.assertIn("one settled USD 19 payment against INV-301", reply("My invoice says $19 but I expected a discount", "acct_basic"))
        self.assertIn("could not find a settled payment", reply("Why was I charged?", "acct_locked"))
        for message in ("Where can I download my invoice as a PDF?", "I need to update my credit card", "I want to change my plan to Business"):
            self.assertIn("could not find a playbook", reply(message))
        self.assertIn("Settings > Billing", reply("How do I cancel?"))
        self.assertNotIn("INV-204", reply("How do I cancel?"))
        self.assertIn("could not tell what you need", reply("hello"))

    def test_open_questions_do_not_repeat_the_reply(self):
        for message in ("My export failed", "The dashboard chart is strange", "The invoice total looks wrong", "I cannot login", "hello"):
            run = investigate(message, "acct_demo")
            self.assertTrue(run["plan"]["missing_information"], message)
            for item in run["plan"]["missing_information"]:
                self.assertNotIn(item, run["answer"]["summary"])


class InvoiceCaseWithAnotherQuestionTests(unittest.TestCase):
    """A question that is not about money, asked on an invoice that was paid twice, used to have no passing answer."""
    ISSUE = "check if my account is still active."

    def invoice(self, outcome):
        counts = {"duplicate": 2, "single": 1}[outcome]
        return {"id": "ACCOUNT", "name": "Invoice A", "source": "stripe_sandbox", "invoice": "in_TEST1", "invoice_amount": "49.00",
                "invoice_amount_minor": 4900, "invoice_overpaid": "0.00", "invoice_overpaid_minor": 0, "currency": "USD",
                "billing_outcome": outcome,
                "payments": [{"invoice": "in_TEST1", "payment_id": str(i), "amount": "49.00", "amount_minor": 4900,
                              "requested_minor": 4900, "currency": "USD", "state": "settled"} for i in range(counts)]}

    def verify(self, issue, outcome, action, refs, text="I cannot see whether your account is active. Could you share the name on it?"):
        tools = Tools("workspace_invoice", issue=issue, invoice_snapshot=self.invoice(outcome), require_claims=True)
        tools.call("update_plan", {"objective": "x", "steps": ["a"], "missing_information": []})
        tools.call("lookup_account", {})
        for ref in ("KB-101", "KB-103", "KB-106"):
            tools.search(ref)
        return tools.call("verify_case", {"summary": text, "citations": refs, "action": action, "reason": "A person should look.", "claims": []})

    def test_the_topic_decides_the_route(self):
        self.assertTrue(self.verify(self.ISSUE, "duplicate", "support_review", ["KB-106"])["passed"])
        self.assertTrue(self.verify("I cannot log in", "duplicate", "identity_review", ["ACCOUNT", "KB-103"])["passed"])
        self.assertFalse(self.verify(self.ISSUE, "single", "billing_review", ["ACCOUNT", "KB-101"])["passed"])

    def test_payment_questions_still_follow_the_invoice(self):
        issue = "I was charged twice"
        self.assertFalse(self.verify(issue, "duplicate", "support_review", ["ACCOUNT", "KB-101"])["passed"])
        self.assertTrue(self.verify(issue, "duplicate", "billing_review", ["ACCOUNT", "KB-101"])["passed"])
        self.assertFalse(self.verify(issue, "single", "billing_review", ["ACCOUNT", "KB-101"])["passed"])

    def test_payment_wording_keeps_the_payment_rules(self):
        for issue in ("I was overcharged", "my account is unpaid", "You undercharged me", "There is a surcharge", "I was rebilled",
                      "Please reimburse me", "The fee is wrong", "autopay is broken", "I saw a chargeback", "an overpayment"):
            with self.subTest(issue=issue):
                self.assertFalse(self.verify(issue, "duplicate", "support_review", ["KB-106"])["passed"])
        for issue in (self.ISSUE, "I lost my phone charger", "I was discharged from the team", "I cannot log in", "My export failed"):
            with self.subTest(issue=issue):
                self.assertTrue(self.verify(issue, "duplicate", "support_review", ["KB-106"])["passed"])

    def test_scripted_agent_routes_by_topic_on_an_invoice_case(self):
        for issue, outcome, action, cited in (
                ("I cannot log in", "duplicate", "identity_review", "KB-103"),
                ("My export failed", "duplicate", "support_review", "KB-104"),
                ("The API returns 503 errors", "duplicate", "engineering_escalation", "KB-102"),
                ("I was overcharged", "duplicate", "billing_review", "KB-101"),
                ("I was overcharged", "single", "support_review", "KB-101"),
                ("The API returned 503 while I was paying my invoice", "duplicate", "billing_review", "KB-101")):
            with self.subTest(issue=issue, outcome=outcome):
                run = investigate(issue, "workspace_invoice", invoice_snapshot=self.invoice(outcome))
                self.assertTrue(run["verification"]["passed"])
                self.assertEqual(run["answer"]["action"], action)
                self.assertIn(cited, run["answer"]["citations"])

    def test_scripted_agent_says_what_the_invoice_cannot_show(self):
        run = investigate(self.ISSUE, "workspace_invoice", invoice_snapshot=self.invoice("duplicate"))
        self.assertEqual(run["answer"]["action"], "support_review")
        self.assertIn("only includes an invoice record", run["answer"]["summary"])


class OpenQuestionTests(unittest.TestCase):
    def test_saying_a_fact_is_unknown_is_not_claiming_it(self):
        def passed(text):
            tools = Tools("acct_demo", require_claims=True)
            tools.call("update_plan", {"objective": "x", "steps": ["a"], "missing_information": []})
            tools.call("lookup_account", {})
            tools.search("KB-103")
            return tools.call("verify_case", {"summary": text, "citations": ["ACCOUNT", "KB-103"], "action": "identity_review", "reason": "Review.", "claims": []})["passed"]
        self.assertTrue(passed("I cannot see whether your account is locked. Please share the error."))
        self.assertTrue(passed("I cannot tell if your plan is Pro. Please share the error."))
        self.assertFalse(passed("Your account is locked."))
        self.assertFalse(passed("I checked, and the account is locked."))
        self.assertFalse(passed("Your plan is Basic."))
        for text in ("If you are on the Business plan, exports are included.", "If your account is on the Basic plan, exports are not included.",
                     "I cannot see whether the workspace is on the Basic plan."):
            self.assertTrue(passed(text + " Please share the error."), text)
        for text in ("You are on the Basic plan.", "If that fails, you are on the Basic plan.",
                     "If you need more help, your account is locked."):
            self.assertFalse(passed(text + " Please share the error."), text)


class LoopFeedbackTests(unittest.TestCase):
    def test_a_refused_submission_names_the_problems(self):
        tools = Tools("acct_demo", require_claims=True)
        tools.call("update_plan", {"objective": "x", "steps": ["a"], "missing_information": []})
        tools.search("KB-106")
        draft = {"summary": "We have raised this with engineering.", "citations": ["KB-106"], "action": "support_review", "reason": "Unclear.", "claims": []}
        with self.assertRaisesRegex(ToolError, "Describe review as a proposal"):
            tools.call("complete_case", draft)
        self.assertFalse(tools.verification["passed"])
        good = {**draft, "summary": "Could you share the steps and any error message?"}
        self.assertEqual(tools.call("complete_case", good), good)
        self.assertTrue(tools.verification["passed"])

    def test_repeated_text_is_not_sent_back_to_the_model(self):
        tools = Tools("acct_demo")
        first = tools.search("KB-104")
        trace = [{"tool": "search_knowledge", "ok": True, "result": first}]
        self.assertIn("text", model_view("search_knowledge", first, [], 9)[0])
        again = model_view("search_knowledge", tools.search("KB-104"), trace, 8)
        self.assertNotIn("text", again[0])
        self.assertEqual(again[0]["id"], "KB-104")
        result = {"passed": False, "issues": ["Cite it."], "checks": ["a"], "findings": [{}], "limitation": "long"}
        self.assertEqual(model_view("verify_case", result, [], 7), {"passed": False, "issues": ["Cite it."], "steps_left": 7})


class SavedRunTests(unittest.TestCase):
    def test_recordings_are_real_model_runs_and_label_the_weak_one(self):
        runs = json.loads((Path(__file__).resolve().parent.parent / "web/saved-runs.json").read_text())
        self.assertEqual(len(runs), 4)
        for run in runs:
            self.assertEqual((run["status"], run["mode"], run["model"]), ("saved", "live", "gemini-3.1-flash-lite"))
            self.assertTrue(set(run["answer"]["citations"]) <= {doc["id"] for doc in run["evidence"]})
            weak = run["saved"]["title"] == "A weak answer"
            self.assertEqual(bool(check_reply(run["answer"])), weak, run["id"])


class PlaybookLookupTests(unittest.TestCase):
    def test_playbooks_can_be_requested_by_id(self):
        tools = Tools("acct_demo")
        for query in ("KB-104", "kb 104", "KB-104 export policy"):
            self.assertEqual(tools.search(query)[0]["id"], "KB-104", query)
        self.assertEqual([d["id"] for d in tools.search("KB-103 and KB-101")][:2], ["KB-103", "KB-101"])
        self.assertEqual([d["id"] for d in tools.search("KB-1045")], ["KB-106"])


class FallbackModelTests(unittest.TestCase):
    ENV = {"GEMINI_API_KEY": "fixture", "GEMINI_MODEL": "main", "GEMINI_FALLBACK_MODEL": "backup"}

    def run_with(self, replies, calls=1):
        payload = {"choices": [{"message": {"tool_calls": [{"id": "c", "function": {"name": "lookup_account", "arguments": "{}"}}]}}]}
        effects = [io.BytesIO(json.dumps(payload).encode()) if r == 200 else TimeoutError() if r == "timeout"
                   else urllib.error.HTTPError("https://example.invalid", r, "x", {}, io.BytesIO()) for r in replies]
        with patch.dict(os.environ, self.ENV, clear=True), patch("time.sleep"), \
                patch("urllib.request.urlopen", side_effect=effects) as send:
            planner, error = GeminiPlanner(), None
            try:
                for _ in range(calls):
                    planner.respond([{"role": "user", "content": "help"}])
            except RuntimeError as exc:
                error = str(exc)
        return [json.loads(c.args[0].data)["model"] for c in send.call_args_list], error

    def test_missing_fallback_returns_to_the_primary(self):
        self.assertEqual(self.run_with(["timeout", 404, 200]), (["main", "backup", "main"], None))

    def test_missing_fallback_is_tried_once_per_case(self):
        models, error = self.run_with([503, 404, 200, 503, 200], calls=2)
        self.assertEqual((models, error), (["main", "backup", "main", "main", "main"], None))

    def test_errors_name_the_right_setting(self):
        models, error = self.run_with([404, 404])
        self.assertEqual(models, ["main", "backup"])
        self.assertIn("Set GEMINI_MODEL", error)
        self.assertIn("fallback model backup is unavailable too", error)

    def test_working_fallback_failure_is_not_looped(self):
        models, error = self.run_with(["timeout", "timeout"])
        self.assertEqual(models, ["main", "backup"])
        self.assertIn("did not respond", error)


class ReplyWordingTests(unittest.TestCase):
    def codes(self, summary, refs=("KB-106",), action="support_review", reason="Needs review."):
        tools = Tools("acct_demo", require_claims=True)
        tools.call("update_plan", {"objective": "x", "steps": ["a"], "missing_information": []})
        for ref in ("KB-101", "KB-103", "KB-106"):
            tools.search(ref)
        tools.call("lookup_account", {})
        result = tools.call("verify_case", {"summary": summary, "citations": list(refs), "action": action, "reason": reason, "claims": []})
        return {finding["code"] for finding in result["findings"]}

    def test_drafts_that_do_not_talk_to_the_customer_fail(self):
        for text in ("Requesting additional details about the symbol on the dashboard.",
                     "Directing the customer to the cancellation option.",
                     "I will suggest the reset page and ask the user to share the error message."):
            with self.subTest(text=text):
                self.assertIn("not_customer_facing", self.codes(text))

    def test_unclear_issue_needs_a_question(self):
        self.assertIn("missing_question", self.codes("The cause is not established."))
        self.assertEqual(self.codes("Could you share the steps and any error message?"), set())
        self.assertEqual(self.codes("I can't confirm our hours. Please contact the team directly."), set())

    def test_invented_handoffs_fail(self):
        for text in ("I am referring this to our support team.", "We have raised this with engineering.",
                     "Your case is now with our billing team.", "This issue is being routed for engineering review.",
                     "I've requested more details.", "I have initiated this review."):
            with self.subTest(text=text):
                self.assertIn("action_policy", self.codes(text + " Please share the time."))

    def test_proposals_and_internal_reasons_still_pass(self):
        self.assertEqual(self.codes("I propose a billing review. Please confirm the invoice number.", ("KB-101", "ACCOUNT"),
                                    "billing_review", "I have requested the invoice number from the customer."), set())


class GuestRetention:
    """Shared by SQLite and PostgreSQL."""
    def workspace(self):
        accounts = Accounts(self.store)
        connector = HostedSandboxConnector(self.store)
        runtime = SimpleNamespace(accounts=accounts, store=self.store, jobs=JobRunner(self.store),
                                  deliveries=DeliveryRunner(self.store, connector))
        return accounts, runtime

    def case(self, user_id, runtime, key):
        run = self.store.enqueue({"account_id": "acct_demo", "mode": "demo", "message": "API timeout errors"}, key, user_id=user_id)["id"]
        self.assertTrue(runtime.jobs.run_one())
        self.store.decide(run, "approve", runtime.deliveries.connector.destination)
        self.assertTrue(runtime.deliveries.run_one())
        return run

    def rows(self, table):
        with self.store.connect() as db:
            return db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def test_expired_guests_are_deleted_and_others_kept(self):
        accounts, runtime = self.workspace()
        guest = accounts.identify(accounts.start_guest())["id"]
        self.case(guest, runtime, "guest")
        self.store.add_policy(guest, "Private", "Guest policy text.")
        owner = accounts.identify(accounts.authenticate("alice", "a long enough password", register=True))["id"]
        kept = self.case(owner, runtime, "alice")
        self.assertEqual(accounts.purge_expired_guests(), 0)
        with patch("supportops.auth.time.time", return_value=time.time() + 86401):
            recover(runtime)
        self.assertEqual({t: self.rows(t) for t in ("users", "runs", "run_owners", "jobs", "tickets", "ticket_deliveries", "sandbox_tickets", "workspace_policies")},
                         {"users": 1, "runs": 1, "run_owners": 1, "jobs": 1, "tickets": 1, "ticket_deliveries": 1, "sandbox_tickets": 1, "workspace_policies": 0})
        self.assertEqual(self.store.get(kept)["status"], "approved")
        self.assertEqual(self.rows("usage_windows"), 2)  # shared daily limits still count deleted guests

    def test_ending_a_session_deletes_it_when_the_next_guest_arrives(self):
        accounts, runtime = self.workspace()
        token = accounts.start_guest()
        self.case(accounts.identify(token)["id"], runtime, "guest")
        accounts.logout(token)
        accounts.start_guest()
        self.assertEqual((self.rows("runs"), self.rows("users")), (0, 1))

    def test_google_display_name_does_not_set_guest_role(self):
        accounts, _ = self.workspace()
        token = accounts.sign_in_with_google("synthetic-subject", "guest-Jules")
        user = accounts.identify(token)
        self.assertFalse(user["guest"])
        self.assertEqual(user["username"], "guest-Jules")
        accounts.logout(token)
        self.assertEqual(accounts.purge_expired_guests(), 0)
        self.assertEqual(accounts.identify(accounts.sign_in_with_google("synthetic-subject", "Jules"))["id"], user["id"])

    def test_busy_guest_does_not_consume_cleanup_limit(self):
        accounts, _ = self.workspace()
        tokens = [accounts.start_guest() for _ in range(2)]
        users = [accounts.identify(t)["id"] for t in tokens]
        busy = min(users)
        self.store.enqueue({"account_id": "acct_demo", "mode": "demo", "message": "Help"}, "busy", user_id=busy)
        self.store.claim("worker")
        for token in tokens:
            accounts.logout(token)
        self.assertEqual(accounts.purge_expired_guests(limit=1), 1)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT id FROM users").fetchall(), [(busy,)])
        self.assertEqual(self.rows("runs"), 1)

    def test_running_work_is_left_for_the_next_pass(self):
        accounts, runtime = self.workspace()
        token = accounts.start_guest()
        user = accounts.identify(token)["id"]
        self.store.enqueue({"account_id": "acct_demo", "mode": "demo", "message": "Help"}, "busy", user_id=user)
        self.store.claim("worker")
        accounts.logout(token)
        self.assertEqual(accounts.purge_expired_guests(), 0)
        self.assertEqual(self.rows("runs"), 1)

    def test_failed_cleanup_does_not_block_visitors(self):
        accounts, _ = self.workspace()
        with patch.object(accounts, "purge_expired_guests", side_effect=RuntimeError("boom")):
            self.assertTrue(accounts.identify(accounts.start_guest())["guest"])


class SQLiteGuestRetention(GuestRetention, unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(str(Path(folder.name) / "guests.sqlite3"))


@unittest.skipUnless(os.getenv("RELAY_TEST_DATABASE_URL"), "Requires disposable PostgreSQL")
class PostgresGuestRetention(GuestRetention, unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        url = os.environ["RELAY_TEST_DATABASE_URL"]
        schema = "relay_test_" + uuid.uuid4().hex
        connection = psycopg.connect(url, autocommit=True)
        self.addCleanup(connection.close)
        connection.execute(f"CREATE SCHEMA {schema}")
        self.addCleanup(connection.execute, f"DROP SCHEMA {schema} CASCADE")
        self.store = Store(database_url=make_conninfo(url, options=f"-c search_path={schema}"))
        self.addCleanup(self.store.postgres.pool.close)


if __name__ == "__main__":
    unittest.main()
