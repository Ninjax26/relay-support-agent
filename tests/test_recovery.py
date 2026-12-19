"""Hosted recovery contracts, also run against a disposable PostgreSQL schema in CI."""
import os
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from supportops.connectors.deliveries import DeliveryRunner
from supportops.jobs import JobRunner
from supportops.recovery import DAILY_INTERVAL, ISSUER, MAX_LAG, WORKFLOW, recover, recovery_status
from supportops.store import Store
from supportops.connectors.ticket_sandbox import HostedSandboxConnector

REQUEST = {"account_id": "acct_demo", "mode": "demo", "message": "Étiquette Straße API timeout"}


def runtime(store):
    return SimpleNamespace(store=store, jobs=JobRunner(store),
                           deliveries=DeliveryRunner(store, HostedSandboxConnector(store)))


class RecoveryContract:
    def test_worker_finishes_after_client_disconnect_and_recovers_lost_ack(self):
        server = runtime(self.store)
        run = server.jobs.submit(REQUEST, "disconnected", user_id="alice")["id"]
        # A separate invocation has no browser session and no in-memory job state.
        worker = runtime(self.store)
        recover(worker)
        self.assertEqual(self.store.get(run)["status"], "awaiting_approval")
        connector = worker.deliveries.connector
        self.assertEqual(connector.sandbox.count(), 0)
        self.store.decide(run, "approve", connector.destination)
        job = self.store.claim_delivery("crashed", connector.destination, lease_seconds=-1)
        receipt = connector.send(job["payload"], job["idempotency_key"])
        recover(worker)
        recover(worker)
        delivery = self.store.get(run)["ticket_delivery"]
        self.assertEqual((delivery["external_id"], delivery["attempts"]), (receipt, 2))
        self.assertEqual(connector.sandbox.count(), 1)

    def test_scheduled_retry_respects_backoff(self):
        worker = runtime(self.store)
        run = self.store.enqueue(REQUEST, "pending", user_id="alice")["id"]
        recover(worker)
        destination = worker.deliveries.connector.destination
        self.store.decide(run, "approve", destination)
        job = self.store.claim_delivery("first", destination)
        self.store.finish_delivery(job["ticket_id"], "first", error_code="busy", retryable=True, retry_after=60)
        recover(worker)
        pending = self.store.get(run)["ticket_delivery"]
        self.assertEqual((pending["state"], pending["attempts"]), ("pending", 1))
        with patch("supportops.storage.reviews.time.time", return_value=pending["next_attempt"] + 1):
            recover(worker)
        sent = self.store.get(run)["ticket_delivery"]
        self.assertEqual((sent["state"], sent["attempts"]), ("delivered", 2))

    def test_daily_notice_grace_period_and_worker_interval(self):
        server = runtime(self.store)
        self.assertFalse(recover(server, expected_interval=DAILY_INTERVAL))
        for interval, expected in [(DAILY_INTERVAL, False), (DAILY_INTERVAL + MAX_LAG - 1, False),
                                   (DAILY_INTERVAL + MAX_LAG, True)]:
            last = recovery_status(self.store)["last_success"]
            with patch("supportops.recovery.time.time", return_value=last + interval):
                status = recovery_status(self.store)
                self.assertTrue(status["healthy"])
                self.assertEqual(status["daily_gap_overdue"], expected)
                self.assertFalse(status["backlog_delayed"])
                self.assertEqual(recover(server, expected_interval=DAILY_INTERVAL), expected)
        last = recovery_status(self.store)["last_success"]
        with patch("supportops.recovery.time.time", return_value=last + MAX_LAG):
            self.assertTrue(recover(server))

    def test_heartbeat_ages_and_recovery_after_delay(self):
        server = runtime(self.store)
        self.assertTrue(recovery_status(self.store)["healthy"])
        run = server.jobs.submit(REQUEST, "test", user_id="alice")["id"]
        self.assertFalse(recover(server))
        self.store.decide(run, "approve", server.deliveries.connector.destination)
        server.jobs.submit(REQUEST, "second", user_id="alice")
        last = recovery_status(self.store)["last_success"]
        with patch("supportops.recovery.time.time", return_value=last + MAX_LAG + 5):
            late = recovery_status(self.store)
            self.assertTrue(late["healthy"])
            self.assertEqual(late["mode"], "best_effort")
            self.assertGreaterEqual(late["oldest_queued_seconds"], MAX_LAG)
            self.assertGreaterEqual(late["delivery_lag_seconds"], MAX_LAG)
            self.assertTrue(late["backlog_delayed"])
            self.assertTrue(recover(server, expected_interval=DAILY_INTERVAL))
            fresh = recovery_status(self.store)
            self.assertTrue(fresh["healthy"])
            self.assertEqual(fresh["max_completed_gap_seconds_48h"], MAX_LAG + 5)
            self.assertEqual((fresh["delivery_lag_seconds"], fresh["oldest_queued_seconds"]), (0, 0))
            self.assertEqual(server.deliveries.connector.sandbox.count(), 1)

    def test_failed_pass_cannot_advance_heartbeat(self):
        server = runtime(self.store)
        with patch.object(server.deliveries, "run_one", side_effect=RuntimeError("unavailable")):
            with self.assertRaises(RuntimeError):
                recover(server)
        self.assertIsNone(recovery_status(self.store)["last_success"])
        self.assertFalse(recovery_status(self.store)["healthy"])
        recover(server)
        self.assertTrue(recovery_status(self.store)["healthy"])

    def test_cursor_unicode_and_workspace_isolation(self):
        for user in ("alice", "bob"):
            for key in ("first", "second"):
                self.store.enqueue(REQUEST, key, user_id=user)
        first = self.store.page(1, user_id="alice", query="E\u0301TIQUETTE")
        self.assertTrue(first["next_cursor"])
        second = self.store.page(1, before=first["next_cursor"], user_id="alice", query="étiquette")
        self.assertIsNone(second["next_cursor"])
        self.assertNotEqual(first["items"][0]["id"], second["items"][0]["id"])
        self.assertEqual(len(self.store.page(user_id="bob", query="STRASSE")["items"]), 2)
        with self.assertRaises(KeyError):
            self.store.page(before=first["next_cursor"], user_id="bob")
        run = self.store.enqueue({**REQUEST, "invoice_snapshot": {"invoice": "in_AbC"}}, "invoice", user_id="alice")
        self.assertEqual(self.store.page(user_id="alice", query="IN_ABC")["items"][0]["id"], run["id"])
        self.assertFalse(self.store.page(user_id="bob", query="IN_ABC")["items"])

    def test_one_claim_and_no_silent_replay_after_expiry(self):
        run = self.store.enqueue(REQUEST, "pending", user_id="alice")
        with ThreadPoolExecutor(max_workers=4) as pool:
            claims = list(pool.map(self.store.claim, ["one", "two", "three", "four"]))
        self.assertEqual([r["id"] for r in claims if r], [run["id"]])
        with self.store.connect() as db:
            db.execute("UPDATE jobs SET lease_until=0 WHERE run_id=?", (run["id"],))
        recover(runtime(self.store))
        self.assertEqual(self.store.get(run["id"])["status"], "interrupted")


