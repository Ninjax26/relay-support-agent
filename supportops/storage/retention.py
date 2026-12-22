"""Permanent deletion of expired workspaces and everything stored for their cases."""
import time

from ..connectors.ticket_sandbox import SANDBOX_TABLE


class RetentionMixin:
    @staticmethod
    def delete_workspace(db, user_id):
        """Delete one workspace inside the caller's transaction. Returns False while work is in flight.

        usage_windows rows stay: they hold no case content, enforce the shared daily limits and
        expire on their own after 24 hours.
        """
        now = time.time()
        busy = db.execute("""SELECT 1 FROM run_owners o LEFT JOIN jobs j ON j.run_id=o.run_id
                             LEFT JOIN ticket_deliveries d ON d.run_id=o.run_id
                             WHERE o.user_id=? AND ((j.state='running' AND j.lease_until>=?)
                                 OR (d.state='sending' AND d.lease_until>=?)) LIMIT 1""", (user_id, now, now)).fetchone()
        if busy:
            return False
        db.execute(SANDBOX_TABLE)
        for (run_id,) in db.execute("SELECT run_id FROM run_owners WHERE user_id=?", (user_id,)).fetchall():
            db.execute("DELETE FROM sandbox_tickets WHERE idempotency_key=?", ("relay-" + run_id,))
            for table in ("ticket_deliveries", "tickets", "jobs", "agent_checkpoints", "resume_requests",
                          "run_policy_snapshots", "run_owners"):
                db.execute(f"DELETE FROM {table} WHERE run_id=?", (run_id,))
            db.execute("DELETE FROM runs WHERE id=?", (run_id,))
        db.execute("DELETE FROM workspace_policies WHERE user_id=?", (user_id,))
        return True
