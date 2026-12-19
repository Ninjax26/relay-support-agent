"""Connection handling, schema setup and run persistence shared by every store mixin."""
import json
import unicodedata
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from contextlib import contextmanager


DEFAULT_DB = Path(__file__).resolve().parent.parent.parent / "data/supportops.sqlite3"



def fold(value):
    """NFKC-normalise and case-fold text for case-insensitive search."""
    return unicodedata.normalize("NFKC", value).casefold() if isinstance(value, str) else value


class QueueFull(RuntimeError):
    pass


class LeaseLost(RuntimeError):
    pass


class CancelRequested(RuntimeError):
    pass


class StoreBase:
    def __init__(self, path=DEFAULT_DB, daily_live_limit=8, database_url=None):
        self.postgres = None
        if database_url:
            from ..database import PostgresDatabase

            self.postgres = PostgresDatabase(database_url)
        self.path = str(path)
        self.daily_live_limit = daily_live_limit
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""CREATE TABLE IF NOT EXISTS runs (id TEXT PRIMARY KEY, created_at TEXT NOT NULL, payload TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS recovery_outcome (
                singleton INTEGER PRIMARY KEY, failed INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS recovery_passes (
                completed_at BIGINT PRIMARY KEY, gap_seconds BIGINT, queued_seconds BIGINT, delivery_seconds BIGINT);
            CREATE TABLE IF NOT EXISTS tickets (id TEXT PRIMARY KEY, run_id TEXT UNIQUE NOT NULL, action TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS jobs (run_id TEXT PRIMARY KEY, state TEXT NOT NULL, owner TEXT, lease_until REAL,
            request_key TEXT UNIQUE NOT NULL, fingerprint TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS agent_checkpoints (run_id TEXT PRIMARY KEY, revision INTEGER NOT NULL, checksum TEXT NOT NULL, state TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS resume_requests (request_key TEXT PRIMARY KEY, run_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS ticket_deliveries (
                ticket_id TEXT PRIMARY KEY, run_id TEXT UNIQUE NOT NULL, destination TEXT NOT NULL,
                idempotency_key TEXT UNIQUE NOT NULL, payload TEXT NOT NULL, state TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, cycle_attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt REAL NOT NULL DEFAULT 0, owner TEXT, lease_until REAL,
                external_id TEXT, error_code TEXT, updated_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS delivery_ready ON ticket_deliveries(destination,state,next_attempt);
            CREATE INDEX IF NOT EXISTS jobs_state ON jobs(state, lease_until);
            CREATE INDEX IF NOT EXISTS runs_recent ON runs(created_at DESC, id DESC);
            CREATE TABLE IF NOT EXISTS run_owners (run_id TEXT PRIMARY KEY REFERENCES runs(id), user_id TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS owner_runs ON run_owners(user_id,run_id);
            CREATE TABLE IF NOT EXISTS usage_windows (user_id TEXT NOT NULL, mode TEXT NOT NULL, started BIGINT NOT NULL);
            CREATE INDEX IF NOT EXISTS usage_start ON usage_windows(started);
            CREATE TABLE IF NOT EXISTS workspace_policies (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS policies_owner ON workspace_policies(user_id,created_at,id);
            CREATE TABLE IF NOT EXISTS run_policy_snapshots (run_id TEXT PRIMARY KEY REFERENCES runs(id), payload TEXT NOT NULL);""")

    @contextmanager
    def connect(self):
        if self.postgres:
            with self.postgres.connect() as db:
                yield db
            return
        db = sqlite3.connect(self.path, timeout=10)
        # SQLite's lower() only folds ASCII; search uses the same Unicode folding as Python.
        db.create_function("relay_fold", 1, fold, deterministic=True)
        try:
            with db:
                yield db
        finally:
            db.close()

    def save(self, run):
        run = {**run, "id": uuid.uuid4().hex, "created_at": datetime.now(timezone.utc).isoformat()}
        with self.connect() as db:
            db.execute("INSERT INTO runs VALUES (?, ?, ?)", (run["id"], run["created_at"], json.dumps(run)))
        return run

    def get(self, run_id):
        with self.connect() as db:
            row = db.execute("""SELECT runs.payload,d.state,d.attempts,d.cycle_attempts,d.next_attempt,d.external_id,d.error_code,d.updated_at
                                FROM runs LEFT JOIN ticket_deliveries d ON d.run_id=runs.id WHERE runs.id=?""", (run_id,)).fetchone()
        if not row:
            raise KeyError("Run not found")
        run = json.loads(row[0])
        if row[1] is not None:
            run["ticket_delivery"] = dict(zip(("state", "attempts", "cycle_attempts", "next_attempt", "external_id", "error_code", "updated_at"), row[1:]))
        return run

    @staticmethod
    def _update(db, run, changes):
        run.update(changes)
        run["version"] = run.get("version", 0) + 1
        run["updated_at"] = datetime.now(timezone.utc).isoformat()
        db.execute("UPDATE runs SET payload=? WHERE id=?", (json.dumps(run), run["id"]))
        return run
