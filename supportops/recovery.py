"""Bounded recovery of abandoned hosted jobs and approved ticket deliveries."""
import os
import time
from datetime import datetime
from functools import lru_cache

ISSUER = "https://token.actions.githubusercontent.com"
WORKFLOW = "Ninjax26/relay-support-agent/.github/workflows/recover.yml@refs/heads/main"


@lru_cache(maxsize=1)
def signing_keys():
    import jwt
    return jwt.PyJWKClient(f"{ISSUER}/.well-known/jwks", timeout=5)


def recovery_event(authorization, origin):
    """Only the release repository's recovery workflow may wake this deployment."""
    repository = os.getenv("RELAY_RECOVERY_REPOSITORY_ID")
    if not repository or not origin or not authorization.startswith("Bearer ") or len(authorization) > 16384:
        return None
    import jwt
    token = authorization[7:]
    try:
        header = jwt.get_unverified_header(token)
        if header.get("alg") != "RS256" or not isinstance(header.get("kid"), str):
            return None
        key = signing_keys().get_signing_key_from_jwt(token)
        claims = jwt.decode(token, key.key, algorithms=["RS256"], issuer=ISSUER,
                            audience=origin + "/api/recovery", options={"require": ["exp", "iat", "nbf"]})
    except jwt.PyJWTError:
        return None
    if claims.get("repository_id") != repository or claims.get("workflow_ref") != WORKFLOW:
        return None
    return claims.get("event_name")


MAX_LAG = 45 * 60
DAILY_INTERVAL = 24 * 60 * 60
WINDOW = 48 * 60 * 60


def _backlog(db, now):
    # Use the last enqueue timestamp for resumed investigations. Delivery age
    # starts at approval, including any time spent waiting for retry backoff.
    queued = db.execute("""SELECT MIN(COALESCE(json_extract(runs.payload,'$.updated_at'), runs.created_at))
                           FROM jobs JOIN runs ON jobs.run_id=runs.id WHERE jobs.state='queued'""").fetchone()[0]
    delivery = db.execute("""SELECT MIN(t.created_at) FROM ticket_deliveries d
                             JOIN tickets t ON d.ticket_id=t.id WHERE d.state IN ('pending','sending')""").fetchone()[0]

    def age(value):
        return max(0, int(now - datetime.fromisoformat(value).timestamp())) if value else 0

    return age(queued), age(delivery)


def recovery_status(store):
    """For operators only. No identifiers, case text, credentials or customer labels."""
    now = int(time.time())
    with store.connect() as db:
        last = db.execute("SELECT MAX(completed_at) FROM recovery_passes").fetchone()[0]
        gap = db.execute("SELECT MAX(gap_seconds) FROM recovery_passes WHERE completed_at>=?",
                         (now - WINDOW,)).fetchone()[0]
        outcome = db.execute("SELECT failed FROM recovery_outcome WHERE singleton=1").fetchone()
        queued, delivery = _backlog(db, now)
    age = max(0, now - last) if last is not None else None
    healthy = outcome is None or not outcome[0]
    return {"mode": "best_effort", "healthy": healthy, "last_success": last, "heartbeat_age_seconds": age,
            "daily_gap_overdue": age is not None and age >= DAILY_INTERVAL + MAX_LAG,
            "backlog_delayed": max(queued, delivery) >= MAX_LAG,
            "oldest_queued_seconds": queued, "delivery_lag_seconds": delivery,
            "max_completed_gap_seconds_48h": gap}


def _record_outcome(db, failed):
    db.execute("""INSERT INTO recovery_outcome (singleton, failed) VALUES (1, ?)
                  ON CONFLICT (singleton) DO UPDATE SET failed=excluded.failed""", (int(failed),))


def recover(runtime, *, expected_interval=0):
    try:
        return _run_pass(runtime, expected_interval)
    except Exception:
        # Keep the original failure even if storage itself is unavailable.
        from contextlib import suppress
        with suppress(Exception), runtime.jobs.store.connect() as db:
            _record_outcome(db, True)
        raise


def _run_pass(runtime, expected_interval):
    # Reserve most of the function budget for the last job claimed.
    store = runtime.jobs.store
    started = time.monotonic()
    with store.connect() as db:
        queued, delivery = _backlog(db, time.time())
    for _ in range(12):
        if time.monotonic() - started >= 30 or not runtime.deliveries.run_one():
            break
    for _ in range(12):
        if time.monotonic() - started >= 35 or not runtime.jobs.run_one(concurrency_limit=runtime.jobs.workers):
            break

    accounts = getattr(runtime, "accounts", None)
    while accounts and time.monotonic() - started < 45 and accounts.purge_expired_guests():
        pass

    # Only completed passes count. Concurrent wake-ups in one second share a tick.
    with store.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        now = int(time.time())
        last = db.execute("SELECT MAX(completed_at) FROM recovery_passes").fetchone()[0]
        gap = max(0, now - last) if last is not None else None
        db.execute("""INSERT INTO recovery_passes (completed_at,gap_seconds,queued_seconds,delivery_seconds)
                      VALUES (?,?,?,?) ON CONFLICT (completed_at) DO NOTHING""", (now, gap, queued, delivery))
        _record_outcome(db, False)
        db.execute("DELETE FROM recovery_passes WHERE completed_at<?", (now - 2 * WINDOW,))
    return (gap or 0) >= expected_interval + MAX_LAG or max(queued, delivery) >= MAX_LAG


def probe_recovery():
    """Exercise both queues on temporary synthetic data without touching hosted tenants."""
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace

    from .connectors.deliveries import DeliveryRunner
    from .jobs import JobRunner
    from .store import Store
    from .connectors.ticket_sandbox import HostedSandboxConnector

    started = time.monotonic()
    with TemporaryDirectory() as directory:
        path = Path(directory) / "probe.sqlite3"
        request = {"account_id": "acct_demo", "mode": "demo", "message": "API timeout errors"}
        run_id = Store(path).enqueue(request, "probe", user_id="probe")["id"]
        store = Store(path)
        receiver = HostedSandboxConnector(store)
        worker = SimpleNamespace(jobs=JobRunner(store), deliveries=DeliveryRunner(store, receiver))
        recover(worker)
        if store.get(run_id)["status"] != "awaiting_approval" or receiver.sandbox.count():
            raise RuntimeError("Investigation probe failed")
        store.decide(run_id, "approve", receiver.destination)
        recover(worker)
        if not store.get(run_id)["ticket_delivery"]["external_id"] or receiver.sandbox.count() != 1:
            raise RuntimeError("Delivery probe failed")
    return {"status": "ok", "scope": "isolated-demo", "elapsed_ms": round(1000 * (time.monotonic() - started))}
