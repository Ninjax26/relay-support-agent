"""Bounded recovery of abandoned hosted jobs and approved ticket deliveries."""
import os
import time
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


def recover(runtime):
    # Reserve most of the function budget for the last job claimed.
    started = time.monotonic()
    for _ in range(12):
        if time.monotonic() - started >= 30 or not runtime.deliveries.run_one():
            break
    for _ in range(12):
        if time.monotonic() - started >= 35 or not runtime.jobs.run_one(concurrency_limit=runtime.jobs.workers):
            break


def probe_recovery():
    """Exercise both queues on temporary synthetic data without touching hosted tenants."""
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from types import SimpleNamespace

    from .deliveries import DeliveryRunner
    from .jobs import JobRunner
    from .store import Store
    from .ticket_sandbox import HostedSandboxConnector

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
