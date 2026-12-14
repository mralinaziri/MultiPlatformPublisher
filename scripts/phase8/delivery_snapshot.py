"""Read-only snapshot of the delivery state, for the phase-8 audit.

The script answers "what is in the database right now?" without writing
anything and without touching the network:

* schema version and the migration rows;
* how many bots, destinations, cooperation groups and deliveries exist;
* how many cooperation membership checks were recorded;
* whether cooperation groups leak into customer forwarding
  (``separation.clean`` is true when no cooperation group shares its
  ``external_id`` with a destination).

The database is opened with ``mode=ro`` so a live engine keeps running while
the snapshot is taken.

Usage::

    python scripts/phase8/delivery_snapshot.py
    python scripts/phase8/delivery_snapshot.py --db "C:/path/to/mpp.db" --json-out out.json
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from mpp.database.migrations import SCHEMA_VERSION  # noqa: E402

DEFAULT_DB = ROOT / "data" / "mpp.db"


def _count(conn: sqlite3.Connection, table: str) -> int:
    return int(conn.execute(f"select count(*) from {table}").fetchone()[0])


def snapshot(db_path: Path) -> dict:
    if not db_path.exists():
        raise SystemExit(f"database not found: {db_path}")
    conn = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
    try:
        applied = [
            {"version": row[0], "name": row[1], "applied_at": row[2]}
            for row in conn.execute(
                "select version, name, applied_at from schema_migrations order by version"
            )
        ]
        tables = {
            row[0]
            for row in conn.execute("select name from sqlite_master where type='table'")
        }
        data = {
            "db": str(db_path),
            "schema_target": SCHEMA_VERSION,
            "schema_applied": applied[-1]["version"] if applied else 0,
            "migrations_after_target": [
                row["version"] for row in applied if row["version"] > SCHEMA_VERSION
            ],
            "bots": _count(conn, "bots"),
            "accounts": _count(conn, "accounts"),
            "destinations": _count(conn, "destinations"),
            "destinations_active": int(
                conn.execute(
                    "select count(*) from destinations "
                    "where enabled=1 and blocked_at is null"
                ).fetchone()[0]
            ),
            "sources": _count(conn, "sources"),
            "deliveries": _count(conn, "deliveries"),
            "coop_groups": _count(conn, "coop_groups"),
            "coop_helpers": _count(conn, "coop_helpers"),
            "coop_tasks": _count(conn, "coop_tasks"),
            "helper_tasks": _count(conn, "helper_tasks") if "helper_tasks" in tables else 0,
        }
        data["membership_checks"] = int(
            conn.execute(
                "select count(distinct group_id) from coop_group_bots "
                "where checked_at is not null"
            ).fetchone()[0]
        )
        # A cooperation group may also sit in ``destinations`` as a legacy
        # help-pool row (``helper_pool = 1``); that is history, not a breach.
        # The breach is a cooperation group that became a *customer* group.
        violations = [
            row[0]
            for row in conn.execute(
                "select id from destinations "
                "where customer_id is not null and ("
                "  helper_pool = 1 or external_id in "
                "  (select external_id from coop_groups))"
            )
        ]
        data["separation"] = {
            "clean": not violations,
            "violation_destination_ids": violations[:20],
            "violations": len(violations),
            "cooperation_pool_destinations": int(
                conn.execute(
                    "select count(*) from destinations where helper_pool = 1"
                ).fetchone()[0]
            ),
            "customer_owned_destinations": int(
                conn.execute(
                    "select count(*) from destinations where customer_id is not null"
                ).fetchone()[0]
            ),
        }
        return data
    finally:
        conn.close()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default=str(DEFAULT_DB), help="database file (read-only)")
    parser.add_argument("--json-out", default="", help="write the snapshot as JSON")
    args = parser.parse_args()

    data = snapshot(Path(args.db))
    text = json.dumps(data, ensure_ascii=False, indent=1)
    print(text)
    if args.json_out:
        Path(args.json_out).write_text(text + "\n", encoding="utf-8")
        print(f"\njson written to {args.json_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
