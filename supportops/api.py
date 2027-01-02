"""Framework-neutral Relay HTTP API.

Routes are declared once in ROUTES with Flask-style rules. The hosted Flask app
registers them as native URL rules; the local stdlib server matches them with
`match()`. Both adapters build a `Request`, call `RelayAPI.handle`, and write
the returned `Response`, so security checks and status codes stay identical.
"""
import hashlib
import json
import os
import re
import time
import uuid
from dataclasses import dataclass, field
from http.cookies import SimpleCookie, CookieError
from pathlib import Path
from urllib.parse import urlparse, parse_qs
from .connectors import pilot
from .agent import provider_config
from .auth import Throttled
from .google_login import CALLBACK_PATH, GoogleLoginError
from .retrieval import configured_mode
from .store import QueueFull
from .storage.reviews import ReviewConflict
from .connectors.stripe_sandbox import configured_invoices

WEB = Path(__file__).resolve().parent.parent / "web"
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
}
ASSETS = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/demo.js": ("demo.js", "text/javascript; charset=utf-8"),
    "/google-sign-in.png": ("google-sign-in.png", "image/png"),
    "/relay-demo.gif": ("relay-demo.gif", "image/gif"),
    "/relay-preview.png": ("relay-preview.png", "image/png"),
    "/saved-runs.json": ("saved-runs.json", "application/json; charset=utf-8"),
    "/robots.txt": ("robots.txt", "text/plain; charset=utf-8"),
    "/favicon.svg": ("favicon.svg", "image/svg+xml"),
    "/fonts/schibsted-grotesk.woff2": ("fonts/schibsted-grotesk.woff2", "font/woff2"),
    "/fonts/OFL.txt": ("fonts/OFL.txt", "text/plain; charset=utf-8"),
    "/theme.js": ("theme.js", "text/javascript; charset=utf-8"),
    **{f"/js/{path.name}": (f"js/{path.name}", "text/javascript; charset=utf-8")
       for path in sorted((WEB / "js").glob("*.js"))},
}
# Scripts, styles and saved runs are also served under a path that changes with their content, so
# browsers and the CDN can keep them. Relative module imports stay inside the same version.
# The version is read at startup: restart the server after editing files in web/.
VERSIONED = {path: asset for path, asset in ASSETS.items() if path.endswith((".js", ".css", ".json"))}
WEB_VERSION = hashlib.sha256(b"".join(path.encode() + (WEB / file).read_bytes()
                                      for path, (file, _) in sorted(VERSIONED.items()))).hexdigest()[:12]
STATIC = f"/static/{WEB_VERSION}"
ASSETS.update({STATIC + path: asset for path, asset in VERSIONED.items()})
IMMUTABLE = "public, max-age=31536000, s-maxage=31536000, immutable"
CACHED_TYPES = {"font/woff2": 604800, "image/gif": 86400, "image/png": 86400, "image/svg+xml": 86400}


def versioned_page(page, origin=""):
    """Point an HTML page at the versioned files, and fetch every module up front instead of one by one."""
    for path in VERSIONED:
        page = page.replace(f'src="{path}"', f'src="{STATIC}{path}"').replace(f'href="{path}"', f'href="{STATIC}{path}"')
    preloads = "".join(f'<link rel="modulepreload" href="{STATIC}{path}">' for path in VERSIONED if path.startswith("/js/"))
    return page.replace("<!--modules-->", preloads).replace("{{origin}}", origin)


# (method, rule, handler, public). Public routes run before the sign-in gate.
ROUTES = [
    *[("GET", path, "asset", True) for path in ASSETS],
    ("GET", "/demo", "demo_page", True),
    ("GET", CALLBACK_PATH, "google_callback", True),
    ("GET", "/api/health", "health", True),
    ("GET", "/api/session", "session", True),
    ("POST", "/api/session/google/start", "google_start", True),
    ("POST", "/api/session/register", "password_session", True),
    ("POST", "/api/session/login", "password_session", True),
    ("POST", "/api/session/logout", "logout", True),
    ("POST", "/api/session/guest", "guest_session", True),
    ("GET", "/api/policies", "list_policies", False),
    ("POST", "/api/policies", "add_policy", False),
    ("POST", "/api/policies/remove", "remove_policy", False),
    ("GET", "/api/config", "config", False),
    ("GET", "/api/runs", "list_runs", False),
    ("GET", "/api/stats", "workspace_stats", False),
    ("POST", "/api/runs", "submit_run", False),
    ("GET", "/api/runs/<run_id>", "get_run", False),
    ("GET", "/api/runs/<run_id>/events", "run_events", False),
    *[("POST", f"/api/runs/<run_id>/{action}", "run_action", False)
      for action in ("process", "cancel", "resume", "ticket/process", "ticket/retry", "retry", "decision")],
]
_SEGMENT = r"(?P<run_id>[a-zA-Z0-9_-]+)"
_COMPILED = [(method, re.compile(re.escape(rule).replace(re.escape("<run_id>"), _SEGMENT) + r"\Z"), rule, name, public)
             for method, rule, name, public in ROUTES]