class SQLiteRecovery(RecoveryContract, unittest.TestCase):
    def test_health_returns_only_a_non_cached_signal(self):
        try:
            from app import create_app
        except ImportError:
            self.skipTest("Hosted dependencies are not installed")
        server = runtime(self.store)
        client = create_app(lambda: server).test_client()
        url = "/api/recovery/health"
        self.assertEqual(client.get(url).status_code, 200)
        with patch.object(server.deliveries, "run_one", side_effect=RuntimeError("unavailable")):
            with self.assertRaises(RuntimeError):
                recover(server)
        self.assertEqual(client.get(url).status_code, 503)
        recover(server)
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), {"status": "ok", "mode": "best_effort", "healthy": True})
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        with patch("supportops.recovery.time.time", return_value=int(time.time()) + MAX_LAG):
            self.assertEqual(client.get(url).status_code, 200)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / "qa.sqlite3")


@unittest.skipUnless(os.getenv("RELAY_TEST_DATABASE_URL"), "Requires disposable PostgreSQL")
class PostgresRecovery(RecoveryContract, unittest.TestCase):
    def setUp(self):
        import psycopg
        from psycopg.conninfo import make_conninfo
        url = os.environ["RELAY_TEST_DATABASE_URL"]
        schema = "relay_test_" + uuid.uuid4().hex
        connection = psycopg.connect(url, autocommit=True)
        self.addCleanup(connection.close)
        connection.execute(f"CREATE SCHEMA {schema}")
        self.addCleanup(connection.execute, f"DROP SCHEMA {schema} CASCADE")
        self.dsn = make_conninfo(url, options=f"-c search_path={schema}")
        self.store = Store(database_url=self.dsn)
        self.addCleanup(self.store.postgres.pool.close)

    def test_independent_worker_restarts_without_browser(self):
        def worker(flag, expected=0):
            result = subprocess.run(
                [sys.executable, "scripts/recovery_worker.py", flag],
                cwd=Path(__file__).resolve().parents[1],
                env={"DATABASE_URL": self.dsn, "RELAY_PUBLIC_ORIGIN": "https://example.test"},
                capture_output=True, text=True, timeout=20,
            )
            self.assertEqual(result.returncode, expected, result.stderr)

        worker("--check")
        run = self.store.enqueue(REQUEST, "isolated", user_id="alice")["id"]
        worker("--once")
        self.assertEqual(self.store.get(run)["status"], "awaiting_approval")
        connector = HostedSandboxConnector(self.store)
        self.assertEqual(connector.sandbox.count(), 0)
        self.store.decide(run, "approve", connector.destination)
        worker("--once")
        worker("--once")
        worker("--check")
        self.assertEqual(self.store.get(run)["ticket_delivery"]["state"], "delivered")
        self.assertEqual(connector.sandbox.count(), 1)


