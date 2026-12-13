"""Disposable signed-in Relay server for browser regression checks (127.0.0.1 only, temporary SQLite).

Run `python3 scripts/serve_qa.py`, then `node tests/browser_regressions.cjs` in another terminal.
"""
import os
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from server import create_server  # noqa: E402
from supportops.store import Store  # noqa: E402

PORT = int(os.environ.get("RELAY_QA_PORT", "18429"))

with TemporaryDirectory(prefix="relay-qa-") as directory:
    server = create_server(PORT, store=Store(str(Path(directory) / "qa.sqlite3")),
                           public_origin=f"http://127.0.0.1:{PORT}", start_workers=False)
    server.request_worker = True
    print(f"Relay QA server on http://127.0.0.1:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
