"""Local Relay HTTP server: a thin stdlib adapter over supportops.api. Run: python3 server.py."""
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from supportops.api import RelayAPI, Request, Headers, match
from supportops.auth import Accounts
from supportops.google_login import CALLBACK_PATH, GoogleLogin
from supportops.store import Store
from supportops.jobs import JobRunner
from supportops.connectors.ticketing import TicketConnector
from supportops.connectors.deliveries import DeliveryRunner

ROOT = Path(__file__).parent


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def log_request(self, code="-", size="-"):
        if self.path.partition("?")[0] == CALLBACK_PATH:
            self.log_message("%s %s %s %s", self.command, CALLBACK_PATH, code, size)
        else:
            super().log_request(code, size)

    def build_request(self, method):
        parsed = urlparse(self.path)
        body = b""
        if method == "POST":
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            # Oversized bodies are not read and get 413, matching the hosted adapter; invalid lengths get 400.
            body = self.rfile.read(length) if 0 < length <= 20000 else None
            return Request(method, parsed.path, parsed.query, Headers(self.headers.items()), body, oversized=length > 20000)
        return Request(method, parsed.path, parsed.query, Headers(self.headers.items()), body)

    def dispatch(self, method):
        req = self.build_request(method)
        found = match(method, req.path)
        route = (found[1], found[2], found[3]) if found else None
        self.write(RelayAPI(self.server).handle(req, route))

    def write(self, response):
        self.send_response(response.status)
        self.send_header("Content-Type", response.content_type)
        if response.stream is None:
            self.send_header("Content-Length", str(len(response.body)))
        for name, value in response.headers.items():
            self.send_header(name, value)
        for cookie in response.cookies:
            self.send_header("Set-Cookie", cookie)
        if response.location:
            self.send_header("Location", response.location)
        self.end_headers()
        if response.stream is None:
            self.wfile.write(response.body)
            return
        try:
            for chunk in response.stream:
                self.wfile.write(chunk)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            return
        finally:
            response.stream.close()

    def do_GET(self):
        self.dispatch("GET")

    def do_POST(self):
        self.dispatch("POST")


class RelayServer(ThreadingHTTPServer):
    def process_request(self, request, address):
        if not self.connections.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.connections.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.connections.release()

    def server_close(self):
        if getattr(self, "stream_stop", None):
            self.stream_stop.set()
        if getattr(self, "deliveries", None):
            self.deliveries.close()
        if getattr(self, "jobs", None):
            self.jobs.close()
        super().server_close()


def create_server(port=8000, store=None, workers=None, capacity=None, start_workers=True, ticket_connector=None,
                  public_origin=None, bind="127.0.0.1"):
    if public_origin:
        parsed = urlparse(public_origin)
        origin_only = public_origin == f"{parsed.scheme}://{parsed.netloc}"
        secure = parsed.scheme == "https" or (parsed.scheme == "http" and bind == "127.0.0.1" and parsed.hostname == "127.0.0.1")
        if not origin_only or not secure or not parsed.hostname or parsed.username:
            raise ValueError("Configure the exact public HTTPS origin without a trailing slash.")
    elif bind != "127.0.0.1":
        raise ValueError("Public connections require authenticated hosting mode.")
    ticket_connector = ticket_connector or TicketConnector.from_environment()
    store = store or Store(os.environ.get("RELAY_DB_PATH", str(ROOT / "data/supportops.sqlite3")),
                           daily_live_limit=int(os.environ.get("RELAY_DAILY_LIVE_LIMIT", "8")),
                           database_url=os.environ.get("DATABASE_URL") if public_origin else None)
    accounts = Accounts(store) if public_origin else None
    jobs = JobRunner(store, workers if workers is not None else int(os.environ.get("RELAY_WORKERS", "2")),
                     capacity if capacity is not None else int(os.environ.get("RELAY_QUEUE_CAPACITY", "100")))
    server = RelayServer((bind, port), Handler)
    server.connections = threading.BoundedSemaphore(48)
    server.accounts, server.public_origin = accounts, public_origin
    server.google_login = GoogleLogin.configured(public_origin) if accounts else None
    server.daemon_threads = True
    server.stream_stop = threading.Event()
    server.store, server.jobs = store, jobs
    server.deliveries = DeliveryRunner(store, ticket_connector) if ticket_connector else None
    if start_workers:
        jobs.start()
        if server.deliveries:
            server.deliveries.start()
    return server


if __name__ == "__main__":
    public_origin = os.environ.get("RELAY_PUBLIC_ORIGIN") or os.environ.get("RENDER_EXTERNAL_URL")
    if public_origin and not (os.environ.get("RELAY_DB_PATH") or os.environ.get("DATABASE_URL")):
        raise SystemExit("Hosted Relay requires persistent storage.")
    server = create_server(int(os.environ.get("PORT", "8000")), public_origin=public_origin,
                           bind=os.environ.get("RELAY_BIND", "0.0.0.0" if public_origin else "127.0.0.1"))
    print(f"Relay is running at {public_origin or f'http://127.0.0.1:{server.server_port}'}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
