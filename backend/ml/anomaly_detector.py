from __future__ import annotations

import json
import math
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta
from typing import Any


METRIC_LABELS = {
    "temperature": "\u6e29\u5ea6",
    "humidity": "\u6e7f\u5ea6",
    "wind_scale": "\u98ce\u529b",
    "precipitation": "\u964d\u6c34\u6982\u7387",
    "aqi": "AQI",
}

METRIC_FLOORS = {
    "temperature": 1.5,
    "humidity": 6.0,
    "wind_scale": 0.8,
    "precipitation": 12.0,
    "aqi": 15.0,
}

SEVERITY_LABELS = {
    "high": "\u91cd\u5ea6\u5f02\u5e38",
    "medium": "\u4e2d\u5ea6\u5f02\u5e38",
    "watch": "\u8f7b\u5ea6\u5f02\u5e38",
}


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _safe_float(value: Any, default: float | None = 0.0) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _parse_date(value: Any) -> date | None:
    text = str(value or "").strip()
    if not text:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(text[:10], fmt).date()
        except ValueError:
            continue
    return None


def _parse_payload(raw: Any) -> dict[str, Any]:
    try:
        payload = json.loads(str(raw or "{}"))
        return payload if isinstance(payload, dict) else {}
    except (TypeError, ValueError):
        return {}


