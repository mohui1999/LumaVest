"""SQLite schema migrations for the local LumaVest database."""

from __future__ import annotations

import re
import sqlite3
import sys
from pathlib import Path

_RESOURCE_ROOT = Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parents[2]))
MIGRATIONS_DIR = _RESOURCE_ROOT / "lumavest" / "db" / "migrations"


class SchemaInvariantError(RuntimeError):
    """The initialized database does not satisfy this build's schema contract."""


def validate_version_bootstrap(conn: sqlite3.Connection) -> None:
    """Reject a damaged version row before the base schema can recreate it.

    Fresh databases and pre-versioning databases have no ``schema_meta`` table
    and remain eligible for normal initialization. An existing metadata table
    without its version row is treated as corruption, not as a fresh install.
    """
    meta_exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_meta'"
    ).fetchone()
    if not meta_exists:
        return
    version_exists = conn.execute(
        "SELECT 1 FROM schema_meta WHERE key='schema_version'"
    ).fetchone()
    if not version_exists:
        raise SchemaInvariantError(
            "database schema invariant failed: schema_version is missing from existing schema_meta"
        )


def apply(conn: sqlite3.Connection) -> int:
    """Apply numbered SQL migrations once and return the current version."""
    conn.execute(
        "CREATE TABLE IF NOT EXISTS schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL, "
        "updated_at TEXT NOT NULL DEFAULT (datetime('now')))"
    )
    row = conn.execute("SELECT value FROM schema_meta WHERE key='schema_version'").fetchone()
    try:
        current = int(row[0]) if row else 1
    except (TypeError, ValueError) as exc:
        raise SchemaInvariantError(
            "database schema invariant failed: schema_version is not an integer"
        ) from exc
    files = sorted(MIGRATIONS_DIR.glob("[0-9][0-9][0-9]_*.sql"))
    for path in files:
        version = int(re.match(r"(\d{3})_", path.name).group(1))
        if version <= current:
            continue
        _apply_script(conn, path.read_text(encoding="utf-8"))
        conn.execute(
            "INSERT INTO schema_meta(key,value) VALUES('schema_version',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=datetime('now')",
            (str(version),),
        )
        current = version
    return current


def validate(conn: sqlite3.Connection, schema_sql: str) -> int:
    """Fail closed unless the migrated database matches the bundled schema contract.

    The expected contract is derived from this build's base schema and numbered
    migrations, so adding a required table or column does not require a second,
    manually maintained list. Extra database columns/tables remain compatible.
    """
    expected = sqlite3.connect(":memory:")
    try:
        expected.executescript(schema_sql)
        expected_version = apply(expected)
        actual_version_row = conn.execute(
            "SELECT value FROM schema_meta WHERE key='schema_version'"
        ).fetchone()
        if actual_version_row is None:
            raise SchemaInvariantError("database schema invariant failed: schema_version is missing")
        try:
            actual_version = int(actual_version_row[0])
        except (TypeError, ValueError) as exc:
            raise SchemaInvariantError(
                "database schema invariant failed: schema_version is not an integer"
            ) from exc

        issues: list[str] = []
        if actual_version != expected_version:
            issues.append(
                f"schema_version expected {expected_version}, found {actual_version}"
            )

        expected_tables = {
            row[0] for row in expected.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        actual_tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        missing_tables = expected_tables - actual_tables
        if missing_tables:
            issues.append("missing tables: " + ", ".join(sorted(missing_tables)))

        missing_columns: list[str] = []
        for table in sorted(expected_tables & actual_tables):
            expected_columns = {
                row[1] for row in expected.execute(f'PRAGMA table_info("{table}")')
            }
            actual_columns = {
                row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')
            }
            missing_columns.extend(
                f"{table}.{column}" for column in sorted(expected_columns - actual_columns)
            )
        if missing_columns:
            issues.append("missing columns: " + ", ".join(missing_columns))

        expected_indexes = {
            row[0]: _normalize_index_sql(row[1])
            for row in expected.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
            )
        }
        actual_indexes = {
            row[0]: _normalize_index_sql(row[1])
            for row in conn.execute(
                "SELECT name, sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL"
            )
        }
        missing_indexes = expected_indexes.keys() - actual_indexes.keys()
        if missing_indexes:
            issues.append("missing indexes: " + ", ".join(sorted(missing_indexes)))
        mismatched_indexes = sorted(
            name for name in expected_indexes.keys() & actual_indexes.keys()
            if expected_indexes[name] != actual_indexes[name]
        )
        if mismatched_indexes:
            issues.append("index definitions differ: " + ", ".join(mismatched_indexes))

        if issues:
            raise SchemaInvariantError("database schema invariant failed: " + "; ".join(issues))
        return actual_version
    finally:
        expected.close()


def _normalize_index_sql(sql: str) -> str:
    """Normalize harmless SQL formatting while preserving index semantics."""
    return " ".join(sql.rstrip(";").lower().split())


def _apply_script(conn: sqlite3.Connection, script: str) -> None:
    """Run simple numbered migrations while tolerating already-added columns.

    The base schema can legitimately contain a column introduced by a newer
    checkout than the recorded migration version. SQLite has no portable
    ``ALTER TABLE ... ADD COLUMN IF NOT EXISTS``; treating only duplicate
    column errors as idempotent keeps upgrades safe without hiding real SQL
    failures.
    """
    for statement in (part.strip() for part in script.split(';')):
        if not statement:
            continue
        try:
            conn.execute(statement)
        except sqlite3.OperationalError as exc:
            if 'duplicate column name:' not in str(exc).lower():
                raise
