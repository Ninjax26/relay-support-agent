"""The hosted Flask routes share the API layer with the local server."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

try:
    import flask  # noqa: F401
except ImportError:  # CI installs requirements; plain stdlib runs skip this module.
    flask = None

from supportops.auth import Accounts
from supportops.jobs import JobRunner
from supportops.store import Store

ORIGIN = "https://relay.example"


@unittest.skipIf(flask is None, "Flask is not installed")
class FlaskAppTests(unittest.TestCase):
    def setUp(self):
        from app import create_app
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        store = Store(str(Path(directory.name) / "hosted.sqlite3"))
        self.runtime = SimpleNamespace(public_origin=ORIGIN, server_port=443, accounts=Accounts(store), store=store,
                                       google_login=None, jobs=JobRunner(store, workers=1, capacity=10),
                                       deliveries=None, request_worker=True)
        self.client = create_app(lambda: self.runtime).test_client()
        self.headers = {"Host": "relay.example", "Origin": ORIGIN}

    def post(self, path, payload):
        return self.client.post(path, data=json.dumps(payload), content_type="application/json", headers=self.headers)

    def test_assets_and_security_headers(self):
        page = self.client.get("/", headers=self.headers)
        self.assertEqual(page.status_code, 200)
        self.assertIn("frame-ancestors 'none'", page.headers["Content-Security-Policy"])
        self.assertEqual(self.client.get("/app.js", headers=self.headers).status_code, 200)

    def test_public_demo_recording(self):
        from scripts.check_publish import inspect
        self.assertIn(b'href="/relay-demo.gif"', self.client.get("/", headers=self.headers).data)
        response = self.client.get("/relay-demo.gif", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.mimetype, "image/gif")
        self.assertEqual(inspect("web/relay-demo.gif", response.data), [])
        self.assertTrue(inspect("web/relay-demo.gif", b"unreviewed"))
        self.assertEqual(self.client.get("/reports/private.json", headers=self.headers).status_code, 401)

    def test_interface_font_is_served_cached_and_pinned(self):
        from scripts.check_publish import inspect
        response = self.client.get("/fonts/schibsted-grotesk.woff2", headers=self.headers)
        self.assertEqual((response.status_code, response.content_type), (200, "font/woff2"))
        self.assertIn("max-age", response.headers["Cache-Control"])
        self.assertEqual(inspect("web/fonts/schibsted-grotesk.woff2", response.data), [])
        self.assertTrue(inspect("web/fonts/schibsted-grotesk.woff2", b"unreviewed"))
        self.assertIn("no-store", self.client.get("/styles.css", headers=self.headers).headers["Cache-Control"])

    def test_page_uses_versioned_files_that_can_be_cached(self):
        from supportops.api import STATIC
        page = self.client.get("/", headers=self.headers)
        self.assertIn("no-store", page.headers["Cache-Control"])
        html = page.get_data(as_text=True)
        for path in ("/app.js", "/styles.css", "/theme.js", "/js/render.js"):
            self.assertIn(f'"{STATIC}{path}"', html)
            response = self.client.get(STATIC + path, headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertIn("immutable", response.headers["Cache-Control"])
            self.assertEqual(response.data, self.client.get(path, headers=self.headers).data)
        self.assertNotIn("<!--modules-->", html)
        self.assertIn(STATIC + "/demo.js", self.client.get("/demo", headers=self.headers).get_data(as_text=True))
        self.assertEqual(self.client.get("/static/000000000000/app.js", headers=self.headers).status_code, 401)

    def test_link_preview_uses_absolute_addresses(self):
        from scripts.check_publish import inspect
        html = self.client.get("/", headers=self.headers).get_data(as_text=True)
        self.assertNotIn("{{origin}}", html)
        self.assertRegex(html, r'property="og:image" content="https://[^"/]+/relay-preview.png"')
        image = self.client.get("/relay-preview.png", headers=self.headers)
        self.assertEqual((image.status_code, image.mimetype), (200, "image/png"))
        self.assertEqual(inspect("web/relay-preview.png", image.data), [])
        self.assertTrue(inspect("web/relay-preview.png", b"unreviewed"))
        self.assertEqual(self.client.get("/robots.txt", headers=self.headers).status_code, 200)

    def test_host_origin_and_auth_checks(self):
        self.assertEqual(self.client.get("/", headers={"Host": "evil.example"}).status_code, 400)
        self.assertEqual(self.client.get("/api/runs", headers=self.headers).status_code, 401)
        self.assertEqual(self.client.get("/no/such/path", headers=self.headers).status_code, 401)
        foreign = self.client.post("/api/runs", data="{}", content_type="application/json",
                                   headers={"Host": "relay.example", "Origin": "https://evil.example"})
        self.assertEqual(foreign.status_code, 403)

    def test_sign_in_submit_process_and_decide(self):
        signed = self.post("/api/session/register", {"username": "alice", "password": "correct horse battery"})
        self.assertEqual(signed.status_code, 200)
        self.assertIn("HttpOnly", signed.headers["Set-Cookie"])
        queued = self.post("/api/runs", {"message": "API timeout errors", "account_id": "acct_demo", "mode": "demo"})
        self.assertEqual(queued.status_code, 202)
        run_id = queued.get_json()["id"]
        processed = self.post(f"/api/runs/{run_id}/process", {})
        self.assertEqual(processed.get_json()["status"], "awaiting_approval")
        self.assertEqual(self.client.get(f"/api/runs/{run_id}/events", headers=self.headers).status_code, 404)
        decided = self.post(f"/api/runs/{run_id}/decision", {"decision": "approve"})
        self.assertEqual(decided.get_json()["status"], "approved")
        stats = self.client.get("/api/stats", headers=self.headers).get_json()
        self.assertEqual((stats["total"], stats["by_status"]), (1, {"approved": 1}))
        item = self.client.get("/api/runs", headers=self.headers).get_json()["items"][0]
        self.assertEqual((item["account_id"], item["action"], item["risk"]), ("acct_demo", "engineering_escalation", False))
        self.assertEqual(self.client.get("/api/runs/bad.id", headers=self.headers).status_code, 404)

    def test_oversized_body_is_rejected(self):
        response = self.client.post("/api/runs", data="x" * 20_001, content_type="application/json", headers=self.headers)
        self.assertEqual(response.status_code, 413)


if __name__ == "__main__":
    unittest.main()
