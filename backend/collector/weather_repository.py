from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _parse_json(text: Any) -> dict[str, Any]:
    try:
        return json.loads(str(text or "{}"))
    except (TypeError, ValueError):
        return {}


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        normalized = str(value).replace("Z", "+00:00")
        return datetime.fromisoformat(normalized)
    except ValueError:
        pass
    for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value), pattern)
        except ValueError:
            continue
    return None


def _is_recent(value: str | None, delta: timedelta) -> bool:
    parsed = _parse_time(value)
    if parsed is None:
        return False
    return parsed >= datetime.now() - delta


def save_current_snapshot(
    db_path: str,
    *,
    city: str,
    city_id: str,
    observed_at: str,
    temperature: int,
    feels_like: int,
    weather_text: str,
    wind_dir: str,
    wind_speed: int,
    wind_scale: int,
    humidity: int,
    visibility: int,
    aqi: int,
    category: str,
    source_payload: dict[str, Any],
) -> None:
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO collected_weather_current (
                city, city_id, observed_at, temperature, feels_like,
                weather_text, wind_dir, wind_speed, wind_scale,
                humidity, visibility, aqi, category, source_payload, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(city, observed_at) DO UPDATE SET
                city_id = excluded.city_id,
                temperature = excluded.temperature,
                feels_like = excluded.feels_like,
                weather_text = excluded.weather_text,
                wind_dir = excluded.wind_dir,
                wind_speed = excluded.wind_speed,
                wind_scale = excluded.wind_scale,
                humidity = excluded.humidity,
                visibility = excluded.visibility,
                aqi = excluded.aqi,
                category = excluded.category,
                source_payload = excluded.source_payload,
                created_at = excluded.created_at
            """,
            (
                city,
                city_id,
                observed_at,
                temperature,
                feels_like,
                weather_text,
                wind_dir,
                wind_speed,
                wind_scale,
                humidity,
                visibility,
                aqi,
                category,
                json.dumps(source_payload, ensure_ascii=False),
                created_at,
            ),
        )


def save_hourly_snapshots(
    db_path: str,
    *,
    city: str,
    city_id: str,
    forecast_base_time: str,
    rows: list[dict[str, Any]],
) -> int:
    if not rows:
        return 0
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload_rows = [
        (
            city,
            city_id,
            forecast_base_time,
            str(item.get("forecast_time") or ""),
            int(item.get("hour_index") or 0),
            float(item.get("temperature") or 0),
            float(item.get("precipitation_prob") or 0),
            str(item.get("weather_text") or ""),
            int(item.get("humidity") or 0),
            int(item.get("wind_scale") or 0),
            json.dumps(item.get("source_payload") or {}, ensure_ascii=False),
            created_at,
        )
        for item in rows
    ]
    with _connect(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO collected_weather_hourly (
                city, city_id, forecast_base_time, forecast_time, hour_index,
                temperature, precipitation_prob, weather_text, humidity,
                wind_scale, source_payload, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(city, forecast_base_time, forecast_time) DO UPDATE SET
                city_id = excluded.city_id,
                hour_index = excluded.hour_index,
                temperature = excluded.temperature,
                precipitation_prob = excluded.precipitation_prob,
                weather_text = excluded.weather_text,
                humidity = excluded.humidity,
                wind_scale = excluded.wind_scale,
                source_payload = excluded.source_payload,
                created_at = excluded.created_at
            """,
            payload_rows,
        )
    return len(payload_rows)


def save_daily_snapshots(
    db_path: str,
    *,
    city: str,
    city_id: str,
    forecast_base_date: str,
    rows: list[dict[str, Any]],
) -> int:
    if not rows:
        return 0
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload_rows = [
        (
            city,
            city_id,
            forecast_base_date,
            str(item.get("target_date") or ""),
            int(item.get("horizon_days") or 0),
            float(item.get("temp_max") or 0),
            float(item.get("temp_min") or 0),
            str(item.get("text_day") or ""),
            str(item.get("text_night") or ""),
            int(item.get("wind_scale_day") or 0),
            int(item.get("wind_scale_night") or 0),
            float(item.get("precipitation") or 0),
            int(item.get("uv_index") or 0),
            int(item.get("humidity") or 0),
            int(item.get("visibility") or 0),
            int(item.get("cloud") or 0),
            str(item.get("sunrise") or "--:--"),
            str(item.get("sunset") or "--:--"),
            str(item.get("moon_phase") or ""),
            json.dumps(item.get("source_payload") or {}, ensure_ascii=False),
            created_at,
        )
        for item in rows
    ]
    with _connect(db_path) as conn:
        conn.executemany(
            """
            INSERT INTO collected_weather_daily (
                city, city_id, forecast_base_date, target_date, horizon_days,
                temp_max, temp_min, text_day, text_night, wind_scale_day,
                wind_scale_night, precipitation, uv_index, humidity, visibility,
                cloud, sunrise, sunset, moon_phase, source_payload, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(city, forecast_base_date, target_date) DO UPDATE SET
                city_id = excluded.city_id,
                horizon_days = excluded.horizon_days,
                temp_max = excluded.temp_max,
                temp_min = excluded.temp_min,
                text_day = excluded.text_day,
                text_night = excluded.text_night,
                wind_scale_day = excluded.wind_scale_day,
                wind_scale_night = excluded.wind_scale_night,
                precipitation = excluded.precipitation,
                uv_index = excluded.uv_index,
                humidity = excluded.humidity,
                visibility = excluded.visibility,
                cloud = excluded.cloud,
                sunrise = excluded.sunrise,
                sunset = excluded.sunset,
                moon_phase = excluded.moon_phase,
                source_payload = excluded.source_payload,
                created_at = excluded.created_at
            """,
            payload_rows,
        )
    return len(payload_rows)