@unittest.skipUnless(os.getenv("RELAY_PREVIOUS_SOURCE"), "Requires pinned prior checkout")
class UpgradeTests(unittest.TestCase):
    def test_reopen_old_database_and_replay_import(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "previous.sqlite3"
            code = """
import sys
from supportops.store import Store
store = Store(sys.argv[1])
request = {"message": "Invoice enquiry", "account_id": "acct_demo", "mode": "demo",
           "zendesk": {"ticket_id": "17", "subdomain": "example"}}
print(store.enqueue(request, "import", user_id="alice")["id"])
"""
            run = subprocess.check_output([sys.executable, "-c", code, str(path)], text=True,
                                          cwd=os.environ["RELAY_PREVIOUS_SOURCE"], env={}).strip()
            client = {"account_id": None, "mode": None, "use_policies": False, "zendesk_ticket": "17"}
            for _ in range(2):
                store = Store(path)
                self.assertEqual(store.request_receipt("import", client, "alice")["id"], run)
                with self.assertRaises(ValueError):
                    store.request_receipt("import", {**client, "zendesk_ticket": "18"}, "alice")
                self.assertEqual(store.stats("alice")["total"], 1)
                self.assertFalse(store.page(user_id="bob")["items"])


class WakeTests(unittest.TestCase):
    def test_signed_workflow_only_and_manual_checks_use_isolated_storage(self):
        try:
            import jwt
            from cryptography.hazmat.primitives.asymmetric import rsa
            from app import create_app
        except ImportError:
            self.skipTest("Hosted dependencies are not installed")
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        origin = "https://example.test"
        now = int(time.time())
        claims = dict(iss=ISSUER, aud=origin + "/api/recovery", iat=now, nbf=now, exp=now+60,
                      repository_id="123", workflow_ref=WORKFLOW, event_name="schedule")
        client = create_app(lambda: None).test_client()

        def post(**changes):
            token = jwt.encode({**claims, **changes}, key, algorithm="RS256", headers={"kid": "test"})
            return client.post("/api/recovery", headers={"Authorization": "Bearer " + token}).status_code

        with patch.dict(os.environ, RELAY_PUBLIC_ORIGIN=origin, RELAY_RECOVERY_REPOSITORY_ID="123"), \
                patch("supportops.recovery.signing_keys") as keys, patch("app.recover") as worker:
            keys.return_value.get_signing_key_from_jwt.return_value.key = key.public_key()
            self.assertEqual(client.post("/api/recovery").status_code, 401)
            for changes in ({"repository_id": "456"}, {"workflow_ref": "other"}, {"aud": "elsewhere"},
                            {"event_name": "push"}, {"exp": now-1}):
                self.assertEqual(post(**changes), 401)
            self.assertEqual(post(event_name="workflow_dispatch"), 200)
            worker.assert_not_called()
            self.assertEqual(post(), 200)
            worker.assert_called_once()
            self.assertEqual(worker.call_args.kwargs["expected_interval"], DAILY_INTERVAL)
