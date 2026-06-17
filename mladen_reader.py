from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from psycopg2.extras import RealDictCursor


SLOT_MINUTES = 15
SLOT_HOURS = SLOT_MINUTES / 60.0
GOOD_QUALITY = 0
DEFAULT_OBJECT_PATH = "P0104H01/CMU001"
DISCOVERED_OBJECT_PATH = "P0001H01/CMU001"
WATT_SCALE_THRESHOLD = 1000.0
WATTS_PER_KW = 1000.0
POWER_TOPIC_CANDIDATES = ("ChargePower", "Ptot")
SOC_TOPIC = "StorageSOC"
RATED_CAPACITY_TOPIC = "RatedCapacity"
RATED_POWER_TOPIC = "RatedPower"
DEFAULT_IDLE_THRESHOLD_KW = 1.0


@dataclass(frozen=True)
class SlotRecord:
    slot_start_utc: datetime
    charge_kwh: float
    discharge_kwh: float
    charge_kw: float
    discharge_kw: float
    soc_pct: float | None
    quality_ok: bool


def read_mladen_operation(
    conn,
    start_date: date,
    end_date: date,
    object_path: str = DEFAULT_OBJECT_PATH,
    idle_threshold_kw: float = DEFAULT_IDLE_THRESHOLD_KW,
) -> list[SlotRecord]:
    if end_date < start_date:
        raise ValueError("end_date must be greater than or equal to start_date.")
    if idle_threshold_kw < 0:
        raise ValueError("idle_threshold_kw must be non-negative.")

    resolved_path = _resolve_object_path(conn, object_path.strip("/"))
    power_topic = _pick_existing_topic(conn, resolved_path, POWER_TOPIC_CANDIDATES)
    if power_topic is None:
        return _empty_slots(start_date, end_date)
    power_value_scale = _power_value_scale(conn, f"{resolved_path}/{power_topic}")

    start_utc = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end_utc = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
    power_rows = _fetch_rows(conn, f"{resolved_path}/{power_topic}", start_utc, end_utc)
    soc_rows = _fetch_rows(conn, f"{resolved_path}/{SOC_TOPIC}", start_utc, end_utc)

    power_by_slot: dict[datetime, list[float]] = {}
    for row in power_rows:
        ts = _as_utc(row["tmstamp"])
        if start_utc <= ts < end_utc and row["quality"] == GOOD_QUALITY and row["value"] is not None:
            power_by_slot.setdefault(_floor_to_slot(ts), []).append(float(row["value"]) / power_value_scale)

    soc_by_slot: dict[datetime, float] = {}
    for row in soc_rows:
        ts = _as_utc(row["tmstamp"])
        if start_utc <= ts < end_utc and row["quality"] == GOOD_QUALITY and row["value"] is not None:
            soc_by_slot[_floor_to_slot(ts)] = float(row["value"])

    records: list[SlotRecord] = []
    slot = start_utc
    while slot < end_utc:
        values = power_by_slot.get(slot, [])
        if values:
            avg_net_kw = sum(values) / len(values)
            if abs(avg_net_kw) < idle_threshold_kw:
                # 1 kW filters the persistent near-zero PCS/self-consumption noise
                # seen as about 0.07 kWh discharge per 15-minute slot on 2026-06-09.
                charge_kw = discharge_kw = charge_kwh = discharge_kwh = 0.0
            else:
                charge_kw = sum(max(value, 0.0) for value in values) / len(values)
                discharge_kw = sum(max(-value, 0.0) for value in values) / len(values)
                charge_kwh = charge_kw * SLOT_HOURS
                discharge_kwh = discharge_kw * SLOT_HOURS
            quality_ok = True
        else:
            charge_kw = discharge_kw = charge_kwh = discharge_kwh = 0.0
            quality_ok = False

        records.append(
            SlotRecord(
                slot_start_utc=slot,
                charge_kwh=charge_kwh,
                discharge_kwh=discharge_kwh,
                charge_kw=charge_kw,
                discharge_kw=discharge_kw,
                soc_pct=soc_by_slot.get(slot),
                quality_ok=quality_ok,
            )
        )
        slot += timedelta(minutes=SLOT_MINUTES)

    return records


