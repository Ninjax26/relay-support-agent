"""Durable job queue: enqueue, leases, checkpoints, cancellation, resume and metrics."""
import json
import uuid
import hashlib
import time
from datetime import datetime, timezone
from ..checkpoints import validate_state, resumable, digest

from .base import QueueFull, LeaseLost, CancelRequested


class QueueMixin:
    @staticmethod
    def _request_key(request_key, user_id):
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
            raise ValueError("Provide a request_id of 1–128 characters")
        if user_id is not None:
            request_key = hashlib.sha256((user_id + ":" + request_key).encode()).hexdigest()
        return request_key

    @staticmethod
    def _fingerprint(payload, retry_of):
        return hashlib.sha256(json.dumps({**payload, "retry_of": retry_of}, sort_keys=True).encode()).hexdigest()

    def _matches_legacy_import(self, run, client, stored_hash):
        # Older jobs hashed the resolved request, including the imported snapshot.
        # Verify that format first so a newer receipt never gets looser matching.
        fields = ("message", "account_id", "mode", "use_policies", "zendesk", "invoice_snapshot")
        original = {key: run[key] for key in fields if key in run}
        if run["mode"] == "live":
            original["provider"] = run.get("provider")
        if run.get("retry_of") or self._fingerprint(original, None) != stored_hash:
            return False
        ticket = run.get("zendesk", {}).get("ticket_id")
        invoice = run.get("invoice_snapshot", {}).get("invoice")
        return (
            bool(ticket or invoice)
            and ticket == client.get("zendesk_ticket")
            and invoice == client.get("invoice_id")
            and run["account_id"] == (client["account_id"] if client["account_id"] is not None else "acct_demo")
            and run["mode"] == (client["mode"] if client["mode"] is not None else "demo")
            and run.get("use_policies", False) == bool(client["use_policies"])
            and (ticket is not None or run["message"] == client.get("message"))
        )

    def request_receipt(self, request_key, client_input, user_id=None):
        """Return the run already accepted for this request_id, before re-reading mutable external data."""
        key, fingerprint = self._request_key(request_key, user_id), self._fingerprint(client_input, None)
        with self.connect() as db:
            existing = db.execute("SELECT run_id,fingerprint FROM jobs WHERE request_key=?", (key,)).fetchone()
            if not existing:
                return None
            run = json.loads(db.execute("SELECT payload FROM runs WHERE id=?", (existing[0],)).fetchone()[0])
            if existing[1] != fingerprint and not self._matches_legacy_import(run, client_input, existing[1]):
                raise ValueError("request_id was already used for different input")
            return run

    def enqueue(self, request, request_key, capacity=100, retry_of=None, user_id=None, client_input=None):
        request_key = self._request_key(request_key, user_id)
        # Imported requests are fingerprinted on what the client sent, not on external data that may change.
        fingerprint = self._fingerprint(request if client_input is None else client_input, retry_of)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT run_id,fingerprint FROM jobs WHERE request_key=?", (request_key,)).fetchone()
            if existing:
                if existing[1] != fingerprint:
                    raise ValueError("request_id was already used for different input")
                return json.loads(db.execute("SELECT payload FROM runs WHERE id=?", (existing[0],)).fetchone()[0])
            if retry_of:
                if user_id is not None:
                    self.require_owner(retry_of, user_id, db)
                previous = db.execute("SELECT payload FROM runs WHERE id=?", (retry_of,)).fetchone()
                if not previous:
                    raise KeyError("Run not found")
                if json.loads(previous[0])["status"] not in {"failed", "interrupted"}:
                    raise ValueError("Only failed or interrupted investigations can be retried")
            if db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0] >= capacity:
                raise QueueFull("Investigation queue is full. Wait for a job to finish and retry.")
            now = datetime.now(timezone.utc).isoformat()
            run = {**request, "id": uuid.uuid4().hex, "created_at": now, "updated_at": now, "status": "queued", "version": 1,
                   "answer": None, "trace": [], "evidence": [], "plan": None, "usage": {"input_tokens": 0, "output_tokens": 0}, "duration_ms": 0}
            if retry_of:
                run["retry_of"] = retry_of
            policies = []
            if user_id is not None and request.get("use_policies"):
                policies = self.run_policies(retry_of, db) if retry_of else self.list_policies(user_id, db)
                run["policy_count"] = len(policies)
            db.execute("INSERT INTO runs VALUES (?,?,?)", (run["id"], now, json.dumps(run)))
            if policies:
                db.execute("INSERT INTO run_policy_snapshots VALUES (?,?)", (run["id"], json.dumps(policies)))
            if user_id is not None:
                db.execute("INSERT INTO run_owners VALUES (?,?)", (run["id"], user_id))
                self.record_usage(db, user_id, request["mode"])
            db.execute("INSERT INTO jobs VALUES (?,'queued',NULL,NULL,?,?)", (run["id"], request_key, fingerprint))
        return run

    def claim(self, owner, lease_seconds=90, provider="any", only_run=None, concurrency_limit=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            expired = db.execute("SELECT run_id FROM jobs WHERE state='running' AND lease_until<?", (time.time(),)).fetchall()
            for (run_id,) in expired:
                run = json.loads(db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()[0])
                cancelled = bool(run.get("cancel_requested"))
                self._update(db, run, {"status": "cancelled" if cancelled else "interrupted", "error": None if cancelled else "Worker stopped before completion. Resume a compatible saved live conversation, or retry as a new investigation.", "resume_available": False if cancelled else run.get("resume_available")})
                db.execute("UPDATE jobs SET state=?,owner=NULL,lease_until=NULL WHERE run_id=?", ("cancelled" if cancelled else "interrupted", run_id))
                if cancelled:
                    db.execute("DELETE FROM agent_checkpoints WHERE run_id=?", (run_id,))
            if concurrency_limit is not None:
                active = db.execute("SELECT COUNT(*) FROM jobs WHERE state='running'").fetchone()[0]
                if active >= concurrency_limit:
                    return None
            restriction = "AND jobs.run_id=?" if only_run else ""
            params = (provider, provider, only_run) if only_run else (provider, provider)
            row = db.execute(f"""SELECT jobs.run_id,runs.payload FROM jobs JOIN runs ON runs.id=jobs.run_id
            WHERE jobs.state='queued' AND (CAST(? AS TEXT)='any' OR json_extract(runs.payload,'$.mode')='demo'
            OR (json_extract(runs.payload,'$.mode')='live' AND json_extract(runs.payload,'$.provider')=?))
            {restriction} ORDER BY runs.created_at,runs.id LIMIT 1""", params).fetchone()
            if not row:
                return None
            db.execute("UPDATE jobs SET state='running',owner=?,lease_until=? WHERE run_id=?", (owner, time.time() + lease_seconds, row[0]))
            return self._update(db, json.loads(row[1]), {"status": "running"})

    def heartbeat(self, owner):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            now = time.time()
            db.execute("UPDATE jobs SET lease_until=? WHERE state='running' AND owner=? AND lease_until>=?", (now + 90, owner, now))

    def checkpoint(self, run_id, owner, changes, terminal=False, private_state=None):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute("SELECT state,owner,lease_until FROM jobs WHERE run_id=?", (run_id,)).fetchone()
            if not job or job[0] != "running" or job[1] != owner or job[2] < time.time():
                raise LeaseLost("Worker no longer owns this investigation")
            run = json.loads(db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()[0])
            if run.get("cancel_requested") and changes.get("status") != "cancelled":
                raise CancelRequested("Cancellation requested")
            self._update(db, run, changes)
            if private_state is not None:
                validate_state(private_state)
                encoded = json.dumps(private_state, allow_nan=False)
                db.execute("INSERT INTO agent_checkpoints VALUES (?,1,?,?) ON CONFLICT(run_id) DO UPDATE SET revision=agent_checkpoints.revision+1,checksum=excluded.checksum,state=excluded.state",
                           (run_id, digest(private_state), encoded))
            if terminal and run["status"] in {"awaiting_approval", "cancelled"}:
                db.execute("DELETE FROM agent_checkpoints WHERE run_id=?", (run_id,))
            if terminal:
                db.execute("UPDATE jobs SET state=?,owner=NULL,lease_until=NULL WHERE run_id=?", (run["status"], run_id))
            else:
                db.execute("UPDATE jobs SET lease_until=? WHERE run_id=?", (time.time() + 90, run_id))
        return run

    def cancel_run(self, run_id):
        """Queue cancellation is immediate; active work is fenced at its next boundary."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT r.payload,j.state FROM runs r JOIN jobs j ON j.run_id=r.id WHERE r.id=?", (run_id,)).fetchone()
            if not row:
                raise KeyError("Run not found")
            run = json.loads(row[0])
            if run["status"] == "cancelled":
                return run
            if row[1] not in {"queued", "running", "interrupted"}:
                raise ValueError("Only queued, running or interrupted investigations can be cancelled")
            if row[1] == "running":
                if not run.get("cancel_requested"):
                    self._update(db, run, {"cancel_requested": True})
            else:
                self._update(db, run, {"status": "cancelled", "cancel_requested": True, "resume_available": False, "error": None})
                db.execute("UPDATE jobs SET state='cancelled',owner=NULL,lease_until=NULL WHERE run_id=?", (run_id,))
                db.execute("DELETE FROM agent_checkpoints WHERE run_id=?", (run_id,))
        return self.get(run_id)

    def cancellation_requested(self, run_id):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
        if not row:
            raise KeyError("Run not found")
        return bool(json.loads(row[0]).get("cancel_requested"))

    def finish_cancel(self, run_id, owner):
        return self.checkpoint(run_id, owner, {"status": "cancelled", "cancel_requested": True,
                    "resume_available": False, "error": None}, terminal=True)

    def metrics(self):
        with self.connect() as db:
            states = dict(db.execute("SELECT state,COUNT(*) FROM jobs GROUP BY state").fetchall())
            tickets = db.execute("SELECT COUNT(*) FROM tickets").fetchone()[0]
            deliveries = dict(db.execute("SELECT state,COUNT(*) FROM ticket_deliveries GROUP BY state").fetchall())
        return {"jobs": states, "tickets": tickets, "ticket_deliveries": deliveries}

    def load_agent_checkpoint(self, run_id, owner=None):
        with self.connect() as db:
            row = db.execute("SELECT c.state,c.checksum,j.state,j.owner,j.lease_until FROM jobs j LEFT JOIN agent_checkpoints c ON c.run_id=j.run_id WHERE j.run_id=?", (run_id,)).fetchone()
        if not row:
            raise KeyError("Run not found")
        if owner is not None:
            if row[2] != "running" or row[3] != owner or row[4] < time.time():
                raise LeaseLost("Worker no longer owns this conversation")
        elif row[2] not in {"failed", "interrupted"}:
            raise ValueError("Only failed or interrupted live investigations can be resumed")
        if row[0] is None:
            return None
        try:
            state = json.loads(row[0])
            validate_state(state)
            if digest(state) != row[1]:
                raise ValueError()
        except (ValueError, TypeError):
            raise ValueError("Saved conversation is invalid. Start a new investigation.") from None
        return state

    def resume_receipt(self, run_id, request_key):
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
            raise ValueError("Provide a request_id of 1–128 characters")
        with self.connect() as db:
            row = db.execute("SELECT run_id FROM resume_requests WHERE request_key=?", (request_key,)).fetchone()
        if row and row[0] != run_id:
            raise ValueError("Resume request_id was already used for another investigation")
        return self.get(run_id) if row else None

    def resume_run(self, run_id, request_key, capacity=100, user_id=None):
        # Configuration is checked by JobRunner before this atomic state transition.
        if not isinstance(request_key, str) or not 1 <= len(request_key) <= 128:
            raise ValueError("Provide a request_id of 1–128 characters")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            receipt = db.execute("SELECT run_id FROM resume_requests WHERE request_key=?", (request_key,)).fetchone()
            if receipt:
                if receipt[0] != run_id:
                    raise ValueError("Resume request_id was already used for another investigation")
                return self.get(run_id)
            row = db.execute("SELECT r.payload,j.state,c.state,c.checksum FROM runs r JOIN jobs j ON j.run_id=r.id LEFT JOIN agent_checkpoints c ON c.run_id=r.id WHERE r.id=?", (run_id,)).fetchone()
            if not row:
                raise KeyError("Run not found")
            run = json.loads(row[0])
            if run["mode"] != "live" or run["status"] not in {"failed", "interrupted"} or row[1] != run["status"] or row[2] is None:
                raise ValueError("No resumable failed or interrupted live conversation exists")
            state = validate_state(json.loads(row[2]))
            if digest(state) != row[3] or not resumable(state):
                raise ValueError("Saved conversation is invalid or exhausted its budget. Start a new investigation.")
            if db.execute("SELECT COUNT(*) FROM jobs WHERE state IN ('queued','running')").fetchone()[0] >= capacity:
                raise QueueFull("Investigation queue is full. Wait for a job to finish and retry.")
            if user_id is not None:
                self.require_owner(run_id, user_id, db)
                self.record_usage(db, user_id, "live")
            db.execute("INSERT INTO resume_requests VALUES (?,?)", (request_key, run_id))
            db.execute("UPDATE jobs SET state='queued',owner=NULL,lease_until=NULL WHERE run_id=?", (run_id,))
            self._update(db, run, {"status": "queued", "error": None, "resume_count": run.get("resume_count", 0) + 1})
        return self.get(run_id)
