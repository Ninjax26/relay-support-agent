"""Run history pages, ownership checks and live-usage accounting."""
import json
import time
import unicodedata

from .base import QueueFull, fold


class HistoryMixin:
    def recent(self):
        with self.connect() as db:
            rows = db.execute("SELECT payload FROM runs ORDER BY created_at DESC LIMIT 30").fetchall()
        return [json.loads(row[0]) for row in rows]

    def page(self, limit=20, before=None, user_id=None, *, status="", query=""):
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        if status not in {"", "awaiting_approval", "approved", "delivery_failed"}:
            raise ValueError("Unknown investigation status")
        if len(query) > 120:
            raise ValueError("Search must be 120 characters or fewer")
        with self.connect() as db:
            filters, params = [], []
            if user_id is not None:
                filters.append("id IN (SELECT run_id FROM run_owners WHERE user_id=?)")
                params.append(user_id)
            if before:
                if user_id is not None:
                    self.require_owner(before, user_id, db)
                cursor = db.execute("SELECT created_at,id FROM runs WHERE id=?", (before,)).fetchone()
                if not cursor:
                    raise KeyError("History cursor not found")
                filters.append("(created_at,id) < (?,?)")
                params.extend(cursor)
            if status == "delivery_failed":
                filters.append("delivery.state='failed'")
            elif status:
                filters.append("json_extract(runs.payload,'$.status')=?")
                params.append(status)
            if query.strip():
                # Fold both sides consistently, including decomposed accents.
                needle = fold(query.strip())
                if self.postgres:
                    if db.connection.info.server_version >= 180000:
                        expression = 'casefold(normalize({}, NFKC) COLLATE "pg_unicode_fast")'
                    else:
                        expression = 'lower(normalize({}, NFKC))'
                        needle = unicodedata.normalize("NFKC", query.strip()).lower()
                    contains = "strpos"
                    matches_invoice = f"""
                        EXISTS (SELECT 1
                            FROM jsonb_array_elements(COALESCE(runs.payload::jsonb->'evidence', '[]'::jsonb)) AS e(record)
                            WHERE record->>'id'='ACCOUNT' AND (
                                strpos({expression.format("record->>'invoice'")}, ?) > 0 OR EXISTS (
                                    SELECT 1 FROM jsonb_array_elements(COALESCE(record->'payments', '[]'::jsonb)) AS p(payment)
                                    WHERE strpos({expression.format("payment->>'invoice'")}, ?) > 0)))"""
                else:
                    matches_invoice = """
                        EXISTS (SELECT 1 FROM json_each(runs.payload, '$.evidence') AS e
                            WHERE json_extract(e.value,'$.id')='ACCOUNT' AND (
                                instr(relay_fold(json_extract(e.value,'$.invoice')), ?) > 0 OR EXISTS (
                                    SELECT 1 FROM json_each(e.value,'$.payments') AS p
                                    WHERE instr(relay_fold(json_extract(p.value,'$.invoice')), ?) > 0)))"""
                    contains, expression = "instr", "relay_fold({})"
                message = expression.format("json_extract(runs.payload,'$.message')")
                invoice = expression.format("json_extract(runs.payload,'$.invoice_snapshot.invoice')")
                filters.append(f"({contains}({message}, ?) > 0 OR {contains}({invoice}, ?) > 0 OR {matches_invoice})")
                params.extend([needle] * 4)
            where = "WHERE " + " AND ".join(filters) if filters else ""
            rows = db.execute(
                f"""SELECT runs.payload, delivery.state FROM runs
                LEFT JOIN ticket_deliveries AS delivery ON delivery.run_id=runs.id
                {where} ORDER BY runs.created_at DESC,runs.id DESC LIMIT ?""",
                (*params, limit + 1),
            ).fetchall()
        items = []
        for row in rows[:limit]:
            run = json.loads(row[0])
            item = {key: run.get(key) for key in ("id", "message", "status", "created_at", "mode", "version", "account_id")}
            item["action"] = (run.get("answer") or {}).get("action")
            item["risk"] = bool(run.get("risk_flags"))
            if row[1]:
                item["delivery_state"] = row[1]
            items.append(item)
        return {"items": items, "next_cursor": items[-1]["id"] if len(rows) > limit else None}

    def stats(self, user_id=None):
        """Case counts by status for the workspace summary strip."""
        scope, params = ("WHERE id IN (SELECT run_id FROM run_owners WHERE user_id=?)", (user_id,)) if user_id else ("", ())
        with self.connect() as db:
            rows = db.execute(f"SELECT json_extract(runs.payload,'$.status'), COUNT(*) FROM runs {scope} "
                              "GROUP BY json_extract(runs.payload,'$.status')", params).fetchall()
        counts = {status: count for status, count in rows}
        return {"total": sum(counts.values()), "by_status": counts}

    def require_owner(self, run_id, user_id, db=None):
        if db is None:
            with self.connect() as connection:
                return self.require_owner(run_id, user_id, connection)
        row = db.execute("SELECT 1 FROM run_owners WHERE run_id=? AND user_id=?", (run_id, user_id)).fetchone()
        if not row:
            raise KeyError("Run not found")

    def record_usage(self, db, user_id, mode):
        now = int(time.time())
        db.execute("DELETE FROM usage_windows WHERE started<=?", (now - 86400,))
        total, live = db.execute(
            "SELECT COUNT(*),COUNT(CASE WHEN mode='live' THEN 1 END) FROM usage_windows WHERE user_id=?",
            (user_id,),
        ).fetchone()
        global_total = db.execute("SELECT COUNT(*) FROM usage_windows").fetchone()[0]
        if global_total >= 500:
            raise QueueFull("Relay reached its daily investigation limit.")
        if total >= 25 or (mode == "live" and live >= 3):
            raise QueueFull("You reached your daily investigation limit.")
        if mode == "live":
            daily = db.execute("SELECT COUNT(*) FROM usage_windows WHERE mode='live'").fetchone()[0]
            if daily >= self.daily_live_limit:
                raise QueueFull("Relay reached its daily live investigation limit. Demo investigations are available.")
        db.execute("INSERT INTO usage_windows VALUES (?,?,?)", (user_id, mode, now))