def read_mladen_battery_metadata(
    conn,
    object_path: str = DEFAULT_OBJECT_PATH,
) -> dict[str, float | str | None]:
    resolved_path = _resolve_object_path(conn, object_path.strip("/"))
    return {
        "object_path": resolved_path,
        "rated_capacity": _fetch_latest_value(conn, f"{resolved_path}/{RATED_CAPACITY_TOPIC}"),
        "rated_power": _fetch_latest_value(conn, f"{resolved_path}/{RATED_POWER_TOPIC}"),
    }


def _resolve_object_path(conn, object_path: str) -> str:
    if _path_has_rows(conn, object_path):
        return object_path
    if object_path == DEFAULT_OBJECT_PATH and _path_has_rows(conn, DISCOVERED_OBJECT_PATH):
        return DISCOVERED_OBJECT_PATH
    return object_path


def _path_has_rows(conn, object_path: str) -> bool:
    with conn.cursor() as cur:
        cur.execute("SELECT 1 FROM public.archive WHERE topic LIKE %s LIMIT 1", (f"{object_path}/%",))
        return cur.fetchone() is not None


def _pick_existing_topic(conn, object_path: str, candidates: tuple[str, ...]) -> str | None:
    with conn.cursor() as cur:
        for suffix in candidates:
            cur.execute("SELECT 1 FROM public.archive WHERE topic = %s LIMIT 1", (f"{object_path}/{suffix}",))
            if cur.fetchone() is not None:
                return suffix
    return None


def _fetch_rows(conn, topic: str, start_utc: datetime, end_utc: datetime) -> list[dict[str, Any]]:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT tmstamp, value, quality
            FROM public.archive
            WHERE topic = %s
              AND tmstamp >= %s
              AND tmstamp < %s
            ORDER BY tmstamp ASC
            """,
            (topic, _naive_utc(start_utc), _naive_utc(end_utc)),
        )
        return list(cur.fetchall())


def _fetch_latest_value(conn, topic: str) -> float | None:
    with conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(
            """
            SELECT value
            FROM public.archive
            WHERE topic = %s
              AND quality = %s
              AND value IS NOT NULL
            ORDER BY tmstamp DESC
            LIMIT 1
            """,
            (topic, GOOD_QUALITY),
        )
        row = cur.fetchone()
    if not row:
        return None
    return float(row["value"] if isinstance(row, dict) else row[0])


def _power_value_scale(conn, topic: str) -> float:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT MAX(ABS(value))
            FROM public.archive
            WHERE topic = %s
              AND quality = %s
              AND value IS NOT NULL
            """,
            (topic, GOOD_QUALITY),
        )
        row = cur.fetchone()
    max_abs = row[0] if row else None
    if max_abs is not None and float(max_abs) >= WATT_SCALE_THRESHOLD:
        return WATTS_PER_KW
    return 1.0


def _empty_slots(start_date: date, end_date: date) -> list[SlotRecord]:
    start_utc = datetime.combine(start_date, time.min, tzinfo=timezone.utc)
    end_utc = datetime.combine(end_date + timedelta(days=1), time.min, tzinfo=timezone.utc)
    records: list[SlotRecord] = []
    slot = start_utc
    while slot < end_utc:
        records.append(
            SlotRecord(
                slot_start_utc=slot,
                charge_kwh=0.0,
                discharge_kwh=0.0,
                charge_kw=0.0,
                discharge_kw=0.0,
                soc_pct=None,
                quality_ok=False,
            )
        )
        slot += timedelta(minutes=SLOT_MINUTES)
    return records


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _naive_utc(value: datetime) -> datetime:
    return value.astimezone(timezone.utc).replace(tzinfo=None)


def _floor_to_slot(value: datetime) -> datetime:
    value = value.astimezone(timezone.utc)
    minute = (value.minute // SLOT_MINUTES) * SLOT_MINUTES
    return value.replace(minute=minute, second=0, microsecond=0)