# Standard paid-tier text prices in USD per million tokens, read from Google's price page on 2 January 2027.
LIST_PRICES = {"gemini-3.1-flash-lite": {"input_per_mtok": 0.25, "output_per_mtok": 1.50},
               "gemini-3.8-flash": {"input_per_mtok": 1.50, "output_per_mtok": 7.50}}


def pricing():
    """Optional model prices (USD per million tokens) for cost estimates; never guessed."""
    try:
        rates = [float(os.environ[name]) for name in ("RELAY_PRICE_INPUT_PER_MTOK", "RELAY_PRICE_OUTPUT_PER_MTOK")]
    except (KeyError, ValueError):
        return None
    if not all(0 <= rate <= 1000 for rate in rates):
        return None
    return {"currency": "USD", "input_per_mtok": rates[0], "output_per_mtok": rates[1]}


def match(method, path):
    """Resolve a route for the stdlib server: (rule, handler, public, params) or None."""
    for route_method, pattern, rule, name, public in _COMPILED:
        found = pattern.match(path)
        if found and route_method == method:
            return rule, name, public, found.groupdict()
    return None


class Headers:
    """Case-insensitive header view shared by both adapters."""
    def __init__(self, items):
        self._items = {key.lower(): value for key, value in items}

    def get(self, name, default=None):
        return self._items.get(name.lower(), default)


@dataclass
class Request:
    method: str
    path: str
    query: str
    headers: Headers
    body: bytes = b""
    oversized: bool = False


@dataclass
class Response:
    status: int
    body: bytes = b""
    content_type: str = "application/json"
    cookies: tuple = ()
    location: str = None
    stream: object = None
    headers: dict = field(default_factory=lambda: dict(SECURITY_HEADERS))


def json_response(status, payload, cookies=(), location=None):
    return Response(status, json.dumps(payload).encode(), cookies=tuple(cookies), location=location)


