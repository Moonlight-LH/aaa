from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any

try:
    import pandas as pd
except ImportError:
    pd = None

RAIN_MARKERS = ("雨", "雷")
SNOW_MARKER = "雪"
SUNNY_MARKER = "晴"
CLOUDY_MARKERS = ("阴", "云")
FOG_MARKERS = ("雾", "霾")


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def safe_float(value: Any, default: float | None = 0.0) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def parse_datetime(value: Any, default: datetime | None = None) -> datetime:
    text = str(value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M%z", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return default or datetime.now()


def normalize_weather_type(weather_text: str) -> str:
    text = str(weather_text or "").strip()
    if not text:
        return "unknown"
    if any(marker in text for marker in RAIN_MARKERS):
        return "rain"
    if SNOW_MARKER in text:
        return "snow"
    if any(marker in text for marker in FOG_MARKERS):
        return "fog_haze"
    if SUNNY_MARKER in text:
        return "sunny"
    if any(marker in text for marker in CLOUDY_MARKERS):
        return "cloudy"
    return "other"


def season_from_month(month: int) -> str:
    if month in (12, 1, 2):
        return "winter"
    if month in (3, 4, 5):
        return "spring"
    if month in (6, 7, 8):
        return "summer"
    return "autumn"


def horizon_bucket(hours: Any) -> str:
    horizon_hours = safe_int(hours, 0)
    if horizon_hours <= 24:
        return "0-24h"
    if horizon_hours <= 48:
        return "24-48h"
    if horizon_hours <= 72:
        return "48-72h"
    return "72h+"


def _mean(values: list[float]) -> float | None:
    if not values:
        return None
    return round(sum(values) / len(values), 4)


def build_forecast_training_samples(db_path: str, days: int = 240) -> list[dict[str, Any]]:
    """One training sample = one city forecast issued before a target day and paired with the actual observation for that same target day.

    The project stores daily forecasts, so the target moment is normalized to local noon (`target_time = target_date 12:00:00`)
    to keep the sample definition stable across training, evaluation, and inference.
    """

    sql = """
        SELECT
            fs.city,
            fs.forecast_base_date,
            fs.target_date,
            fs.horizon_days,
            fs.predicted_temp,
            fs.predicted_weather,
            fs.source_payload AS forecast_payload,
            fs.created_at AS forecast_issue_time,
            aws.actual_temp,
            aws.actual_weather,
            aws.source_payload AS actual_payload
        FROM forecast_snapshots fs
        JOIN actual_weather_snapshots aws
          ON aws.city = fs.city
         AND aws.actual_date = fs.target_date
        WHERE fs.target_date >= date('now', ?)
        ORDER BY fs.target_date ASC, fs.created_at ASC, fs.city ASC, fs.horizon_days ASC
    """
    with connect(db_path) as conn:
        rows = [dict(item) for item in conn.execute(sql, (f"-{max(30, days)} day",)).fetchall()]

    deduped: dict[str, dict[str, Any]] = {}
    for row in rows:
        city = str(row.get("city") or "").strip()
        target_date = str(row.get("target_date") or "").strip()
        if not city or not target_date:
            continue

        try:
            forecast_payload = json.loads(str(row.get("forecast_payload") or "{}"))
        except (TypeError, ValueError):
            forecast_payload = {}
        try:
            actual_payload = json.loads(str(row.get("actual_payload") or "{}"))
        except (TypeError, ValueError):
            actual_payload = {}

        forecast_temp = safe_float(row.get("predicted_temp"), None)
        actual_temp = safe_float(row.get("actual_temp"), None)
        horizon_days = safe_int(row.get("horizon_days"), 0)
        horizon_hours = horizon_days * 24
        if forecast_temp is None or actual_temp is None or horizon_hours <= 0:
            continue
        if not (-60.0 <= forecast_temp <= 60.0 and -60.0 <= actual_temp <= 60.0):
            continue

        target_dt = parse_datetime(f"{target_date} 12:00:00")
        issue_value = row.get("forecast_issue_time") or f"{row.get('forecast_base_date')} 08:00:00"
        issue_dt = parse_datetime(issue_value)
        if issue_dt >= target_dt:
            continue

        weather_text = str(row.get("predicted_weather") or "")
        warning_flag = 1 if safe_int(forecast_payload.get("warningFlag"), 0) else 0
        if not warning_flag and any(marker in weather_text for marker in ("暴雨", "寒潮", "台风", "高温", "雷")):
            warning_flag = 1

        sample = {
            "city": city,
            "target_time": target_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "target_date": target_date,
            "forecast_issue_time": issue_dt.strftime("%Y-%m-%d %H:%M:%S"),
            "forecast_horizon_hours": horizon_hours,
            "forecast_temp": round(forecast_temp, 2),
            "actual_temp": round(actual_temp, 2),
            "residual_temp": round(actual_temp - forecast_temp, 4),
            "forecast_humidity": safe_float(forecast_payload.get("humidity"), None),
            "forecast_wind_speed": safe_float(
                forecast_payload.get("windScaleDay", forecast_payload.get("windScale", forecast_payload.get("wind_scale"))),
                None,
            ),
            "forecast_aqi": safe_float(
                forecast_payload.get("aqi", actual_payload.get("aqi")),
                None,
            ),
            "forecast_weather_type": normalize_weather_type(weather_text),
            "forecast_weather_text": weather_text,
            "forecast_precip_prob": safe_float(
                forecast_payload.get("pop", forecast_payload.get("precipitation_prob")),
                None,
            ),
            "warning_flag": warning_flag,
        }
        dedup_key = f"{city}|{sample['target_time']}|{sample['forecast_issue_time']}|{horizon_hours}"
        deduped[dedup_key] = sample

    samples = sorted(
        deduped.values(),
        key=lambda item: (
            parse_datetime(item.get("target_time")).timestamp(),
            parse_datetime(item.get("forecast_issue_time")).timestamp(),
            item.get("city", ""),
        ),
    )
    return enrich_recent_error_features(samples)


def enrich_recent_error_features(samples: list[dict[str, Any]]) -> list[dict[str, Any]]:
    city_history: dict[str, list[tuple[datetime, int, float]]] = {}
    enriched: list[dict[str, Any]] = []
    for sample in samples:
        current_time = parse_datetime(sample.get("target_time"))
        city = str(sample.get("city") or "")
        target_hour = current_time.hour
        history = city_history.setdefault(city, [])

        recent_3d = [
            err
            for item_time, _, err in history
            if 0.0 < (current_time - item_time).total_seconds() <= 3 * 86400
        ]
        recent_7d = [
            err
            for item_time, _, err in history
            if 0.0 < (current_time - item_time).total_seconds() <= 7 * 86400
        ]
        same_hour_recent = [
            err
            for item_time, item_hour, err in history
            if item_hour == target_hour and 0.0 < (current_time - item_time).total_seconds() <= 14 * 86400
        ]

        enriched_sample = {
            **sample,
            "target_hour": target_hour,
            "target_day_of_week": current_time.weekday(),
            "target_month": current_time.month,
            "season": season_from_month(current_time.month),
            "city_recent_3d_mean_error": _mean(recent_3d),
            "city_recent_7d_mean_error": _mean(recent_7d),
            "city_same_hour_recent_mean_error": _mean(same_hour_recent),
        }
        enriched.append(enriched_sample)
        history.append((current_time, target_hour, safe_float(sample.get("residual_temp"), 0.0) or 0.0))
    return enriched


def build_recent_error_reference(samples: list[dict[str, Any]]) -> dict[str, Any]:
    reference: dict[str, dict[str, Any]] = {}
    global_errors_3d: list[float] = []
    global_errors_7d: list[float] = []
    global_same_hour: list[float] = []

    grouped: dict[str, list[dict[str, Any]]] = {}
    for sample in samples:
        grouped.setdefault(str(sample.get("city") or "Unknown"), []).append(sample)

    for city, city_samples in grouped.items():
        city_sorted = sorted(city_samples, key=lambda item: parse_datetime(item.get("target_time")).timestamp())
        end_time = parse_datetime(city_sorted[-1].get("target_time"))
        errors_3d = [
            safe_float(item.get("residual_temp"), 0.0) or 0.0
            for item in city_sorted
            if 0.0 <= (end_time - parse_datetime(item.get("target_time"))).total_seconds() <= 3 * 86400
        ]
        errors_7d = [
            safe_float(item.get("residual_temp"), 0.0) or 0.0
            for item in city_sorted
            if 0.0 <= (end_time - parse_datetime(item.get("target_time"))).total_seconds() <= 7 * 86400
        ]
        same_hour = [
            safe_float(item.get("residual_temp"), 0.0) or 0.0
            for item in city_sorted
            if safe_int(item.get("target_hour"), 12) == safe_int(city_sorted[-1].get("target_hour"), 12)
            and 0.0 <= (end_time - parse_datetime(item.get("target_time"))).total_seconds() <= 14 * 86400
        ]
        global_errors_3d.extend(errors_3d)
        global_errors_7d.extend(errors_7d)
        global_same_hour.extend(same_hour)
        reference[city] = {
            "city_recent_3d_mean_error": _mean(errors_3d),
            "city_recent_7d_mean_error": _mean(errors_7d),
            "city_same_hour_recent_mean_error": _mean(same_hour),
            "sample_count": len(city_sorted),
        }

    reference["__global__"] = {
        "city_recent_3d_mean_error": _mean(global_errors_3d),
        "city_recent_7d_mean_error": _mean(global_errors_7d),
        "city_same_hour_recent_mean_error": _mean(global_same_hour),
        "sample_count": len(samples),
    }
    return reference


def samples_to_dataframe(samples: list[dict[str, Any]]):
    if pd is None:
        raise RuntimeError("pandas is required for forecast bias training")
    frame = pd.DataFrame(samples or [])
    if frame.empty:
        return frame
    frame["target_time"] = pd.to_datetime(frame["target_time"])
    frame["forecast_issue_time"] = pd.to_datetime(frame["forecast_issue_time"])
    numeric_columns = [
        "forecast_horizon_hours",
        "forecast_temp",
        "actual_temp",
        "residual_temp",
        "forecast_humidity",
        "forecast_wind_speed",
        "forecast_aqi",
        "forecast_precip_prob",
        "warning_flag",
        "target_hour",
        "target_day_of_week",
        "target_month",
        "city_recent_3d_mean_error",
        "city_recent_7d_mean_error",
        "city_same_hour_recent_mean_error",
    ]
    for column in numeric_columns:
        frame[column] = frame[column].apply(lambda value: safe_float(value, None))
    frame["city"] = frame["city"].fillna("Unknown").astype(str)
    frame["forecast_weather_type"] = frame["forecast_weather_type"].fillna("unknown").astype(str)
    frame["season"] = frame["season"].fillna("unknown").astype(str)
    frame["horizon_bucket"] = frame["forecast_horizon_hours"].apply(horizon_bucket)
    return frame


def build_feature_matrix(frame, feature_schema: list[str] | None = None):
    if pd is None:
        raise RuntimeError("pandas is required for forecast bias training")
    if frame is None or len(frame) == 0:
        empty = pd.DataFrame()
        return empty, feature_schema or []

    numeric_columns = [
        "forecast_horizon_hours",
        "target_hour",
        "target_day_of_week",
        "target_month",
        "forecast_temp",
        "forecast_humidity",
        "forecast_wind_speed",
        "forecast_aqi",
        "forecast_precip_prob",
        "warning_flag",
        "city_recent_3d_mean_error",
        "city_recent_7d_mean_error",
        "city_same_hour_recent_mean_error",
    ]
    work = frame.copy()
    for column in numeric_columns:
        if column not in work:
            work[column] = None
        work[column] = work[column].fillna(0.0).astype(float)

    matrix = work[numeric_columns].copy()
    for column in ("season", "forecast_weather_type", "city"):
        dummies = pd.get_dummies(work[column].fillna("unknown"), prefix=column)
        matrix = pd.concat([matrix, dummies], axis=1)

    derived = pd.DataFrame(index=work.index)
    derived["temp_abs_gap"] = (work["forecast_temp"] - 22.0).abs()
    derived["humid_temp_interaction"] = work["forecast_humidity"] * work["forecast_temp"] / 100.0
    derived["wind_temp_interaction"] = work["forecast_wind_speed"] * work["forecast_temp"]
    derived["precip_temp_interaction"] = work["forecast_precip_prob"] * work["forecast_temp"] / 100.0
    matrix = pd.concat([matrix, derived], axis=1)

    matrix.columns = [str(column) for column in matrix.columns]
    if feature_schema is None:
        feature_schema = matrix.columns.tolist()
    matrix = matrix.reindex(columns=feature_schema, fill_value=0.0)
    return matrix.astype(float), feature_schema
