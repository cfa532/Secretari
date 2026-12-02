"""Read the private usage ledger without starting the API or loading credentials."""

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from services.usage import summarize


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["usage"])
    parser.add_argument("--database", type=Path, default=Path(__file__).resolve().parent / ".data" / "usage.sqlite3")
    parser.add_argument("--since", help="ISO date or timestamp; dates without a zone use UTC")
    args = parser.parse_args()
    since = None
    if args.since:
        try:
            stamp = datetime.fromisoformat(args.since)
            since = stamp.replace(tzinfo=timezone.utc).isoformat() if stamp.tzinfo is None else stamp.astimezone(timezone.utc).isoformat()
        except ValueError:
            parser.error("--since must be an ISO date or timestamp")
    try:
        result = summarize(args.database, since)
    except Exception as exc:
        parser.exit(1, f"Cannot read usage database ({type(exc).__name__}). Check its path and permissions.\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
