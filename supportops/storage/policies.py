"""Per-workspace policy library and the policy snapshot taken when a run is queued."""
import json
import uuid
from datetime import datetime, timezone



class PoliciesMixin:
    def list_policies(self, user_id, db=None):
        if db is None:
            with self.connect() as connection:
                return self.list_policies(user_id, connection)
        rows = db.execute(
            "SELECT id,title,text FROM workspace_policies WHERE user_id=? ORDER BY created_at,id", (user_id,)
        ).fetchall()
        return [dict(zip(("id", "title", "text"), row)) for row in rows]

    def add_policy(self, user_id, title, text):
        if not isinstance(title, str) or not isinstance(text, str):
            raise ValueError("Provide a policy title and text.")
        title, text = title.strip(), text.strip()
        if not 1 <= len(title) <= 120 or not 1 <= len(text) <= 3000:
            raise ValueError("Use a title of 1–120 characters and policy text of 1–3,000 characters.")
        if "\0" in title or "\0" in text:
            raise ValueError("Upload a UTF-8 text or Markdown policy.")
        try:
            title.encode("utf-8")
            text.encode("utf-8")
        except UnicodeEncodeError:
            raise ValueError("Upload a UTF-8 text or Markdown policy.") from None
        identifier = "POL-" + uuid.uuid4().hex
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            count = db.execute("SELECT COUNT(*) FROM workspace_policies WHERE user_id=?", (user_id,)).fetchone()[0]
            if count >= 12:
                raise ValueError("Your workspace can store up to 12 policies. Remove one to add another.")
            db.execute("INSERT INTO workspace_policies VALUES (?,?,?,?,?)",
                       (identifier, user_id, title, text, datetime.now(timezone.utc).isoformat()))
        return {"id": identifier, "title": title, "text": text}

    def remove_policy(self, user_id, policy_id):
        if not isinstance(policy_id, str):
            raise KeyError("Policy not found")
        with self.connect() as db:
            if db.execute("DELETE FROM workspace_policies WHERE user_id=? AND id=?", (user_id, policy_id)).rowcount != 1:
                raise KeyError("Policy not found")

    def run_policies(self, run_id, db=None):
        if db is None:
            with self.connect() as connection:
                return self.run_policies(run_id, connection)
        row = db.execute("SELECT payload FROM run_policy_snapshots WHERE run_id=?", (run_id,)).fetchone()
        return json.loads(row[0]) if row else []
