"""Transactional review decisions and the help-desk delivery outbox."""
import json
import uuid
import time
from datetime import datetime, timezone
from ..connectors.ticketing import validate_delivery_target, validate_payload, HOSTED_SANDBOX

from .base import LeaseLost, StoreBase


class ReviewConflict(ValueError):
    """A different reply or decision has already been saved for this case."""


class ReviewsMixin:
    def decide(self, run_id, decision, delivery_target=None, edited_summary=None, expected_version=None):
        if edited_summary is not None:
            if decision != "approve" or not isinstance(edited_summary, str) or not 1 <= len(edited_summary.strip()) <= 4000:
                raise ValueError("An approved reply must contain 1–4000 characters.")
            edited_summary = edited_summary.strip()
        if decision not in {"approve", "reject"}:
            raise ValueError("Decision must be approve or reject")
        if expected_version is not None and (type(expected_version) is not int or expected_version < 1):
            raise ValueError("expected_version must be a positive integer")
        if delivery_target is not None:
            validate_delivery_target(delivery_target)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
            if not row:
                raise KeyError("Run not found")
            run = json.loads(row[0])
            if run["status"] not in {"awaiting_approval", "approved", "rejected"}:
                raise ValueError("This investigation has no completed proposal to review")
            if run["status"] != "awaiting_approval":
                expected = "approved" if decision == "approve" else "rejected"
                if run["status"] != expected:
                    raise ReviewConflict("This case already has a different decision. Showing the saved decision.")
                original = run["answer"]["summary"]
                if decision == "approve" and (edited_summary or original) != run.get("reviewed_summary", original):
                    raise ReviewConflict("A different reply has already been approved. Showing the saved reply.")
                return self.get(run_id)
            if expected_version is not None and run.get("version") != expected_version:
                # The reviewer decided on a version of the case that is no longer current.
                raise ValueError("This case changed after you opened it. Review the latest version before deciding.")
            if decision == "approve":
                from ..verification import review_findings
                # Pending drafts may have been verified by an older release.
                proposal = {**run["answer"], "summary": edited_summary or run["answer"]["summary"]}
                evidence = {r["id"]: r for r in run["evidence"] if r["id"] in proposal["citations"]}
                problems = review_findings(proposal, evidence, declared=False)
                if problems:
                    raise ValueError(problems[0]["message"])
                if proposal["summary"] != run["answer"]["summary"]:
                    run["reviewed_summary"] = proposal["summary"]
            run["status"] = "approved" if decision == "approve" else "rejected"
            if decision == "approve":
                ticket_id = "TKT-" + uuid.uuid4().hex[:8].upper()
                db.execute("INSERT INTO tickets VALUES (?, ?, ?, ?)", (ticket_id, run_id, run["answer"]["action"], datetime.now(timezone.utc).isoformat()))
                run["ticket_id"] = ticket_id
                if delivery_target is not None:
                    payload = {"ticket_id": ticket_id, "run_id": run_id,
                               **{key: run["answer"][key] for key in ("action", "summary", "reason", "citations")}}
                    payload["summary"] = run.get("reviewed_summary", payload["summary"])
                    if delivery_target == HOSTED_SANDBOX:
                        refs = set(payload["citations"])
                        evidence, remaining = {}, 10000
                        for record in run["evidence"]:
                            if record["id"] in refs and remaining:
                                excerpt = record.get("text")
                                if not isinstance(excerpt, str):
                                    excerpt = json.dumps({k: v for k, v in record.items() if k != "id"}, ensure_ascii=False)
                                excerpt = excerpt[:min(1200, remaining)]
                                evidence[record["id"]] = excerpt
                                remaining -= len(excerpt)
                        payload["evidence"] = evidence
                    validate_payload(payload)
                    db.execute("INSERT INTO ticket_deliveries (ticket_id,run_id,destination,idempotency_key,payload,state,updated_at) VALUES (?,?,?,?,?,'pending',?)",
                               (ticket_id, run_id, delivery_target, "relay-" + run_id, json.dumps(payload), datetime.now(timezone.utc).isoformat()))
            run["decided_at"] = datetime.now(timezone.utc).isoformat()
            self._update(db, run, {})
            db.execute("UPDATE jobs SET state=? WHERE run_id=?", (run["status"], run_id))
        return self.get(run_id)

    def claim_delivery(self, owner, destination, lease_seconds=30, only_run=None):
        validate_delivery_target(destination)
        now = time.time()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            scope = " AND run_id=?" if only_run else ""
            exhausted_params = (destination, now, only_run) if only_run else (destination, now)
            exhausted = db.execute(f"SELECT ticket_id,run_id FROM ticket_deliveries WHERE destination=? AND cycle_attempts>=5 AND (state='pending' OR (state='sending' AND lease_until<?)){scope}", exhausted_params).fetchall()
            for ticket_id, run_id in exhausted:
                db.execute("UPDATE ticket_deliveries SET state='failed',owner=NULL,lease_until=NULL,error_code='attempt_limit',next_attempt=0,updated_at=? WHERE ticket_id=?",
                           (datetime.now(timezone.utc).isoformat(), ticket_id))
                self._touch_delivery(db, run_id)
            ready_params = (destination, now, now, only_run) if only_run else (destination, now, now)
            row = db.execute(f"SELECT ticket_id,run_id,idempotency_key,payload FROM ticket_deliveries WHERE destination=? AND cycle_attempts<5 AND next_attempt<=? AND (state='pending' OR (state='sending' AND lease_until<?)){scope} ORDER BY rowid LIMIT 1", ready_params).fetchone()
            if not row:
                return None
            db.execute("UPDATE ticket_deliveries SET state='sending',owner=?,lease_until=?,attempts=attempts+1,cycle_attempts=cycle_attempts+1,updated_at=? WHERE ticket_id=?",
                       (owner, now + lease_seconds, datetime.now(timezone.utc).isoformat(), row[0]))
            self._touch_delivery(db, row[1])
        return {"ticket_id": row[0], "run_id": row[1], "idempotency_key": row[2], "payload": json.loads(row[3])}

    @staticmethod
    def _touch_delivery(db, run_id):
        run = json.loads(db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()[0])
        StoreBase._update(db, run, {})

    def finish_delivery(self, ticket_id, owner, external_id=None, error_code=None, retryable=False, retry_after=0):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT run_id,state,owner,lease_until,cycle_attempts FROM ticket_deliveries WHERE ticket_id=?", (ticket_id,)).fetchone()
            if not row or row[1] != "sending" or row[2] != owner or row[3] < time.time():
                raise LeaseLost("Ticket delivery lease is no longer owned")
            state = "delivered" if external_id else "pending" if retryable and row[4] < 5 else "failed"
            delay = max(min(60, 2 ** min(row[4] - 1, 6)), retry_after)
            db.execute("UPDATE ticket_deliveries SET state=?,owner=NULL,lease_until=NULL,external_id=?,error_code=?,next_attempt=?,updated_at=? WHERE ticket_id=?",
                       (state, external_id, error_code, time.time() + delay if state == "pending" else 0, datetime.now(timezone.utc).isoformat(), ticket_id))
            self._touch_delivery(db, row[0])

    def retry_delivery(self, run_id, destination):
        validate_delivery_target(destination)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state,destination FROM ticket_deliveries WHERE run_id=?", (run_id,)).fetchone()
            if not row:
                raise ValueError("No sandbox ticket delivery exists for this run")
            if row[1] != destination:
                raise ValueError("Restart with this ticket's original sandbox destination")
            if row[0] not in {"failed", "pending"}:
                raise ValueError("Only failed ticket delivery can be retried")
            if row[0] == "failed":
                db.execute("UPDATE ticket_deliveries SET state='pending',cycle_attempts=0,next_attempt=0,error_code=NULL,updated_at=? WHERE run_id=?",
                           (datetime.now(timezone.utc).isoformat(), run_id))
                self._touch_delivery(db, run_id)
        return self.get(run_id)
