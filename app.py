"""Hosted Relay workspace: native Flask routes over the shared supportops.api layer."""
import os
import threading
from types import SimpleNamespace

from flask import Flask, Response, request
from werkzeug.exceptions import HTTPException
from werkzeug.routing import BaseConverter
from supportops.api import ROUTES, RelayAPI, Request, Headers
from supportops.auth import Accounts
from supportops.google_login import GoogleLogin
from supportops.jobs import JobRunner
from supportops.recovery import DAILY_INTERVAL, recover, recovery_event, probe_recovery, recovery_status
from supportops.store import Store
from supportops.connectors.deliveries import DeliveryRunner
from supportops.connectors.ticket_sandbox import HostedSandboxConnector

_runtime = None
_runtime_lock = threading.Lock()


def hosted_runtime():
    """Build the hosted runtime once per process from the deployment environment."""
    global _runtime
    with _runtime_lock:
        if _runtime is None:
            project = os.environ.get("VERCEL_PROJECT_PRODUCTION_URL")
            origin = os.environ.get("RELAY_PUBLIC_ORIGIN") or (f"https://{project}" if project else "")
            if not origin or (not origin.startswith("https://") and not origin.startswith("http://127.0.0.1:")):
                raise RuntimeError("Missing hosted origin")
            url = os.environ.get("DATABASE_URL") or os.environ.get("POSTGRES_URL")
            if not url:
                raise RuntimeError("Missing hosted database")
            store = Store(database_url=url, daily_live_limit=int(os.environ.get("RELAY_DAILY_LIVE_LIMIT", "8")))
            _runtime = SimpleNamespace(
                public_origin=origin, server_port=443, accounts=Accounts(store), store=store,
                google_login=GoogleLogin.configured(origin),
                jobs=JobRunner(store, workers=2, capacity=30),
                deliveries=DeliveryRunner(store, HostedSandboxConnector(store)),
                request_worker=True,
            )
    return _runtime


class RunIdConverter(BaseConverter):
    regex = r"[a-zA-Z0-9_-]+"


def to_flask(response):
    out = Response(response.stream if response.stream is not None else response.body,
                   status=response.status, content_type=response.content_type, headers=response.headers)
    for cookie in response.cookies:
        out.headers.add("Set-Cookie", cookie)
    if response.location:
        out.headers["Location"] = response.location
    return out


def current_request():
    body = request.get_data() if request.method == "POST" else b""
    return Request(request.method, request.path, request.query_string.decode("latin-1"),
                   Headers(request.headers.items()), body)


def create_app(runtime_factory=hosted_runtime):
    app = Flask(__name__, static_folder=None)
    app.config["MAX_CONTENT_LENGTH"] = 20_000
    app.url_map.converters["run_id"] = RunIdConverter

    @app.post("/api/recovery")
    def wake_worker():
        project = os.getenv("VERCEL_PROJECT_PRODUCTION_URL")
        origin = os.getenv("RELAY_PUBLIC_ORIGIN") or (f"https://{project}" if project else "")
        event = recovery_event(request.headers.get("Authorization", ""), origin)
        if event == "workflow_dispatch":
            return probe_recovery()
        if event != "schedule":
            return {"error": "Unauthorized"}, 401
        late = recover(runtime_factory(), expected_interval=DAILY_INTERVAL)
        return {"status": "ok", "late": bool(late)}

    @app.get("/api/recovery/health")
    def recovery_health():
        # A public uptime monitor only needs the signal, never queue details.
        try:
            healthy = recovery_status(runtime_factory().store)["healthy"]
        except Exception:
            healthy = False
        return ({"status": "ok" if healthy else "unhealthy", "mode": "best_effort", "healthy": healthy},
                200 if healthy else 503,
                {"Cache-Control": "no-store"})

    def serve(route):
        try:
            return to_flask(RelayAPI(runtime_factory()).handle(current_request(), route))
        except HTTPException:
            raise
        except Exception:
            return {"error": "The workspace is temporarily unavailable."}, 503

    def view(name, public):
        return lambda **params: serve((name, public, params))

    for index, (method, rule, name, public) in enumerate(ROUTES):
        app.add_url_rule(rule.replace("<run_id>", "<run_id:run_id>"), f"{name}_{index}", view(name, public), methods=[method])

    @app.errorhandler(404)
    @app.errorhandler(405)
    def unmatched(error):
        # Unknown paths still pass host, origin and sign-in checks before 404.
        return serve(None)

    @app.errorhandler(413)
    def body_too_large(error):
        return {"error": "Request must be between 1 and 20000 bytes"}, 413

    return app


app = create_app()