def latest_current_snapshot(
    db_path: str,
    city: str,
    *,
    max_age_minutes: int = 180,
    allow_stale: bool = False,
) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT *
            FROM collected_weather_current
            WHERE city = ?
            ORDER BY observed_at DESC, id DESC
            LIMIT 1
            """,
            (city,),
        ).fetchone()
    if not row:
        return None
    item = dict(row)
    if not allow_stale and not _is_recent(str(item.get("observed_at") or item.get("created_at") or ""), timedelta(minutes=max_age_minutes)):
        return None
    item["source_payload"] = _parse_json(item.get("source_payload"))
    return item


def latest_hourly_snapshots(
    db_path: str,
    city: str,
    *,
    max_age_hours: int = 12,
    allow_stale: bool = False,
    limit: int = 24,
) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        base = conn.execute(
            """
            SELECT forecast_base_time
            FROM collected_weather_hourly
            WHERE city = ?
            ORDER BY forecast_base_time DESC, id DESC
            LIMIT 1
            """,
            (city,),
        ).fetchone()
        if not base:
            return []
        forecast_base_time = str(base["forecast_base_time"] or "")
        if not allow_stale and not _is_recent(forecast_base_time, timedelta(hours=max_age_hours)):
            return []
        rows = conn.execute(
            """
            SELECT *
            FROM collected_weather_hourly
            WHERE city = ? AND forecast_base_time = ?
            ORDER BY hour_index ASC
            LIMIT ?
            """,
            (city, forecast_base_time, limit),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["source_payload"] = _parse_json(item.get("source_payload"))
        result.append(item)
    return result


def latest_daily_snapshots(
    db_path: str,
    city: str,
    *,
    max_age_hours: int = 36,
    allow_stale: bool = False,
    limit: int = 7,
) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        base = conn.execute(
            """
            SELECT forecast_base_date
            FROM collected_weather_daily
            WHERE city = ?
            ORDER BY forecast_base_date DESC, id DESC
            LIMIT 1
            """,
            (city,),
        ).fetchone()
        if not base:
            return []
        forecast_base_date = str(base["forecast_base_date"] or "")
        latest_time = f"{forecast_base_date} 00:00:00"
        if not allow_stale and not _is_recent(latest_time, timedelta(hours=max_age_hours)):
            return []
        rows = conn.execute(
            """
            SELECT *
            FROM collected_weather_daily
            WHERE city = ? AND forecast_base_date = ?
            ORDER BY horizon_days ASC
            LIMIT ?
            """,
            (city, forecast_base_date, limit),
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["source_payload"] = _parse_json(item.get("source_payload"))
        result.append(item)
    return result


def latest_current_rows_for_cities(
    db_path: str,
    cities: list[str],
    *,
    max_age_minutes: int = 180,
) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for city in cities:
        row = latest_current_snapshot(db_path, city, max_age_minutes=max_age_minutes, allow_stale=False)
        if row:
            result[city] = row
    return result


def warehouse_status(db_path: str, city: str | None = None) -> dict[str, Any]:
    filters = ""
    params: list[Any] = []
    if city:
        filters = " WHERE city = ?"
        params.append(city)

    with _connect(db_path) as conn:
        current_count = conn.execute(f"SELECT COUNT(*) AS total FROM collected_weather_current{filters}", params).fetchone()
        hourly_count = conn.execute(f"SELECT COUNT(*) AS total FROM collected_weather_hourly{filters}", params).fetchone()
        daily_count = conn.execute(f"SELECT COUNT(*) AS total FROM collected_weather_daily{filters}", params).fetchone()

        latest_current = conn.execute(
            f"SELECT city, observed_at, created_at FROM collected_weather_current{filters} ORDER BY observed_at DESC, id DESC LIMIT 1",
            params,
        ).fetchone()
        latest_hourly = conn.execute(
            f"SELECT city, forecast_base_time, created_at FROM collected_weather_hourly{filters} ORDER BY forecast_base_time DESC, id DESC LIMIT 1",
            params,
        ).fetchone()
        latest_daily = conn.execute(
            f"SELECT city, forecast_base_date, created_at FROM collected_weather_daily{filters} ORDER BY forecast_base_date DESC, id DESC LIMIT 1",
            params,
        ).fetchone()

    return {
        "summary": {
            "city": city or "",
            "currentCount": int((current_count or {"total": 0})["total"] if current_count else 0),
            "hourlyCount": int((hourly_count or {"total": 0})["total"] if hourly_count else 0),
            "dailyCount": int((daily_count or {"total": 0})["total"] if daily_count else 0),
        },
        "current": dict(latest_current) if latest_current else None,
        "hourly": dict(latest_hourly) if latest_hourly else None,
        "daily": dict(latest_daily) if latest_daily else None,
    }
