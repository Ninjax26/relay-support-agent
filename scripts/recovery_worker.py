"""Independent Relay recovery worker for a persistent host with the hosted app environment."""
import argparse
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import hosted_runtime
from supportops.recovery import recover, recovery_status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--once", action="store_true", help="Run one pass for an external timer")
    modes.add_argument("--check", action="store_true", help="Print aggregate status and fail if stale")
    args = parser.parse_args()
    while True:
        try:
            runtime = hosted_runtime()
            if args.check:
                status = recovery_status(runtime.store)
                print(json.dumps(status))
                return 0 if status["healthy"] else 1
            late = recover(runtime)
            if late:
                print("Recovery gap or queue delay reached 45 minutes.", file=sys.stderr, flush=True)
            if args.once:
                return int(late)
        except Exception:
            print("Relay recovery failed. Check worker configuration and database connectivity.",
                  file=sys.stderr, flush=True)
            if args.once or args.check:
                return 2
        time.sleep(60)


if __name__ == "__main__":
    raise SystemExit(main())
