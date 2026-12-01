"""Read-only, payload-free inventory for retiring legacy worker recovery."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from typing import Any

_REQUIRED_COLUMNS = {
    "agent_execution_tasks": {"status", "run_id"},
    "lasp_tasks": {"task_id", "run_id", "status"},
    "run_checkpoints": {"run_id", "step"},
}
_OPTIONAL_STATUS_TABLES = {
    "agent_runs": {"run_id", "status"},
    "lasp_run_attempts": {"status"},
}
_STATUS_VALUES = {
    "agent_execution_tasks": (
        "pending",
        "running",
        "completed",
        "failed",
        "cancelled",
        "timed_out",
        "lost",
        "other",
    ),
    "lasp_tasks": (
        "accepted",
        "running",
        "awaiting_user",
        "awaiting_approval",
        "awaiting_execution",
        "completed",
        "failed",
        "cancelled",
        "timeout",
        "expired",
        "interrupted",
        "other",
    ),
    "run_checkpoints": (
        "running",
        "awaiting_execution",
        "awaiting_confirmation",
        "clarify",
        "config_required",
        "failed",
        "done",
        "other",
    ),
    "agent_runs": ("running", "done", "failed", "aborted", "other"),
    "lasp_run_attempts": (
        "starting",
        "running",
        "awaiting_execution",
        "awaiting_confirmation",
        "completed",
        "failed",
        "cancelled",
        "interrupted",
        "other",
    ),
}
_ACTIVE_EXECUTION_STATUSES = ("pending", "running")


class InventoryError(ValueError):
    """The database cannot safely support a complete inventory."""


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    # Table names come only from the fixed allow-lists above.
    return {str(row[1]) for row in connection.execute(f'PRAGMA table_info("{table}")')}


def _validate_schema(connection: sqlite3.Connection) -> set[str]:
    tables = {
        str(row[0])
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")
    }
    for table, required in _REQUIRED_COLUMNS.items():
        if table not in tables:
            raise InventoryError(f"required table is missing: {table}")
        missing = required - _columns(connection, table)
        if missing:
            raise InventoryError(
                f"required columns are missing from {table}: {', '.join(sorted(missing))}"
            )

    for table, required in _OPTIONAL_STATUS_TABLES.items():
        if table not in tables:
            continue
        missing = required - _columns(connection, table)
        if missing:
            raise InventoryError(
                f"required columns are missing from optional table {table}: "
                f"{', '.join(sorted(missing))}"
            )
    return tables


def _status_counts(
    connection: sqlite3.Connection, table: str, status_column: str
) -> dict[str, int]:
    counts = {status: 0 for status in _STATUS_VALUES[table]}
    rows = connection.execute(
        f'SELECT "{status_column}", COUNT(*) FROM "{table}" GROUP BY "{status_column}"'
    )
    for status_value, count in rows:
        status = str(status_value or "other")
        if status not in counts or status == "other":
            status = "other"
        counts[status] += int(count)
    return counts


def _legacy_nonterminal_run_count(
    connection: sqlite3.Connection, tables: set[str]
) -> int:
    sources = [
        "SELECT run_id FROM run_checkpoints WHERE COALESCE(step, '') <> 'done'",
    ]
    if "agent_runs" in tables:
        sources.append(
            "SELECT run_id FROM agent_runs WHERE COALESCE(status, '') <> 'done'"
        )
    query = " UNION ".join(sources)
    row = connection.execute(
        f"""
        SELECT COUNT(*)
          FROM ({query}) AS legacy
         WHERE legacy.run_id IS NOT NULL
           AND legacy.run_id <> ''
           AND NOT EXISTS (
               SELECT 1 FROM lasp_tasks AS protocol
                WHERE protocol.run_id = legacy.run_id
           )
        """
    ).fetchone()
    return int(row[0])


def _unmapped_execution_status_counts(
    connection: sqlite3.Connection,
) -> dict[str, int]:
    """Count statuses for execution tasks without a LASP run mapping."""
    counts = {status: 0 for status in _STATUS_VALUES["agent_execution_tasks"]}
    rows = connection.execute(
        """
        SELECT execution.status, COUNT(*)
          FROM agent_execution_tasks AS execution
         WHERE execution.run_id IS NULL
            OR execution.run_id = ''
            OR NOT EXISTS (
                   SELECT 1 FROM lasp_tasks AS protocol
                    WHERE protocol.run_id = execution.run_id
               )
         GROUP BY execution.status
        """
    )
    for status_value, count in rows:
        status = str(status_value or "other")
        if status not in counts or status == "other":
            status = "other"
        counts[status] += int(count)
    return counts


def inventory(database: str | Path) -> dict[str, Any]:
    """Return status aggregates only; never select payload or identifier values."""
    try:
        path = Path(database).expanduser().resolve(strict=True)
        uri = f"{path.as_uri()}?mode=ro"
        with closing(sqlite3.connect(uri, uri=True, timeout=5)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA query_only=ON")
            # Keep schema validation and all counters on one consistent snapshot.
            connection.execute("BEGIN")
            tables = _validate_schema(connection)

            status_counts = {
                "agent_execution_tasks": _status_counts(
                    connection, "agent_execution_tasks", "status"
                ),
                "lasp_tasks": _status_counts(connection, "lasp_tasks", "status"),
                "run_checkpoints": _status_counts(connection, "run_checkpoints", "step"),
            }
            for table in _OPTIONAL_STATUS_TABLES:
                if table in tables:
                    status_counts[table] = _status_counts(connection, table, "status")

            unmapped_total = connection.execute(
                """
                SELECT COUNT(*)
                  FROM agent_execution_tasks AS execution
                 WHERE execution.run_id IS NULL
                    OR execution.run_id = ''
                    OR NOT EXISTS (
                           SELECT 1 FROM lasp_tasks AS protocol
                            WHERE protocol.run_id = execution.run_id
                       )
                """
            ).fetchone()[0]
            unmapped_status_counts = _unmapped_execution_status_counts(connection)
            unmapped_active = connection.execute(
                """
                SELECT COUNT(*)
                  FROM agent_execution_tasks AS execution
                 WHERE execution.status IN (?, ?)
                   AND (
                       execution.run_id IS NULL
                       OR execution.run_id = ''
                       OR NOT EXISTS (
                           SELECT 1 FROM lasp_tasks AS protocol
                            WHERE protocol.run_id = execution.run_id
                       )
                   )
                """,
                _ACTIVE_EXECUTION_STATUSES,
            ).fetchone()[0]
            duplicate_mappings = connection.execute(
                """
                SELECT COUNT(*)
                  FROM (
                      SELECT run_id
                        FROM lasp_tasks
                       WHERE run_id IS NOT NULL AND run_id <> ''
                       GROUP BY run_id
                      HAVING COUNT(DISTINCT task_id) > 1
                  )
                """
            ).fetchone()[0]
            recoverable_checkpoints = connection.execute(
                """
                SELECT COUNT(*)
                  FROM run_checkpoints AS checkpoint
                 WHERE COALESCE(checkpoint.step, '') <> 'done'
                   AND NOT EXISTS (
                       SELECT 1 FROM lasp_tasks AS protocol
                        WHERE protocol.run_id = checkpoint.run_id
                   )
                """
            ).fetchone()[0]
            nonterminal_runs = _legacy_nonterminal_run_count(connection, tables)
    except InventoryError:
        raise
    except (OSError, sqlite3.Error):
        # SQLite exceptions may include paths or SQL details; keep diagnostics safe.
        raise InventoryError("unable to inspect database in read-only mode") from None

    return {
        "schemaVersion": 3,
        "statusCounts": status_counts,
        "unmappedExecutionTasks": int(unmapped_total),
        "unmappedExecutionTaskStatusCounts": unmapped_status_counts,
        "unmappedActiveExecutionTasks": int(unmapped_active),
        "duplicateRunMappings": int(duplicate_mappings),
        "legacyRecoverableCheckpoints": int(recoverable_checkpoints),
        "legacyNonterminalRuns": int(nonterminal_runs),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database",
        required=True,
        type=Path,
        help="explicit SQLite database file to inspect (opened read-only)",
    )
    args = parser.parse_args(argv)
    try:
        result = inventory(args.database)
    except InventoryError as error:
        print(f"legacy drain inventory: {error}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