class RelayAPI:
    def __init__(self, runtime):
        # runtime: store, jobs, accounts, google_login, public_origin, server_port,
        # deliveries, request_worker and an optional stream_stop Event.
        self.rt = runtime

    # ---- shared helpers -------------------------------------------------
    @property
    def request_worker(self):
        return getattr(self.rt, "request_worker", False)

    def valid_host(self, req):
        if self.rt.public_origin:
            return req.headers.get("Host") == urlparse(self.rt.public_origin).netloc
        port = self.rt.server_port
        return req.headers.get("Host") in {f"localhost:{port}", f"127.0.0.1:{port}"}

    def read_cookie(self, req, name):
        try:
            cookies = SimpleCookie(req.headers.get("Cookie", ""))
            return cookies[name].value if name in cookies else None
        except CookieError:
            return None

    def session_token(self, req):
        return self.read_cookie(req, "relay_session")

    def session_user(self, req):
        return self.rt.accounts.identify(self.session_token(req)) if self.rt.accounts else None

    def cookie(self, name, token, max_age, same_site="Strict"):
        secure = "; Secure" if (self.rt.public_origin or "").startswith("https://") else ""
        return f"{name}={token}; Path=/; Max-Age={max_age}; HttpOnly; SameSite={same_site}{secure}"

    def google_cookie_name(self):
        return "__Host-relay_google_state" if (self.rt.public_origin or "").startswith("https://") else "relay_google_state"

    def require_run(self, run_id, user):
        if user:
            self.rt.store.require_owner(run_id, user["id"])

    def origin_allowed(self, req):
        origin, port = req.headers.get("Origin"), self.rt.server_port
        if self.rt.public_origin:
            return origin == self.rt.public_origin
        return not origin or origin in {f"http://127.0.0.1:{port}", f"http://localhost:{port}"}

    # ---- entry point ----------------------------------------------------
    def handle(self, req, route=None):
        """route: (handler name, public, params) from the adapter, or None if unmatched."""
        name, public, params = route or (None, False, {})
        if req.method == "GET" and name == "health" and self.rt.accounts:
            return self.hosted_health()
        if not self.valid_host(req):
            return json_response(400, {"error": "Unrecognized Relay host"})
        if req.method == "POST":
            return self.handle_post(req, name, public, params)
        if name == "google_callback" and not self.rt.google_login:
            name = None
        if public and name:
            return getattr(self, name)(req, None, **params)
        user = self.session_user(req)
        if self.rt.accounts and not user:
            return json_response(401, {"error": "Sign in to open your Relay workspace."})
        if name:
            return getattr(self, name)(req, user, **params)
        return json_response(404, {"error": "Not found"})

    def handle_post(self, req, name, public, params):
        if not self.origin_allowed(req):
            return json_response(403, {"error": "Cross-origin requests are not allowed"})
        if (req.headers.get("Content-Type") or "").split(";")[0] != "application/json":
            return json_response(415, {"error": "Use application/json"})
        try:
            if req.oversized or (req.body is not None and len(req.body) > 20000):
                return json_response(413, {"error": "Request must be between 1 and 20000 bytes"})
            if not req.body:
                raise ValueError("Request must be between 1 and 20000 bytes")
            body = json.loads(req.body)
            if not isinstance(body, dict):
                raise ValueError("Request must be a JSON object")
            if public and name:
                handled = getattr(self, name)(req, body)
                if handled is not None:
                    return handled
            user = self.session_user(req)
            if self.rt.accounts and not user:
                return json_response(401, {"error": "Sign in to open your Relay workspace."})
            if name and not public:
                return getattr(self, name)(req, user, body=body, **params)
            return json_response(404, {"error": "Not found"})
        except (ValueError, TypeError) as exc:
            return json_response(400, {"error": str(exc)})
        except KeyError:
            return json_response(404, {"error": "Run not found"})
        except (QueueFull, Throttled) as exc:
            return json_response(429, {"error": str(exc)})
        except RuntimeError as exc:
            return json_response(502, {"error": str(exc)})
        except Exception:
            return json_response(500, {"error": "Investigation failed. No review decision was committed."})

    # ---- public GET routes ---------------------------------------------
    def asset(self, req, user):
        file, content_type = ASSETS[req.path]
        body = (WEB / file).read_bytes()
        if req.path == "/":
            body = versioned_page(body.decode(), self.rt.public_origin or "").encode()
        response = Response(200, body, content_type)
        if req.path.startswith("/static/"):
            response.headers["Cache-Control"] = IMMUTABLE
        elif content_type in CACHED_TYPES:
            response.headers["Cache-Control"] = f"public, max-age={CACHED_TYPES[content_type]}"
        return response

    def demo_page(self, req, user):
        from .demo import invoice_demo
        page = invoice_demo()
        page = page.decode() if isinstance(page, bytes) else page
        return Response(200, versioned_page(page).encode(), "text/html; charset=utf-8")

    def hosted_health(self):
        try:
            with self.rt.store.connect() as db:
                db.execute("SELECT 1 FROM users LIMIT 1").fetchone()
        except Exception:
            return json_response(503, {"status": "unavailable"})
        revision = (os.getenv("RELAY_RELEASE_SHA") or os.getenv("VERCEL_GIT_COMMIT_SHA")
                    or os.getenv("RENDER_GIT_COMMIT"))
        return json_response(200, {"status": "ok", "revision": revision})

    def health(self, req, user):
        return json_response(200, {"status": "ok", "workers": self.rt.jobs.workers,
                                   "queue_capacity": self.rt.jobs.capacity, **self.rt.store.metrics()})

    def session(self, req, user):
        return json_response(200, {"required": bool(self.rt.accounts), "user": self.session_user(req),
                                   "google_login": bool(self.rt.google_login)})

    def google_callback(self, req, user):
        accounts = self.rt.accounts
        cookie_name = self.google_cookie_name()
        expired = self.cookie(cookie_name, "", 0, "Lax")
        state, session = None, ()
        destination = "/?signin=google-failed"
        try:
            params = parse_qs(req.query, max_num_fields=20)
            states = params.get("state", [])
            state = accounts.consume_google_login(states[0], self.read_cookie(req, cookie_name)) if len(states) == 1 else None
            codes = params.get("code", [])
            if state and params.get("error") == ["access_denied"]:
                destination = "/?signin=google-cancelled"
            elif state and not params.get("error") and len(codes) == 1 and 0 < len(codes[0]) <= 4096:
                subject, name = self.rt.google_login.exchange(codes[0], *state)
                token = accounts.sign_in_with_google(subject, name)
                accounts.logout(self.session_token(req))
                session = (self.cookie("relay_session", token, accounts.lifetime, "Lax"),)
                destination = "/"
        except (GoogleLoginError, ValueError):
            pass
        # An unrelated cross-site visit must not erase a legitimate pending sign-in.
        cookies = (expired, *session) if state else ()
        return Response(303, b"", "text/plain; charset=utf-8", cookies=cookies, location=destination)

    # ---- public POST routes (return None to fall through to 401/404) ---
    def google_start(self, req, body):
        if not self.rt.google_login:
            return None
        accounts = self.rt.accounts
        state, nonce, verifier = accounts.start_google_login()
        cookie = self.cookie(self.google_cookie_name(), state, accounts.google_state_lifetime, "Lax")
        return json_response(200, {"url": self.rt.google_login.authorization_url(state, nonce, verifier)}, cookies=(cookie,))

    def password_session(self, req, body):
        accounts = self.rt.accounts
        if not accounts:
            return None
        token = accounts.authenticate(body.get("username"), body.get("password"), register=req.path.endswith("/register"))
        if token is None:
            return json_response(401, {"error": "Incorrect username or password."})
        accounts.logout(self.session_token(req))
        return json_response(200, {"ok": True}, cookies=(self.cookie("relay_session", token, accounts.lifetime),))

    def guest_session(self, req, body):
        accounts = self.rt.accounts
        if not accounts:
            return None
        token = accounts.start_guest()
        accounts.logout(self.session_token(req))
        return json_response(200, {"ok": True}, cookies=(self.cookie("relay_session", token, accounts.guest_lifetime),))

    def logout(self, req, body):
        if not self.rt.accounts:
            return None
        self.rt.accounts.logout(self.session_token(req))
        return json_response(200, {"ok": True}, cookies=(self.cookie("relay_session", "", 0),))

    # ---- signed-in routes ----------------------------------------------
    def list_policies(self, req, user):
        if not user:
            return json_response(404, {"error": "Not found"})
        return json_response(200, {"items": self.rt.store.list_policies(user["id"])})

    def add_policy(self, req, user, body):
        if not user:
            return json_response(404, {"error": "Not found"})
        return json_response(201, self.rt.store.add_policy(user["id"], body.get("title"), body.get("text")))

    def remove_policy(self, req, user, body):
        if not user:
            return json_response(404, {"error": "Not found"})
        try:
            self.rt.store.remove_policy(user["id"], body.get("id"))
        except KeyError:
            return json_response(404, {"error": "Policy not found"})
        return json_response(200, {"ok": True})

    def config(self, req, user):
        user_id = user["id"] if user else None
        stripe_cases = [{"id": case_id, "title": case["name"]} for case_id, case in configured_invoices().items()]
        return json_response(200, {**provider_config(), "retrieval_mode": configured_mode(),
                                   "ticket_connector": "sandbox" if self.rt.deliveries else "local_only",
                                   "request_worker": self.request_worker,
                                   "accounts": ["acct_demo", "acct_basic", "acct_locked"],
                                   "pilot_stripe": pilot.stripe_enabled(user_id),
                                   "pilot_zendesk": pilot.zendesk_domain(user_id) if self.request_worker else None,
                                   "stripe_cases": stripe_cases, "pricing": pricing(), "list_prices": LIST_PRICES})

    def list_runs(self, req, user):
        try:
            params = parse_qs(req.query)
            return json_response(200, self.rt.store.page(int(params.get("limit", ["20"])[0]), params.get("before", [None])[0],
                                                         user["id"] if user else None,
                                                         status=params.get("status", [""])[0],
                                                         query=params.get("q", [""])[0]))
        except ValueError as exc:
            return json_response(400, {"error": str(exc)})
        except KeyError:
            return json_response(404, {"error": "History cursor not found"})

    def workspace_stats(self, req, user):
        return json_response(200, self.rt.store.stats(user["id"] if user else None))

    def get_run(self, req, user, run_id):
        try:
            self.require_run(run_id, user)
            return json_response(200, self.rt.store.get(run_id))
        except KeyError:
            return json_response(404, {"error": "Run not found"})

    def run_events(self, req, user, run_id):
        try:
            self.require_run(run_id, user)
            if self.request_worker:
                return json_response(404, {"error": "Use the run status endpoint."})
            run = self.rt.store.get(run_id)
        except KeyError:
            return json_response(404, {"error": "Run not found"})
        try:
            cursor = int(req.headers.get("Last-Event-ID", "-1"))
        except ValueError:
            cursor = -1
        response = Response(200, content_type="text/event-stream; charset=utf-8",
                            headers={key: SECURITY_HEADERS[key] for key in ("Cache-Control", "X-Content-Type-Options")})
        response.stream = self.event_stream(req, user, run, cursor)
        return response

    def event_stream(self, req, user, run, cursor):
        stop = getattr(self.rt, "stream_stop", None)
        deadline = time.monotonic() + 25
        while time.monotonic() < deadline and not (stop and stop.is_set()):
            version = run.get("version", 0)
            if version > cursor:
                if user and not self.session_user(req):
                    return
                yield f"id: {version}\ndata: {json.dumps(run)}\n\n".encode()
                cursor = version
            if run["status"] not in {"queued", "running"} and run.get("ticket_delivery", {}).get("state") not in {"pending", "sending"}:
                return
            if stop.wait(0.25) if stop else time.sleep(0.25):
                return
            run = self.rt.store.get(run["id"])

    def submit_run(self, req, user, body):
        user_id = user["id"] if user else None
        request_key = body.get("request_id", uuid.uuid4().hex)
        request = {"message": body.get("message"), "account_id": body.get("account_id", "acct_demo"), "mode": body.get("mode", "demo")}
        if user and user.get("guest") and (request["mode"] != "demo" or body.get("zendesk_ticket")
                                           or request["account_id"] == "workspace_invoice"):
            raise ValueError("Guest workspaces run the demo agent only. Create an account to use live AI or pilot integrations.")
        use_policies = body.get("use_policies", False)
        if not isinstance(use_policies, bool):
            raise ValueError("use_policies must be true or false")
        client_input = None
        if body.get("zendesk_ticket") or request["account_id"] == "workspace_invoice":
            client_input = {key: body.get(key) for key in ("message", "account_id", "mode", "zendesk_ticket", "invoice_id", "use_policies")}
            receipt = self.rt.store.request_receipt(request_key, client_input, user_id)
            if receipt is not None:
                return json_response(202, receipt)
        if body.get("zendesk_ticket"):
            if not self.request_worker:
                raise ValueError("Zendesk delivery requires the hosted workspace.")
            request["message"], request["zendesk"] = pilot.import_ticket(user_id, body["zendesk_ticket"])
        if request["account_id"] == "workspace_invoice":
            request["invoice_snapshot"] = pilot.read_invoice(user_id, body.get("invoice_id"))
        if user and use_policies:
            request["use_policies"] = True
        return json_response(202, self.rt.jobs.submit(request, request_key, user_id=user_id, client_input=client_input))

    def run_action(self, req, user, body, run_id):
        action = req.path.split(f"/api/runs/{run_id}/", 1)[1]
        user_id = user["id"] if user else None
        store, jobs, deliveries = self.rt.store, self.rt.jobs, self.rt.deliveries
        self.require_run(run_id, user)
        if action == "process" and self.request_worker:
            jobs.run_one(only_run=run_id, concurrency_limit=jobs.workers)
            return json_response(200, store.get(run_id))
        if action == "cancel":
            return json_response(200, jobs.cancel(run_id))
        if action == "resume":
            return json_response(202, jobs.resume(run_id, body.get("request_id", uuid.uuid4().hex), user_id=user_id))
        if action == "ticket/process" and deliveries and self.request_worker:
            deliveries.run_one(only_run=run_id)
            return json_response(200, store.get(run_id))
        if action == "ticket/retry":
            if not deliveries:
                raise ValueError("Start Relay with the ticket sandbox to retry delivery")
            return json_response(200, self.process_ticket(store.retry_delivery(run_id, deliveries.connector.destination)))
        if action == "retry":
            previous = store.get(run_id)
            request = {key: previous[key] for key in ("message", "account_id", "mode")}
            for key in ("invoice_snapshot", "zendesk"):
                if key in previous:
                    request[key] = previous[key]
            if previous.get("use_policies"):
                request["use_policies"] = True
            return json_response(202, jobs.submit(request, body.get("request_id", uuid.uuid4().hex), retry_of=run_id, user_id=user_id))
        if action == "decision":
            try:
                run = store.decide(run_id, body.get("decision"), edited_summary=body.get("edited_summary"),
                                   delivery_target=deliveries.connector.destination if deliveries else None,
                                   expected_version=body.get("expected_version"))
            except ReviewConflict as exc:
                return json_response(409, {"error": str(exc), "current": store.get(run_id)})
            return json_response(200, self.process_ticket(run))
        return json_response(404, {"error": "Not found"})

    def process_ticket(self, run):
        delivery = run.get("ticket_delivery", {})
        if self.request_worker and delivery.get("state") == "pending":
            # Approval already committed. A failed dispatch can resume from the saved outbox.
            try:
                self.rt.deliveries.run_one(only_run=run["id"])
                return self.rt.store.get(run["id"])
            except Exception:
                return run
        return run