def _median(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    middle = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return float(ordered[middle])
    return float((ordered[middle - 1] + ordered[middle]) / 2)


def _mad(values: list[float], center: float | None = None) -> float:
    if not values:
        return 0.0
    pivot = _median(values) if center is None else center
    return _median([abs(item - pivot) for item in values])


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return float(ordered[0])
    index = (len(ordered) - 1) * q
    low = math.floor(index)
    high = math.ceil(index)
    if low == high:
        return float(ordered[low])
    weight = index - low
    return float(ordered[low] * (1 - weight) + ordered[high] * weight)


def _daterange(start_day: date, end_day: date) -> list[date]:
    total = max(0, (end_day - start_day).days)
    return [start_day + timedelta(days=offset) for offset in range(total + 1)]


def _nearest_day_distance(day_a: date, day_b: date) -> int:
    ordinal_a = day_a.timetuple().tm_yday
    ordinal_b = day_b.timetuple().tm_yday
    diff = abs(ordinal_a - ordinal_b)
    return min(diff, 366 - diff)


def _infer_precipitation(weather_text: str, payload: dict[str, Any]) -> float | None:
    keys = [
        "precipitation",
        "precipitationProb",
        "precip_prob",
        "rainProbability",
    ]
    nested_paths = [
        ("actualSnapshot", "precipitationProb"),
        ("actualSnapshot", "precipitation"),
    ]
    for key in keys:
        value = _safe_float(payload.get(key), None)
        if value is not None:
            return value
    for path in nested_paths:
        cursor: Any = payload
        for segment in path:
            if not isinstance(cursor, dict):
                cursor = None
                break
            cursor = cursor.get(segment)
        value = _safe_float(cursor, None)
        if value is not None:
            return value
    text = str(weather_text or "")
    rain_markers = ("\u96e8", "\u96ea", "\u96f7", "\u51b0\u96f9")
    if any(flag in text for flag in rain_markers):
        return 80.0
    return 0.0


def _infer_aqi(payload: dict[str, Any]) -> float | None:
    direct_keys = ["aqi", "airQuality", "air_quality"]
    for key in direct_keys:
        value = _safe_float(payload.get(key), None)
        if value is not None and value > 0:
            return value
    actual = payload.get("actualSnapshot")
    if isinstance(actual, dict):
        value = _safe_float(actual.get("aqi"), None)
        if value is not None and value > 0:
            return value
    return None


def _load_historical_rows(db_path: str, city: str, lookback_days: int) -> list[dict[str, Any]]:
    sql = """
        SELECT weather_date, avg_temp, humidity_avg, wind_scale_avg, weather_text, source_payload, source_type
        FROM historical_weather_daily
        WHERE city = ? AND weather_date >= date('now', ?)
        ORDER BY weather_date ASC
    """
    with _connect(db_path) as conn:
        rows = [dict(item) for item in conn.execute(sql, (city, f"-{max(30, lookback_days)} day")).fetchall()]

    results: list[dict[str, Any]] = []
    for row in rows:
        weather_date = _parse_date(row.get("weather_date"))
        if not weather_date:
            continue
        payload = _parse_payload(row.get("source_payload"))
        source_type = str(row.get("source_type") or "historical_weather_daily")
        humidity = _safe_float(row.get("humidity_avg"), None)
        if humidity is not None and not (1.0 <= humidity <= 100.0):
            humidity = None
        if humidity == 0 and source_type.startswith("actual_snapshot"):
            humidity = None
        wind_scale = _safe_float(row.get("wind_scale_avg"), None)
        if wind_scale is not None and not (0.0 <= wind_scale <= 20.0):
            wind_scale = None
        if wind_scale == 0 and source_type.startswith("actual_snapshot"):
            wind_scale = None
        results.append(
            {
                "date": weather_date.strftime("%Y-%m-%d"),
                "temperature": _safe_float(row.get("avg_temp"), None),
                "humidity": humidity,
                "wind_scale": wind_scale,
                "precipitation": _infer_precipitation(str(row.get("weather_text") or ""), payload),
                "aqi": _infer_aqi(payload),
                "weather": str(row.get("weather_text") or ""),
                "source_type": source_type,
            }
        )
    return results


def _load_actual_rows(db_path: str, city: str, lookback_days: int) -> list[dict[str, Any]]:
    sql = """
        SELECT actual_date, actual_temp, actual_weather, source_payload
        FROM actual_weather_snapshots
        WHERE city = ? AND actual_date >= date('now', ?)
        ORDER BY actual_date ASC
    """
    with _connect(db_path) as conn:
        rows = [dict(item) for item in conn.execute(sql, (city, f"-{max(30, lookback_days)} day")).fetchall()]

    results: list[dict[str, Any]] = []
    for row in rows:
        actual_date = _parse_date(row.get("actual_date"))
        if not actual_date:
            continue
        payload = _parse_payload(row.get("source_payload"))
        humidity = _safe_float(payload.get("humidity"), None)
        if humidity is not None and not (1.0 <= humidity <= 100.0):
            humidity = None
        wind_scale = _safe_float(payload.get("windScale"), None)
        if wind_scale is not None and not (0.0 <= wind_scale <= 20.0):
            wind_scale = None
        results.append(
            {
                "date": actual_date.strftime("%Y-%m-%d"),
                "temperature": _safe_float(row.get("actual_temp"), None),
                "humidity": humidity,
                "wind_scale": wind_scale,
                "precipitation": _infer_precipitation(str(row.get("actual_weather") or ""), payload),
                "aqi": _infer_aqi(payload),
                "weather": str(row.get("actual_weather") or ""),
                "source_type": "actual_weather_snapshots",
            }
        )
    return results


def load_city_weather_history(db_path: str, city: str, lookback_days: int = 540) -> list[dict[str, Any]]:
    merged: dict[str, dict[str, Any]] = {}
    for row in _load_historical_rows(db_path, city, lookback_days):
        merged[row["date"]] = row
    for row in _load_actual_rows(db_path, city, lookback_days):
        current = merged.get(row["date"], {}).copy()
        current.update({key: value for key, value in row.items() if value is not None})
        current["date"] = row["date"]
        current["source_type"] = row.get("source_type", "actual_weather_snapshots")
        merged[row["date"]] = current
    return [merged[key] for key in sorted(merged.keys())]


def load_attention_series(db_path: str, city: str, days: int = 90) -> list[dict[str, Any]]:
    sql = """
        SELECT date(created_at) AS attention_date,
               COUNT(*) AS query_count,
               COUNT(DISTINCT CASE WHEN TRIM(COALESCE(user_email, '')) = '' THEN 'guest' ELSE user_email END) AS user_count
        FROM search_logs
        WHERE city = ? AND date(created_at) >= date('now', ?)
        GROUP BY date(created_at)
        ORDER BY attention_date ASC
    """
    lookback = max(30, days)
    with _connect(db_path) as conn:
        rows = [dict(item) for item in conn.execute(sql, (city, f"-{lookback} day")).fetchall()]

    row_map = {str(item.get("attention_date") or ""): item for item in rows}
    end_day = datetime.now().date()
    start_day = end_day - timedelta(days=lookback - 1)
    series: list[dict[str, Any]] = []
    for target_day in _daterange(start_day, end_day):
        key = target_day.strftime("%Y-%m-%d")
        source = row_map.get(key, {})
        series.append(
            {
                "date": key,
                "query_count": _safe_int(source.get("query_count"), 0),
                "user_count": _safe_int(source.get("user_count"), 0),
            }
        )
    return series


def _dense_weather_series(history_rows: list[dict[str, Any]], days: int) -> list[dict[str, Any]]:
    end_day = datetime.now().date()
    start_day = end_day - timedelta(days=max(7, days) - 1)
    row_map = {str(item.get("date") or ""): item for item in history_rows}
    series: list[dict[str, Any]] = []
    for target_day in _daterange(start_day, end_day):
        key = target_day.strftime("%Y-%m-%d")
        source = row_map.get(key, {})
        series.append(
            {
                "date": key,
                "temperature": source.get("temperature"),
                "humidity": source.get("humidity"),
                "wind_scale": source.get("wind_scale"),
                "precipitation": source.get("precipitation"),
                "aqi": source.get("aqi"),
                "weather": source.get("weather") or "",
                "source_type": source.get("source_type") or "gap_fill",
            }
        )
    return series


def _build_seasonal_pool(history_rows: list[dict[str, Any]], current_day: date, metric: str) -> list[float]:
    pool: list[float] = []
    for row in history_rows:
        value = _safe_float(row.get(metric), None)
        row_day = _parse_date(row.get("date"))
        if row_day is None or value is None or row_day == current_day:
            continue
        if _nearest_day_distance(current_day, row_day) <= 18:
            pool.append(value)
    return pool


def _severity_from_score(score: float) -> str:
    if score >= 5:
        return SEVERITY_LABELS["high"]
    if score >= 3:
        return SEVERITY_LABELS["medium"]
    return SEVERITY_LABELS["watch"]


def _anomaly_type(metric: str, direction: str) -> str:
    if metric == "temperature":
        return "温度突升" if direction == "偏高" else "温度突降"
    if metric == "aqi":
        return "AQI异常升高" if direction == "偏高" else "AQI异常回落"
    if metric == "humidity":
        return "湿度异常偏高" if direction == "偏高" else "湿度异常偏低"
    if metric == "wind_scale":
        return "风力异常增强" if direction == "偏高" else "风力异常减弱"
    if metric == "precipitation":
        return "降水异常升高" if direction == "偏高" else "降水异常偏低"
    return f"{METRIC_LABELS.get(metric, metric)}异常"


def _metric_evidence_rows(
    history_rows: list[dict[str, Any]],
    target_rows: list[dict[str, Any]],
    metric: str,
    *,
    rolling_window: int = 7,
) -> dict[str, dict[str, Any]]:
    history_index = {str(item.get("date") or ""): idx for idx, item in enumerate(history_rows)}
    evidence_map: dict[str, dict[str, Any]] = {}
    floor = METRIC_FLOORS.get(metric, 1.0)
    for item in target_rows:
        value = _safe_float(item.get(metric), None)
        date_key = str(item.get("date") or "")
        if value is None or not date_key:
            continue
        idx = history_index.get(date_key)
        if idx is None:
            continue

        rolling_values = [
            _safe_float(history_rows[source_idx].get(metric), None)
            for source_idx in range(max(0, idx - rolling_window), idx)
        ]
        rolling_values = [number for number in rolling_values if number is not None]
        seasonal_values = _build_seasonal_pool(history_rows, _parse_date(date_key) or datetime.now().date(), metric)
        rolling_center = _median(rolling_values) if len(rolling_values) >= max(4, rolling_window - 2) else None
        rolling_spread = max(_mad(rolling_values, rolling_center) * 1.4826, floor) if rolling_center is not None else None
        seasonal_mean = _mean(seasonal_values) if len(seasonal_values) >= 6 else None
        evidence_map[date_key] = {
            "currentValue": round(value, 2),
            "rollingMedian": round(rolling_center, 2) if rolling_center is not None else None,
            "historicalMean": round(seasonal_mean, 2) if seasonal_mean is not None else None,
            "madRange": (
                [round(rolling_center - rolling_spread, 2), round(rolling_center + rolling_spread, 2)]
                if rolling_center is not None and rolling_spread is not None
                else None
            ),
        }
    return evidence_map


def _detect_weather_metric(
    history_rows: list[dict[str, Any]],
    target_rows: list[dict[str, Any]],
    metric: str,
    label: str,
    *,
    rolling_window: int = 7,
) -> list[dict[str, Any]]:
    history_index = {str(item.get("date") or ""): idx for idx, item in enumerate(history_rows)}
    anomalies: list[dict[str, Any]] = []
    floor = METRIC_FLOORS.get(metric, 1.0)
    for item in target_rows:
        value = _safe_float(item.get(metric), None)
        if value is None:
            continue
        idx = history_index.get(str(item.get("date") or ""))
        if idx is None:
            continue

        rolling_values = [
            _safe_float(history_rows[source_idx].get(metric), None)
            for source_idx in range(max(0, idx - rolling_window), idx)
        ]
        rolling_values = [number for number in rolling_values if number is not None]
        seasonal_values = _build_seasonal_pool(history_rows, _parse_date(item["date"]) or datetime.now().date(), metric)

        rolling_score = 0.0
        rolling_center = None
        if len(rolling_values) >= max(4, rolling_window - 2):
            rolling_center = _median(rolling_values)
            rolling_spread = max(_mad(rolling_values, rolling_center) * 1.4826, floor)
            rolling_score = abs(value - rolling_center) / rolling_spread

        seasonal_score = 0.0
        seasonal_mean = None
        seasonal_median = None
        seasonal_low = None
        seasonal_high = None
        if len(seasonal_values) >= 6:
            seasonal_mean = _mean(seasonal_values)
            seasonal_median = _median(seasonal_values)
            q1 = _quantile(seasonal_values, 0.25)
            q3 = _quantile(seasonal_values, 0.75)
            iqr = max(q3 - q1, floor)
            seasonal_low = q1 - 1.5 * iqr
            seasonal_high = q3 + 1.5 * iqr
            if value < seasonal_low:
                seasonal_score = abs(value - seasonal_low) / max(floor, iqr)
            elif value > seasonal_high:
                seasonal_score = abs(value - seasonal_high) / max(floor, iqr)

        combined_score = max(rolling_score, seasonal_score)
        if combined_score < 2.2:
            continue

        anchor = rolling_center if rolling_center is not None else seasonal_median if seasonal_median is not None else value
        direction = "\u504f\u9ad8" if value >= anchor else "\u504f\u4f4e"
        anomaly_type = _anomaly_type(metric, direction)
        severity = _severity_from_score(combined_score)
        rolling_spread = max(_mad(rolling_values, rolling_center) * 1.4826, floor) if rolling_center is not None else None
        reason_parts: list[str] = []
        if rolling_center is not None and rolling_score >= 2.2:
            reason_parts.append(
                f"\u8f83\u6700\u8fd1 {min(idx, rolling_window)} \u5929\u6eda\u52a8\u4e2d\u4f4d\u6570 {rolling_center:.1f} \u660e\u663e{direction}"
            )
        if seasonal_median is not None and seasonal_score >= 1.5 and seasonal_low is not None and seasonal_high is not None:
            reason_parts.append(
                f"\u8d85\u51fa\u5386\u53f2\u540c\u671f\u533a\u95f4 {seasonal_low:.1f} - {seasonal_high:.1f}"
            )
        if not reason_parts:
            reason_parts.append("\u6ce2\u52a8\u663e\u8457\u9ad8\u4e8e\u6b63\u5e38\u6c34\u5e73")

        anomalies.append(
            {
                "date": item["date"],
                "metric": metric,
                "label": label,
                "anomalyType": anomaly_type,
                "value": round(value, 2),
                "direction": direction,
                "severity": severity,
                "strength": round(combined_score, 2),
                "rollingMedian": round(rolling_center, 2) if rolling_center is not None else None,
                "historicalMean": round(seasonal_mean, 2) if seasonal_mean is not None else None,
                "seasonalMedian": round(seasonal_median, 2) if seasonal_median is not None else None,
                "seasonalRange": (
                    [round(seasonal_low, 2), round(seasonal_high, 2)]
                    if seasonal_low is not None and seasonal_high is not None
                    else None
                ),
                "madRange": (
                    [round(rolling_center - rolling_spread, 2), round(rolling_center + rolling_spread, 2)]
                    if rolling_center is not None and rolling_spread is not None
                    else None
                ),
                "evidence": {
                    "currentValue": round(value, 2),
                    "rollingMedian": round(rolling_center, 2) if rolling_center is not None else None,
                    "historicalMean": round(seasonal_mean, 2) if seasonal_mean is not None else None,
                    "madRange": (
                        [round(rolling_center - rolling_spread, 2), round(rolling_center + rolling_spread, 2)]
                        if rolling_center is not None and rolling_spread is not None
                        else None
                    ),
                },
                "reason": f"{label}\u5728 {item['date']} {direction}\uff0c" + "\uff1b".join(reason_parts) + "\u3002",
            }
        )
    return anomalies


def _detect_attention_anomalies(series: list[dict[str, Any]], days: int) -> list[dict[str, Any]]:
    anomalies: list[dict[str, Any]] = []
    start_index = max(0, len(series) - max(7, days))
    for idx in range(start_index, len(series)):
        item = series[idx]
        value = _safe_int(item.get("query_count"), 0)
        if value <= 0:
            continue
        history = [series[source_idx]["query_count"] for source_idx in range(max(0, idx - 14), idx)]
        history = [int(number) for number in history if number is not None]
        if len(history) < 5:
            continue
        center = _median([float(number) for number in history])
        spread = max(_mad([float(number) for number in history], center) * 1.4826, 1.0)
        score = abs(value - center) / spread

        current_day = _parse_date(item["date"])
        weekday_history = [
            candidate["query_count"]
            for candidate in series[max(0, idx - 35) : idx]
            if current_day and _parse_date(candidate["date"]) and _parse_date(candidate["date"]).weekday() == current_day.weekday()
        ]
        weekday_baseline = _median([float(number) for number in weekday_history]) if len(weekday_history) >= 3 else center
        if score < 2.8 and value < weekday_baseline + 2:
            continue
        direction = "\u5347\u9ad8" if value >= center else "\u56de\u843d"
        anomaly_type = "\u7528\u6237\u5173\u6ce8\u6fc0\u589e\u5f02\u5e38" if value >= center else "\u7528\u6237\u5173\u6ce8\u56de\u843d\u5f02\u5e38"
        anomalies.append(
            {
                "date": item["date"],
                "metric": "query_count",
                "label": "\u67e5\u8be2\u70ed\u5ea6",
                "anomalyType": anomaly_type,
                "value": value,
                "direction": direction,
                "severity": _severity_from_score(score),
                "strength": round(score, 2),
                "baseline": round(center, 2),
                "madRange": [round(center - spread, 2), round(center + spread, 2)],
                "evidence": {
                    "currentValue": value,
                    "rollingMedian": round(center, 2),
                    "historicalMean": round(weekday_baseline, 2),
                    "madRange": [round(center - spread, 2), round(center + spread, 2)],
                },
                "reason": f"\u67e5\u8be2\u91cf\u5728 {item['date']} {direction}\uff0c\u8f83\u8fd1\u4e24\u5468\u4e2d\u4f4d\u6570 {center:.1f} \u51fa\u73b0\u660e\u663e\u53d8\u5316\u3002",
            }
        )
    return anomalies


def _build_reports(city: str, days: int, weather_anomalies: list[dict[str, Any]], attention_anomalies: list[dict[str, Any]]) -> dict[str, str]:
    if weather_anomalies:
        top_metric = weather_anomalies[0]["label"]
        weather_report = f"\u8fd1 {days} \u5929\u5185\uff0c{city} \u5171\u8bc6\u522b\u51fa {len(weather_anomalies)} \u4e2a\u6c14\u8c61\u5f02\u5e38\u70b9\uff0c\u91cd\u70b9\u5f02\u5e38\u96c6\u4e2d\u5728 {top_metric}\u3002"
    else:
        weather_report = f"\u8fd1 {days} \u5929\u5185\uff0c{city} \u7684\u6c14\u8c61\u6307\u6807\u6574\u4f53\u5e73\u7a33\uff0c\u672a\u8bc6\u522b\u51fa\u660e\u663e\u5f02\u5e38\u70b9\u3002"

    if attention_anomalies:
        attention_report = f"\u8fd1 {days} \u5929\u5185\uff0c{city} \u5171\u8bc6\u522b\u51fa {len(attention_anomalies)} \u4e2a\u67e5\u8be2\u5173\u6ce8\u5f02\u5e38\u70b9\uff0c\u53ef\u7528\u4e8e\u8f85\u52a9\u5224\u65ad\u7528\u6237\u5173\u6ce8\u5cf0\u503c\u3002"
    else:
        attention_report = f"\u8fd1 {days} \u5929\u5185\uff0c{city} \u7684\u67e5\u8be2\u5173\u6ce8\u5ea6\u6574\u4f53\u7a33\u5b9a\uff0c\u672a\u53d1\u73b0\u660e\u663e\u70ed\u5ea6\u5f02\u5e38\u3002"

    report = f"{weather_report} {attention_report}"
    return {
        "report": report,
        "weather_report": weather_report,
        "attention_report": attention_report,
    }


def detect_weather_anomalies(db_path: str, city: str, days: int = 30) -> dict[str, Any]:
    lookback_days = max(180, days * 6)
    history_rows = load_city_weather_history(db_path, city, lookback_days)
    weather_series = _dense_weather_series(history_rows, days)
    attention_history = load_attention_series(db_path, city, max(45, days * 2))
    target_attention = attention_history[-max(7, days) :]

    metric_map = {
        "temperature": METRIC_LABELS["temperature"],
        "humidity": METRIC_LABELS["humidity"],
        "wind_scale": METRIC_LABELS["wind_scale"],
        "precipitation": METRIC_LABELS["precipitation"],
    }
    if any(item.get("aqi") is not None for item in history_rows):
        metric_map["aqi"] = METRIC_LABELS["aqi"]

    weather_anomalies: list[dict[str, Any]] = []
    anomaly_dates: dict[str, list[str]] = defaultdict(list)
    anomaly_details: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for metric, label in metric_map.items():
        subset = _detect_weather_metric(history_rows, weather_series, metric, label)
        weather_anomalies.extend(subset)
        for row in subset:
            anomaly_dates[row["date"]].append(label)
            anomaly_details[row["date"]].append(row)

    weather_anomalies.sort(key=lambda item: (item["date"], float(item.get("strength") or 0)), reverse=True)
    temperature_evidence = _metric_evidence_rows(history_rows, weather_series, "temperature")

    for item in weather_series:
        details = anomaly_details.get(item["date"], [])
        item["anomaly_metrics"] = anomaly_dates.get(item["date"], [])
        item["anomaly_details"] = details
        item["is_anomaly"] = bool(details)
        evidence = temperature_evidence.get(item["date"], {})
        item["temperatureRollingMedian"] = evidence.get("rollingMedian")
        item["temperatureHistoricalMean"] = evidence.get("historicalMean")
        item["temperatureMadLow"] = (evidence.get("madRange") or [None, None])[0]
        item["temperatureMadHigh"] = (evidence.get("madRange") or [None, None])[1]

    attention_anomalies = _detect_attention_anomalies(attention_history, days)
    attention_anomalies.sort(key=lambda item: (item["date"], float(item.get("strength") or 0)), reverse=True)
    attention_map = {item["date"]: item for item in attention_anomalies}
    for item in target_attention:
        row = attention_map.get(item["date"])
        item["is_anomaly"] = bool(row)
        item["anomaly_reason"] = row["reason"] if row else ""
        item["anomaly_strength"] = row["strength"] if row else None
        item["rollingMedian"] = row.get("baseline") if row else None
        item["historicalMean"] = row.get("evidence", {}).get("historicalMean") if row else None
        item["madLow"] = (row.get("madRange") or [None, None])[0] if row else None
        item["madHigh"] = (row.get("madRange") or [None, None])[1] if row else None

    reports = _build_reports(city, days, weather_anomalies, attention_anomalies)
    return {
        "city": city,
        "days": days,
        "series": weather_series,
        "weatherSeries": weather_series,
        "anomalies": weather_anomalies[:24],
        "weatherAnomalies": weather_anomalies[:24],
        "attentionSeries": target_attention,
        "attentionAnomalies": attention_anomalies[:12],
        "metricLabels": metric_map,
        "detectionModes": {
            "weather": "rolling_median_mad + seasonal_iqr",
            "attention": "rolling_median_mad",
        },
        **reports,
    }
