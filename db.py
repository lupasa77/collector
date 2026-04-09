from __future__ import annotations

from datetime import datetime
from typing import Any

import psycopg2
from psycopg2 import sql
from psycopg2.extras import RealDictCursor, execute_values

from config import Config


def create_connection(config: Config):
    return psycopg2.connect(
        host=config.db_host,
        port=config.db_port,
        dbname=config.db_name,
        user=config.db_user,
        password=config.db_password,
        connect_timeout=10,
        options="-c timezone=UTC",
    )


def try_acquire_advisory_lock(conn, lock_key: int) -> bool:
    query = "SELECT pg_try_advisory_lock(%s);"
    with conn.cursor() as cur:
        cur.execute(query, (lock_key,))
        return bool(cur.fetchone()[0])


def release_advisory_lock(conn, lock_key: int) -> bool:
    query = "SELECT pg_advisory_unlock(%s);"
    with conn.cursor() as cur:
        cur.execute(query, (lock_key,))
        return bool(cur.fetchone()[0])


def create_run(conn, collector_name: str, started_at: datetime) -> int:
    query = """
        INSERT INTO collector_runs (collector_name, started_at, status, rows_inserted)
        VALUES (%s, %s, %s, %s)
        RETURNING id;
    """
    with conn.cursor() as cur:
        cur.execute(query, (collector_name, started_at, "running", 0))
        run_id = cur.fetchone()[0]
    return run_id


def finish_run(
    conn,
    run_id: int,
    finished_at: datetime,
    status: str,
    rows_inserted: int,
    error_message: str | None,
) -> None:
    query = """
        UPDATE collector_runs
        SET finished_at = %s,
            status = %s,
            rows_inserted = %s,
            error_message = %s
        WHERE id = %s;
    """
    with conn.cursor() as cur:
        cur.execute(query, (finished_at, status, rows_inserted, error_message, run_id))


def fetch_source_rows(
    conn,
    source_table: str,
    business_fields: list[str],
    window_start: datetime,
    window_end: datetime,
) -> list[dict[str, Any]]:
    columns = ["time_slot", *business_fields, "created_at", "updated_at"]
    query = sql.SQL(
        """
        SELECT {columns}
        FROM {table}
        WHERE time_slot >= %s
          AND time_slot <= %s
        ORDER BY time_slot ASC, updated_at ASC NULLS LAST, created_at ASC NULLS LAST;
        """
    ).format(
        columns=sql.SQL(", ").join(sql.Identifier(col) for col in columns),
        table=sql.Identifier(source_table),
    )
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, (window_start, window_end))
        return list(cur.fetchall())


def fetch_latest_history_for_slots(
    conn,
    history_table: str,
    business_fields: list[str],
    time_slots: list[datetime],
) -> list[dict[str, Any]]:
    if not time_slots:
        return []

    columns = ["time_slot", *business_fields, "source_created_at", "source_updated_at"]
    query = sql.SQL(
        """
        SELECT DISTINCT ON (time_slot) {columns}
        FROM {table}
        WHERE time_slot = ANY(%s)
        ORDER BY time_slot ASC, captured_at DESC, id DESC;
        """
    ).format(
        columns=sql.SQL(", ").join(sql.Identifier(col) for col in columns),
        table=sql.Identifier(history_table),
    )
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, (time_slots,))
        return list(cur.fetchall())


def insert_history_rows(
    conn,
    history_table: str,
    business_fields: list[str],
    rows: list[dict[str, Any]],
) -> int:
    if not rows:
        return 0

    columns = [
        "captured_at",
        "source_created_at",
        "source_updated_at",
        "time_slot",
        *business_fields,
        "row_fingerprint",
    ]
    values = [
        tuple(row.get(col) for col in columns)
        for row in rows
    ]

    insert_query = sql.SQL("INSERT INTO {table} ({columns}) VALUES %s").format(
        table=sql.Identifier(history_table),
        columns=sql.SQL(", ").join(sql.Identifier(col) for col in columns),
    )

    with conn.cursor() as cur:
        execute_values(
            cur,
            insert_query.as_string(conn),
            values,
            page_size=1000,
        )
    return len(values)
