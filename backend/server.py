from __future__ import annotations

"""Main backend server module (migrated from app.py)."""

import hashlib
import json
import math
import os
import random
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Any

import requests
from flask import Flask, jsonify, request
from flask_cors import CORS
from werkzeug.exceptions import HTTPException

from backend.collector.weather_repository import (
    latest_current_rows_for_cities as _latest_current_rows_for_cities,
    latest_current_snapshot as _latest_current_snapshot,
    latest_daily_snapshots as _latest_daily_snapshots,
    latest_hourly_snapshots as _latest_hourly_snapshots,
    save_current_snapshot as _save_current_snapshot,
    save_daily_snapshots as _save_daily_snapshots,
    save_hourly_snapshots as _save_hourly_snapshots,
    warehouse_status as _warehouse_status,
)
from backend.ml.anomaly_detector import detect_weather_anomalies as _detect_weather_anomalies
from backend.ml.forecast_bias_model import (
    apply_forecast_model as _apply_forecast_model,
    fallback_corrected_rows as _fallback_corrected_rows,
    latest_forecast_model as _latest_forecast_model,
    train_forecast_bias_model as _train_forecast_bias_model,
    load_training_samples as _load_forecast_training_samples,
)
from backend.ml.personalized_score_model import (
    apply_personalized_adjustment as _apply_personalized_adjustment,
    latest_personalized_model as _latest_personalized_model,
    load_personal_samples as _load_personal_samples,
    train_personalized_score_model as _train_personalized_score_model,
)
from backend.scoring import (
    default_scoring_preferences as _default_scoring_preferences,
    explain_scene as _explain_scene,
    feedback_adjustment_profile as _feedback_adjustment_profile,
    best_hours_advice as _best_hours_advice,
    sanitize_scoring_preferences as _sanitize_scoring_preferences,
    scene_advice as _scene_advice,
    scoring_model_version as _scoring_model_version,
)
from backend.services.model_registry import (
    models_status_snapshot as _models_status_snapshot,
    record_job_run as _record_job_run,
)
from crawler.weather_alert_spider import (
    alert_stats as _alert_stats,
    query_weather_alerts as _query_weather_alerts,
    refresh_weather_alerts as _refresh_weather_alerts,
)
from jobs.scheduler import bootstrap_scheduler as _bootstrap_scheduler, scheduler_snapshot as _scheduler_snapshot

app = Flask(__name__)
CORS(app)
app.config["JSON_AS_ASCII"] = False
app.json.ensure_ascii = False

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CITY_FILE = os.path.join(BASE_DIR, "china.json")
DB_FILE = os.path.join(BASE_DIR, "weather_app.db")

API_HOST = os.getenv("QWEATHER_API_HOST", "mr5ctvn85c.re.qweatherapi.com")
API_KEY = os.getenv("QWEATHER_API_KEY", "5974a62b923f431886d248258f39ff0a")
API_TIMEOUT = int(os.getenv("QWEATHER_TIMEOUT", "8"))

CACHE_LOCK = threading.Lock()
CACHE: dict[str, tuple[float, Any]] = {}
SCHEDULER_READY = False
SCHEMA_READY = False


def _get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_FILE)
    conn.row_factory = sqlite3.Row
    return conn


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(row["name"]) for row in rows}


def _now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _normalize_email(email: Any) -> str:
    return str(email or "").strip().lower()


def _hash_password(password: Any) -> str:
    return hashlib.sha256(str(password or "").encode("utf-8")).hexdigest()


def _placeholder_password_hash(email: str) -> str:
    return _hash_password(f"placeholder::{_normalize_email(email)}")


def _json_text(value: Any, default: str = "{}") -> str:
    if isinstance(value, str):
        text = value.strip()
        return text or default
    if value is None:
        return default
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return default


def _ensure_app_schema() -> None:
    global SCHEMA_READY
    if SCHEMA_READY:
        return
    with _get_db() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_feedback (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL,
                scene_type TEXT NOT NULL,
                city TEXT NOT NULL,
                weather_snapshot TEXT NOT NULL DEFAULT '{}',
                predicted_score REAL NOT NULL DEFAULT 0,
                feedback_label TEXT NOT NULL,
                feedback_text TEXT DEFAULT '',
                created_at TEXT NOT NULL,
                model_version INTEGER NOT NULL DEFAULT 4,
                preferences_snapshot TEXT NOT NULL DEFAULT '{}',
                scene_snapshot TEXT NOT NULL DEFAULT '{}',
                feedback_score REAL DEFAULT NULL,
                feedback_reason TEXT NOT NULL DEFAULT '',
                feedback_kind TEXT NOT NULL DEFAULT 'scene',
                weather_date TEXT NOT NULL DEFAULT '',
                FOREIGN KEY(user_id) REFERENCES users(id)
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_feedback_user_created_at ON user_feedback(user_id, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_feedback_scene ON user_feedback(scene_type, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_feedback_label_scene ON user_feedback(feedback_label, scene_type, created_at)"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_feedback_model_version ON user_feedback(model_version, created_at)"
        )

        columns = _table_columns(conn, "user_feedback")
        if "feedback_kind" not in columns:
            conn.execute("ALTER TABLE user_feedback ADD COLUMN feedback_kind TEXT NOT NULL DEFAULT 'scene'")
        if "weather_date" not in columns:
            conn.execute("ALTER TABLE user_feedback ADD COLUMN weather_date TEXT NOT NULL DEFAULT ''")
    SCHEMA_READY = True


@app.before_request
def _ensure_runtime_scheduler() -> None:
    global SCHEDULER_READY
    _ensure_app_schema()
    if SCHEDULER_READY:
        return
    if os.getenv("ENABLE_SCHEDULER", "1") != "1":
        SCHEDULER_READY = True
        return
    try:
        _bootstrap_scheduler(DB_FILE, BASE_DIR)
    except Exception:
        pass
    SCHEDULER_READY = True

MAJOR_CITIES: dict[str, tuple[float, float]] = {
    "\u5317\u4eac": (116.40, 39.90),
    "\u4e0a\u6d77": (121.47, 31.23),
    "\u5e7f\u5dde": (113.26, 23.12),
    "\u6df1\u5733": (114.06, 22.54),
    "\u6210\u90fd": (104.06, 30.67),
    "\u91cd\u5e86": (106.55, 29.56),
    "\u897f\u5b89": (108.94, 34.34),
    "\u6b66\u6c49": (114.30, 30.59),
    "\u676d\u5dde": (120.15, 30.28),
    "\u5357\u4eac": (118.80, 32.06),
    "\u5929\u6d25": (117.20, 39.13),
    "\u54c8\u5c14\u6ee8": (126.63, 45.75),
    "\u4e4c\u9c81\u6728\u9f50": (87.62, 43.82),
    "\u62c9\u8428": (91.11, 29.66),
    "\u6606\u660e": (102.71, 25.04),
}

CITY_SUFFIXES = (
    "\u7279\u522b\u884c\u653f\u533a",
    "\u81ea\u6cbb\u5dde",
    "\u81ea\u6cbb\u53bf",
    "\u81ea\u6cbb\u65d7",
    "\u5730\u533a",
    "\u65b0\u533a",
    "\u57ce\u533a",
    "\u5e02",
    "\u533a",
    "\u53bf",
    "\u76df",
)

TOKEN_RAIN = "\u96e8"
TOKEN_SNOW = "\u96ea"
TOKEN_THUNDER = "\u96f7"
TOKEN_FOG = "\u96fe"
TOKEN_HAZE = "\u973e"
TOKEN_CLOUD = "\u4e91"
TOKEN_OVERCAST = "\u9634"
TOKEN_SUNNY = "\u6674"


def _weather_bucket(text: Any) -> str:
    value = str(text or "")
    if TOKEN_SNOW in value:
        return "snow"
    if TOKEN_RAIN in value or TOKEN_THUNDER in value:
        return "rain"
    if TOKEN_OVERCAST in value or TOKEN_CLOUD in value:
        return "cloudy"
    if TOKEN_SUNNY in value:
        return "sunny"
    return "other"


def _strategy_label(mode: str) -> str:
    mapping = {
        "raw": "原始预测",
        "overall_bias": "整体偏差修正",
        "city_bias": "城市偏差修正",
        "city_horizon_bias": "城市-时效偏差修正",
        "residual_regression_global": "全局残差回归",
        "fallback_chain": "分层回退链",
        "overall_delta": "整体分数修正",
        "scene_delta": "场景偏差修正",
        "ridge": "Ridge 回归",
    }
    return mapping.get(str(mode or ""), str(mode or "未知策略"))


def _ensure_forecast_model() -> dict[str, Any] | None:
    run = _latest_forecast_model(DB_FILE)
    if run:
        return run
    samples = _load_forecast_training_samples(DB_FILE)
    if not samples:
        return None
    try:
        return _train_forecast_bias_model(DB_FILE, BASE_DIR)
    except Exception:
        return _latest_forecast_model(DB_FILE)


def _ensure_personalized_model(email: str) -> dict[str, Any] | None:
    normalized = str(email or "").strip().lower()
    if not normalized:
        return None
    run = _latest_personalized_model(DB_FILE, normalized)
    if run:
        return run
    samples = _load_personal_samples(DB_FILE, normalized)
    if not samples:
        return None
    try:
        return _train_personalized_score_model(DB_FILE, BASE_DIR, normalized)
    except Exception:
        return _latest_personalized_model(DB_FILE, normalized)


FEEDBACK_POSITIVE_LABELS = {"推荐准确", "舒适"}
FEEDBACK_NEUTRAL_LABELS = {"一般"}
SCENE_NAME_MAP = {
    "sport": "户外运动",
    "carWash": "洗车指数",
    "dressing": "穿衣舒适度",
    "fishing": "垂钓指数",
    "commute": "通勤出行",
    "drying": "晾晒指数",
    "daily_overall": "整体体感",
}


def _scene_display_name(scene_key: str) -> str:
    key = str(scene_key or "").strip()
    return SCENE_NAME_MAP.get(key, key or "未知场景")


def _feedback_bucket(label: Any) -> str:
    value = str(label or "").strip()
    if value in FEEDBACK_POSITIVE_LABELS:
        return "positive"
    if value in FEEDBACK_NEUTRAL_LABELS:
        return "neutral"
    return "negative"


def _find_user_by_email(email: str) -> dict[str, Any] | None:
    normalized = _normalize_email(email)
    if not normalized:
        return None
    _ensure_app_schema()
    with _get_db() as conn:
        row = conn.execute(
            "SELECT id, username, email, password_hash, created_at FROM users WHERE lower(trim(email)) = ?",
            (normalized,),
        ).fetchone()
    return dict(row) if row else None


def _create_placeholder_user(email: str, username: str | None = None) -> dict[str, Any]:
    normalized = _normalize_email(email)
    display_name = str(username or "").strip() or normalized.split("@")[0] or "天气用户"
    created_at = _now_text()
    _ensure_app_schema()
    with _get_db() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO users (username, email, password_hash, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (display_name, normalized, _placeholder_password_hash(normalized), created_at),
        )
        row = conn.execute(
            "SELECT id, username, email, password_hash, created_at FROM users WHERE lower(trim(email)) = ?",
            (normalized,),
        ).fetchone()
    return dict(row) if row else {}


def _upsert_user_feedback(payload: dict[str, Any]) -> dict[str, Any]:
    email = _normalize_email(payload.get("email"))
    username = str(payload.get("username") or "").strip()
    if not email:
        return {"ok": False, "msg": "email required"}

    user = _find_user_by_email(email) or _create_placeholder_user(email, username)
    if not user:
        return {"ok": False, "msg": "user unavailable"}

    created_at = str(payload.get("created_at") or "").strip() or _now_text()
    scene_type = str(payload.get("scene_type") or "sport").strip() or "sport"
    city = _clean_city_label(payload.get("city"))
    feedback_label = str(payload.get("feedback_label") or "一般").strip() or "一般"
    predicted_score = round(_safe_float(payload.get("predicted_score"), 0.0), 2)

    with _get_db() as conn:
        columns = _table_columns(conn, "user_feedback")
        existing = conn.execute(
            """
            SELECT id
            FROM user_feedback
            WHERE user_id = ? AND scene_type = ? AND city = ? AND feedback_label = ? AND created_at = ? AND predicted_score = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (user["id"], scene_type, city, feedback_label, created_at, predicted_score),
        ).fetchone()
        if existing:
            return {"ok": True, "inserted": False, "feedback_id": int(existing["id"]), "user": user}

        values: dict[str, Any] = {
            "user_id": int(user["id"]),
            "scene_type": scene_type,
            "city": city,
            "weather_snapshot": _json_text(payload.get("weather_snapshot")),
            "predicted_score": predicted_score,
            "feedback_label": feedback_label,
            "feedback_text": str(payload.get("feedback_text") or "").strip(),
            "created_at": created_at,
            "model_version": _safe_int(payload.get("model_version"), 4),
            "preferences_snapshot": _json_text(payload.get("preferences_snapshot")),
            "scene_snapshot": _json_text(payload.get("scene_snapshot")),
            "feedback_score": _safe_float(payload.get("feedback_score"), None),
            "feedback_reason": str(payload.get("feedback_reason") or feedback_label).strip(),
        }
        if "feedback_kind" in columns:
            values["feedback_kind"] = str(payload.get("feedback_kind") or "scene").strip() or "scene"
        if "weather_date" in columns:
            values["weather_date"] = str(payload.get("weather_date") or "").strip()

        filtered = {key: value for key, value in values.items() if key in columns}
        sql = f"""
            INSERT INTO user_feedback ({", ".join(filtered.keys())})
            VALUES ({", ".join("?" for _ in filtered)})
        """
        cursor = conn.execute(sql, list(filtered.values()))
        feedback_id = int(cursor.lastrowid)
    return {"ok": True, "inserted": True, "feedback_id": feedback_id, "user": user}


def _query_feedback_rows(email: str, *, limit: int = 50, days: int | None = None) -> list[dict[str, Any]]:
    normalized = _normalize_email(email)
    if not normalized:
        return []
    _ensure_app_schema()
    with _get_db() as conn:
        columns = _table_columns(conn, "user_feedback")
        feedback_kind_sql = "uf.feedback_kind" if "feedback_kind" in columns else "'scene'"
        weather_date_sql = "uf.weather_date" if "weather_date" in columns else "''"
        sql = f"""
            SELECT
                uf.id,
                u.username,
                u.email,
                {feedback_kind_sql} AS feedback_kind,
                uf.scene_type,
                uf.city,
                uf.weather_snapshot,
                uf.predicted_score,
                uf.feedback_label,
                uf.feedback_text,
                uf.feedback_score,
                uf.feedback_reason,
                {weather_date_sql} AS weather_date,
                uf.model_version,
                uf.preferences_snapshot,
                uf.scene_snapshot,
                uf.created_at
            FROM user_feedback uf
            JOIN users u ON u.id = uf.user_id
            WHERE lower(trim(u.email)) = ?
        """
        params: list[Any] = [normalized]
        if days:
            sql += " AND datetime(uf.created_at) >= datetime('now', ?)"
            params.append(f"-{max(1, int(days))} day")
        sql += " ORDER BY datetime(uf.created_at) DESC, uf.id DESC"
        if limit > 0:
            sql += " LIMIT ?"
            params.append(limit)
        rows = [dict(item) for item in conn.execute(sql, params).fetchall()]

    for row in rows:
        for key in ("weather_snapshot", "preferences_snapshot", "scene_snapshot"):
            try:
                row[key] = json.loads(str(row.get(key) or "{}"))
            except (TypeError, ValueError):
                row[key] = {}
        row["city"] = _clean_city_label(row.get("city"))
        row["feedback_score"] = _safe_float(row.get("feedback_score"), 0.0) if row.get("feedback_score") is not None else None
        row["predicted_score"] = round(_safe_float(row.get("predicted_score"), 0.0), 2)
        row["model_version"] = _safe_int(row.get("model_version"), 4)
        row["scene_name"] = _scene_display_name(str(row.get("scene_type") or ""))
    return rows


def _summarize_feedback_rows(rows: list[dict[str, Any]]) -> dict[str, int]:
    summary: dict[str, int] = {}
    for row in rows:
        key = str(row.get("feedback_label") or "").strip()
        if not key:
            continue
        summary[key] = summary.get(key, 0) + 1
    return dict(sorted(summary.items(), key=lambda item: (-item[1], item[0])))


def _build_feedback_profile(rows: list[dict[str, Any]]) -> dict[str, Any]:
    summary = _summarize_feedback_rows(rows)
    profile = _feedback_adjustment_profile(summary)
    notes = [str(item) for item in profile.get("notes") or [] if str(item).strip()]
    if not notes:
        notes = ["当前反馈较均衡，系统会继续观察你的个性化偏好变化。"]
    return {
        "counts": summary,
        "notes": notes,
        "comfortShift": int(profile.get("comfort_shift", 0) or 0),
        "heatBoost": _safe_float(profile.get("heat_boost"), 0.0),
        "coldBoost": _safe_float(profile.get("cold_boost"), 0.0),
    }


def _build_feedback_analytics(rows: list[dict[str, Any]], days: int) -> dict[str, Any]:
    total = len(rows)
    positive_count = sum(1 for row in rows if _feedback_bucket(row.get("feedback_label")) == "positive")
    neutral_count = sum(1 for row in rows if _feedback_bucket(row.get("feedback_label")) == "neutral")
    negative_count = max(0, total - positive_count - neutral_count)

    label_map: dict[str, int] = {}
    scene_map: dict[str, list[dict[str, Any]]] = {}
    model_map: dict[int, list[dict[str, Any]]] = {}
    trend_map: dict[str, dict[str, Any]] = {}
    city_map: dict[str, int] = {}

    for row in rows:
        label = str(row.get("feedback_label") or "").strip()
        if label:
            label_map[label] = label_map.get(label, 0) + 1
        scene_key = str(row.get("scene_type") or "unknown")
        scene_map.setdefault(scene_key, []).append(row)
        model_version = _safe_int(row.get("model_version"), 4)
        model_map.setdefault(model_version, []).append(row)
        date_key = str(row.get("created_at") or "")[:10]
        if date_key:
            bucket = trend_map.setdefault(date_key, {"date": date_key, "count": 0, "positive": 0, "negative": 0})
            bucket["count"] += 1
            if _feedback_bucket(row.get("feedback_label")) == "positive":
                bucket["positive"] += 1
            if _feedback_bucket(row.get("feedback_label")) == "negative":
                bucket["negative"] += 1
        city_name = _clean_city_label(row.get("city"))
        city_map[city_name] = city_map.get(city_name, 0) + 1

    label_stats = [{"label": key, "count": value} for key, value in sorted(label_map.items(), key=lambda item: (-item[1], item[0]))]
    scene_stats = [
        {
            "scene": scene,
            "name": _scene_display_name(scene),
            "count": len(items),
            "positiveRate": round(sum(1 for item in items if _feedback_bucket(item.get("feedback_label")) == "positive") / max(1, len(items)) * 100, 1),
            "avgPredictedScore": round(sum(_safe_float(item.get("predicted_score"), 0.0) for item in items) / max(1, len(items)), 1),
        }
        for scene, items in scene_map.items()
    ]
    scene_stats.sort(key=lambda item: (-item["count"], item["scene"]))

    model_stats = [
        {
            "modelVersion": model_version,
            "count": len(items),
            "positiveRate": round(sum(1 for item in items if _feedback_bucket(item.get("feedback_label")) == "positive") / max(1, len(items)) * 100, 1),
            "negativeRate": round(sum(1 for item in items if _feedback_bucket(item.get("feedback_label")) == "negative") / max(1, len(items)) * 100, 1),
            "avgPredictedScore": round(sum(_safe_float(item.get("predicted_score"), 0.0) for item in items) / max(1, len(items)), 1),
        }
        for model_version, items in sorted(model_map.items(), key=lambda item: item[0])
    ]

    trend = [
        {
            "date": item["date"],
            "count": item["count"],
            "positiveRate": round(item["positive"] / max(1, item["count"]) * 100, 1),
            "negativeRate": round(item["negative"] / max(1, item["count"]) * 100, 1),
        }
        for item in sorted(trend_map.values(), key=lambda row: str(row.get("date") or ""))
    ][-12:]

    pivot = max(1, math.ceil(total / 2)) if total else 0
    recent_rows = rows[:pivot] if pivot else []
    previous_rows = rows[pivot:] if pivot else []
    recent_positive_rate = round(sum(1 for item in recent_rows if _feedback_bucket(item.get("feedback_label")) == "positive") / max(1, len(recent_rows)) * 100, 1)
    previous_positive_rate = round(sum(1 for item in previous_rows if _feedback_bucket(item.get("feedback_label")) == "positive") / max(1, len(previous_rows)) * 100, 1)
    delta_positive_rate = round(recent_positive_rate - previous_positive_rate, 1)
    current_model_version = max((_safe_int(item.get("model_version"), 4) for item in rows), default=4)

    return {
        "summary": {
            "days": days,
            "totalFeedback": total,
            "positiveCount": positive_count,
            "neutralCount": neutral_count,
            "negativeCount": negative_count,
            "positiveRate": round(positive_count / max(1, total) * 100, 1),
            "avgPredictedScore": round(sum(_safe_float(item.get("predicted_score"), 0.0) for item in rows) / max(1, total), 1),
            "currentModelVersion": current_model_version,
            "cityCount": len(city_map),
        },
        "labelStats": label_stats,
        "sceneStats": scene_stats,
        "modelStats": model_stats,
        "trend": trend,
        "topCities": [{"city": key, "count": value} for key, value in sorted(city_map.items(), key=lambda item: (-item[1], item[0]))[:6]],
        "improvement": {
            "recentPositiveRate": recent_positive_rate,
            "previousPositiveRate": previous_positive_rate,
            "deltaPositiveRate": delta_positive_rate,
            "recentWindowCount": len(recent_rows),
            "previousWindowCount": len(previous_rows),
            "currentModelVersion": current_model_version,
        },
        "report": (
            f"近 {days} 天共收到 {total} 条反馈，正向反馈占比 {round(positive_count / max(1, total) * 100, 1)}%，"
            f"较上一阶段变化 {delta_positive_rate:+.1f}%"
            if total
            else "当前暂无可用于统计的反馈样本"
        ),
    }


def _latest_forecast_snapshot_rows(city: str, user_email: str | None) -> list[dict[str, Any]]:
    sql = """
        SELECT city, forecast_base_date, target_date, horizon_days, predicted_temp,
               predicted_weather, user_email, source_payload, created_at
        FROM forecast_snapshots
        WHERE city = ?
    """
    params: list[Any] = [city]
    if user_email:
        sql += " AND user_email = ?"
        params.append(user_email)
    sql += " ORDER BY date(target_date) ASC, horizon_days ASC"
    with _get_db() as conn:
        rows = [dict(item) for item in conn.execute(sql, params).fetchall()]
        if not rows and user_email:
            rows = [
                dict(item)
                for item in conn.execute(
                    """
                    SELECT city, forecast_base_date, target_date, horizon_days, predicted_temp,
                           predicted_weather, user_email, source_payload, created_at
                    FROM forecast_snapshots
                    WHERE city = ?
                    ORDER BY date(target_date) ASC, horizon_days ASC
                    """,
                    (city,),
                ).fetchall()
            ]

    normalized_rows: list[dict[str, Any]] = []
    for row in rows:
        try:
            source_payload = json.loads(str(row.get("source_payload") or "{}"))
        except (TypeError, ValueError):
            source_payload = {}
        target_date = str(row.get("target_date") or "")
        horizon_days = max(1, _safe_int(row.get("horizon_days"), 1))
        raw_temp = round(_safe_float(row.get("predicted_temp"), 0.0), 1)
        normalized_rows.append(
            {
                "city": str(row.get("city") or city),
                "date": target_date,
                "target_time": f"{target_date} 12:00:00" if target_date else "",
                "forecast_issue_time": f"{row.get('forecast_base_date')} 08:00:00" if row.get("forecast_base_date") else "",
                "horizon_days": horizon_days,
                "forecast_horizon_hours": horizon_days * 24,
                "month": _safe_int(target_date[5:7], datetime.now().month) if len(target_date) >= 7 else datetime.now().month,
                "weather": str(row.get("predicted_weather") or ""),
                "raw_temp": raw_temp,
                "forecast_temp": raw_temp,
                "pop": _safe_float(source_payload.get("pop"), 0.0),
                "humidity": _safe_float(source_payload.get("humidity"), 0.0),
                "wind_scale": _safe_float(source_payload.get("windScale"), source_payload.get("wind_scale")),
                "weather_type": _weather_bucket(row.get("predicted_weather")),
            }
        )
    return normalized_rows


def _actual_snapshot_map(city: str, target_dates: list[str]) -> dict[str, dict[str, Any]]:
    dates = [str(item).strip() for item in target_dates if str(item).strip()]
    if not dates:
        return {}
    placeholders = ",".join("?" for _ in dates)
    sql = f"""
        SELECT actual_date, actual_temp, actual_weather
        FROM actual_weather_snapshots
        WHERE city = ? AND actual_date IN ({placeholders})
    """
    with _get_db() as conn:
        rows = [
            dict(item)
            for item in conn.execute(sql, [city, *dates]).fetchall()
        ]
    return {str(item.get("actual_date") or ""): item for item in rows}

def _load_city_map() -> dict[str, str]:
    if not os.path.exists(CITY_FILE):
        return {}

    for encoding in ("utf-8", "utf-8-sig", "gbk", "gb2312"):
        try:
            with open(CITY_FILE, "r", encoding=encoding) as f:
                data = json.load(f)
            if isinstance(data, dict) and data:
                return {str(k).strip(): str(v).strip() for k, v in data.items()}
        except (UnicodeDecodeError, json.JSONDecodeError):
            continue
    return {}


CITY_MAP = _load_city_map()


def _cache_get(key: str) -> Any | None:
    now = time.time()
    with CACHE_LOCK:
        item = CACHE.get(key)
        if not item:
            return None
        expires_at, value = item
        if expires_at <= now:
            CACHE.pop(key, None)
            return None
        return value


def _cache_set(key: str, value: Any, ttl_seconds: int) -> None:
    with CACHE_LOCK:
        CACHE[key] = (time.time() + ttl_seconds, value)


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _normalize_city_name(name: str) -> str:
    city = re.sub(r"\s+", "", (name or "").strip())
    if not city:
        return city

    changed = True
    while changed:
        changed = False
        for suffix in CITY_SUFFIXES:
            if city.endswith(suffix) and len(city) > len(suffix):
                city = city[: -len(suffix)]
                changed = True
                break
    return city


def _clean_city_label(name: Any) -> str:
    raw = str(name or "").strip()
    if not raw:
        return "未知城市"
    if "?" in raw or "\ufffd" in raw:
        return "未知城市"

    normalized = _normalize_city_name(raw)
    if normalized in CITY_MAP:
        return normalized
    for city_name in CITY_MAP:
        if normalized and (normalized in city_name or city_name in normalized):
            return city_name
    return normalized or raw


def _score_grade_basic(score: float) -> str:
    value = float(score or 0.0)
    if value >= 90:
        return "A+"
    if value >= 82:
        return "A"
    if value >= 72:
        return "B"
    if value >= 60:
        return "C"
    return "D"


def _resolve_city_id(location: str) -> tuple[str | None, str]:
    raw = (location or "").strip() or "\u5317\u4eac"
    if raw.isdigit():
        return raw, raw

    candidates = [raw, _normalize_city_name(raw)]
    for item in candidates:
        if item in CITY_MAP:
            return CITY_MAP[item], item

    normalized = _normalize_city_name(raw)
    for city_name, city_id in CITY_MAP.items():
        if normalized and (normalized in city_name or city_name in normalized):
            return city_id, city_name
    return None, raw


def _qweather_get(
    path: str,
    params: dict[str, Any],
    *,
    cache_ttl: int | None = None,
) -> dict[str, Any] | None:
    cache_key = f"{path}|{json.dumps(params, ensure_ascii=False, sort_keys=True)}"
    if cache_ttl:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached

    if not API_KEY:
        return None

    query = dict(params)
    query["key"] = API_KEY
    url = f"https://{API_HOST}{path}"

    try:
        response = requests.get(url, params=query, timeout=API_TIMEOUT)
        response.raise_for_status()
        payload = response.json()
        if cache_ttl and str(payload.get("code")) == "200":
            _cache_set(cache_key, payload, cache_ttl)
        return payload
    except (requests.RequestException, ValueError):
        return None


def _parse_hourly(hourly_data: dict[str, Any]) -> dict[str, list[int | str]]:
    result = {"times": [], "temps": [], "rains": []}
    for hour in (hourly_data.get("hourly") or [])[:24]:
        fx_time = str(hour.get("fxTime", ""))
        time_label = fx_time[11:16] if len(fx_time) >= 16 else fx_time
        result["times"].append(time_label)
        result["temps"].append(_safe_int(hour.get("temp")))
        result["rains"].append(_safe_int(hour.get("pop", 0)))
    return result


def _fallback_daily(base_temp: int) -> list[dict[str, Any]]:
    weather_pool = [
        "\u6674",
        "\u591a\u4e91",
        "\u9634",
        "\u5c0f\u96e8",
        "\u9635\u96e8",
    ]
    moon_pool = [
        "\u65b0\u6708",
        "\u5ce8\u7709\u6708",
        "\u4e0a\u5f26\u6708",
        "\u76c8\u51f8\u6708",
        "\u6ee1\u6708",
        "\u4e8f\u51f8\u6708",
        "\u4e0b\u5f26\u6708",
        "\u6b8b\u6708",
    ]
    today = datetime.now().date()
    rows: list[dict[str, Any]] = []
    for i in range(7):
        day = today + timedelta(days=i)
        text_day = random.choice(weather_pool)
        rows.append(
            {
                "date": day.strftime("%m-%d"),
                "targetDate": day.strftime("%Y-%m-%d"),
                "tempMax": base_temp + random.randint(1, 5),
                "tempMin": base_temp - random.randint(1, 5),
                "textDay": text_day,
                "textNight": weather_pool[(weather_pool.index(text_day) + 1) % len(weather_pool)],
                "pop": random.randint(0, 65),
                "humidity": random.randint(38, 86),
                "windScaleDay": random.randint(1, 5),
                "pressure": random.randint(1002, 1019),
                "uvIndex": random.randint(2, 10),
                "sunrise": f"06:{random.randint(1, 5)}{random.randint(0, 9)}",
                "sunset": f"18:{random.randint(0, 4)}{random.randint(0, 9)}",
                "moonPhase": moon_pool[i % len(moon_pool)],
            }
        )
    return rows


def _parse_daily(daily_data: dict[str, Any], base_temp: int) -> list[dict[str, Any]]:
    if str(daily_data.get("code")) != "200":
        return _fallback_daily(base_temp)

    rows: list[dict[str, Any]] = []
    for day in (daily_data.get("daily") or [])[:7]:
        fx_date = str(day.get("fxDate", ""))
        date_label = fx_date[5:] if len(fx_date) >= 5 else fx_date
        pop = _safe_int(day.get("pop", day.get("precip", 0)))
        rows.append(
            {
                "date": date_label,
                "targetDate": fx_date,
                "tempMax": _safe_int(day.get("tempMax"), base_temp + 2),
                "tempMin": _safe_int(day.get("tempMin"), base_temp - 2),
                "textDay": str(day.get("textDay", "N/A")),
                "textNight": str(day.get("textNight", day.get("textDay", "N/A"))),
                "pop": max(0, min(100, pop)),
                "humidity": _safe_int(day.get("humidity"), random.randint(42, 84)),
                "windScaleDay": _safe_int(day.get("windScaleDay"), random.randint(1, 5)),
                "pressure": _safe_int(day.get("pressure"), random.randint(1004, 1018)),
                "uvIndex": _safe_int(day.get("uvIndex"), random.randint(2, 9)),
                "sunrise": str(day.get("sunrise", f"06:{random.randint(1, 5)}{random.randint(0, 9)}")),
                "sunset": str(day.get("sunset", f"18:{random.randint(0, 4)}{random.randint(0, 9)}")),
                "moonPhase": str(day.get("moonPhase", "\u672a\u77e5")),
            }
        )

    if not rows:
        return _fallback_daily(base_temp)
    return rows


def _payload_ok(payload: dict[str, Any] | None) -> bool:
    return str((payload or {}).get("code")) == "200"


def _fallback_hourly(base_temp: int, *, daily_pop: int = 0, weather_text: str = "多云") -> dict[str, list[int | str]]:
    result = {"times": [], "temps": [], "rains": []}
    rainy = daily_pop >= 35 or TOKEN_RAIN in weather_text or TOKEN_THUNDER in weather_text
    rain_peak_hour = 16 if rainy else 14
    for hour in range(24):
        result["times"].append(f"{hour:02d}:00")
        temp = base_temp + int(round(math.sin((hour - 6) / 24 * math.pi * 2) * 4))
        result["temps"].append(temp)
        if rainy:
            pop = max(0, daily_pop - abs(hour - rain_peak_hour) * 8)
        else:
            pop = max(0, daily_pop - abs(hour - rain_peak_hour) * 5)
        result["rains"].append(max(0, min(100, int(pop))))
    return result


def _warehouse_now_payload(row: dict[str, Any] | None) -> dict[str, Any]:
    if not row:
        return {}
    source_payload = row.get("source_payload") if isinstance(row.get("source_payload"), dict) else {}
    return {
        "text": str(row.get("weather_text") or source_payload.get("text") or "未知"),
        "temp": _safe_int(row.get("temperature"), _safe_int(source_payload.get("temp"), 20)),
        "feelsLike": _safe_int(row.get("feels_like"), _safe_int(source_payload.get("feelsLike"), _safe_int(row.get("temperature"), 20))),
        "humidity": _safe_int(row.get("humidity"), _safe_int(source_payload.get("humidity"), 60)),
        "windDir": str(row.get("wind_dir") or source_payload.get("windDir") or ""),
        "windSpeed": _safe_int(row.get("wind_speed"), _safe_int(source_payload.get("windSpeed"), 0)),
        "windScale": _safe_int(row.get("wind_scale"), _safe_int(source_payload.get("windScale"), 0)),
        "vis": _safe_int(row.get("visibility"), _safe_int(source_payload.get("vis", source_payload.get("visibility")), 0)),
        "obsTime": str(row.get("observed_at") or source_payload.get("obsTime") or row.get("created_at") or ""),
    }


def _serialize_hourly_snapshot_rows(rows: list[dict[str, Any]]) -> dict[str, list[int | str]]:
    result = {"times": [], "temps": [], "rains": []}
    for row in rows[:24]:
        forecast_time = str(row.get("forecast_time") or "")
        label = forecast_time[11:16] if len(forecast_time) >= 16 else f"{_safe_int(row.get('hour_index')):02d}:00"
        source_payload = row.get("source_payload") if isinstance(row.get("source_payload"), dict) else {}
        pop = source_payload.get("pop", row.get("precipitation_prob"))
        result["times"].append(label)
        result["temps"].append(_safe_int(row.get("temperature")))
        result["rains"].append(max(0, min(100, _safe_int(pop, 0))))
    return result


def _serialize_daily_snapshot_rows(rows: list[dict[str, Any]], base_temp: int) -> list[dict[str, Any]]:
    if not rows:
        return _fallback_daily(base_temp)
    result: list[dict[str, Any]] = []
    for row in rows[:7]:
        source_payload = row.get("source_payload") if isinstance(row.get("source_payload"), dict) else {}
        target_date = str(row.get("target_date") or "")
        date_label = target_date[5:] if len(target_date) >= 5 else target_date
        pop = _safe_int(source_payload.get("pop", row.get("precipitation", 0)), 0)
        result.append(
            {
                "date": date_label,
                "targetDate": target_date,
                "tempMax": _safe_int(row.get("temp_max"), base_temp + 2),
                "tempMin": _safe_int(row.get("temp_min"), base_temp - 2),
                "textDay": str(row.get("text_day") or source_payload.get("textDay") or "N/A"),
                "textNight": str(row.get("text_night") or source_payload.get("textNight", row.get("text_day") or "N/A")),
                "pop": max(0, min(100, pop)),
                "humidity": _safe_int(row.get("humidity"), _safe_int(source_payload.get("humidity"), random.randint(42, 84))),
                "windScaleDay": _safe_int(row.get("wind_scale_day"), _safe_int(source_payload.get("windScaleDay"), random.randint(1, 5))),
                "pressure": _safe_int(source_payload.get("pressure"), random.randint(1004, 1018)),
                "uvIndex": _safe_int(row.get("uv_index"), _safe_int(source_payload.get("uvIndex"), random.randint(2, 9))),
                "sunrise": str(row.get("sunrise") or source_payload.get("sunrise") or "--:--"),
                "sunset": str(row.get("sunset") or source_payload.get("sunset") or "--:--"),
                "moonPhase": str(row.get("moon_phase") or source_payload.get("moonPhase") or "未知"),
            }
        )
    return result or _fallback_daily(base_temp)


def _normalize_live_now_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    now = (payload or {}).get("now") or {}
    if not now:
        return {}
    return {
        "text": str(now.get("text") or "未知"),
        "temp": _safe_int(now.get("temp"), 20),
        "feelsLike": _safe_int(now.get("feelsLike"), _safe_int(now.get("temp"), 20)),
        "humidity": _safe_int(now.get("humidity"), 60),
        "windDir": str(now.get("windDir") or ""),
        "windSpeed": _safe_int(now.get("windSpeed"), 0),
        "windScale": _safe_int(now.get("windScale"), 0),
        "vis": _safe_int(now.get("vis"), 0),
        "obsTime": str(now.get("obsTime") or (payload or {}).get("updateTime") or ""),
    }


def _fetch_live_weather_bundle(city_id: str | None) -> dict[str, dict[str, Any] | None]:
    if not city_id:
        return {"current": None, "hourly": None, "daily": None}

    tasks = {
        "current": ("/v7/weather/now", {"location": city_id}, 300),
        "hourly": ("/v7/weather/24h", {"location": city_id}, 900),
        "daily": ("/v7/weather/7d", {"location": city_id}, 1200),
    }
    bundle: dict[str, dict[str, Any] | None] = {}
    with ThreadPoolExecutor(max_workers=3) as executor:
        futures = {
            key: executor.submit(_qweather_get, path, params, cache_ttl=ttl)
            for key, (path, params, ttl) in tasks.items()
        }
        for key, future in futures.items():
            try:
                bundle[key] = future.result()
            except Exception:
                bundle[key] = None
    return bundle


def _fetch_aqi(city_id: str | None, current_row: dict[str, Any] | None = None) -> tuple[int, str]:
    if city_id:
        payload = _qweather_get("/v7/air/now", {"location": city_id}, cache_ttl=900)
        if _payload_ok(payload):
            now = payload.get("now") or {}
            return _safe_int(now.get("aqi"), 0), str(now.get("category") or "未知")
    if current_row:
        return _safe_int(current_row.get("aqi"), 0), str(current_row.get("category") or "未知")
    return 0, "未知"


def _persist_live_weather_bundle(
    city: str,
    city_id: str,
    current_payload: dict[str, Any] | None,
    hourly_payload: dict[str, Any] | None,
    daily_payload: dict[str, Any] | None,
    aqi: int,
    category: str,
) -> None:
    if _payload_ok(current_payload):
        now = (current_payload or {}).get("now") or {}
        observed_at = str(now.get("obsTime") or (current_payload or {}).get("updateTime") or datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        _save_current_snapshot(
            DB_FILE,
            city=city,
            city_id=city_id,
            observed_at=observed_at,
            temperature=_safe_int(now.get("temp"), 0),
            feels_like=_safe_int(now.get("feelsLike"), _safe_int(now.get("temp"), 0)),
            weather_text=str(now.get("text") or ""),
            wind_dir=str(now.get("windDir") or ""),
            wind_speed=_safe_int(now.get("windSpeed"), 0),
            wind_scale=_safe_int(now.get("windScale"), 0),
            humidity=_safe_int(now.get("humidity"), 0),
            visibility=_safe_int(now.get("vis"), 0),
            aqi=aqi,
            category=category,
            source_payload={**now, "aqi": aqi, "category": category},
        )

    if _payload_ok(hourly_payload):
        hourly_rows = []
        for index, hour in enumerate((hourly_payload or {}).get("hourly") or []):
            hourly_rows.append(
                {
                    "forecast_time": str(hour.get("fxTime") or ""),
                    "hour_index": index,
                    "temperature": _safe_float(hour.get("temp"), 0.0),
                    "precipitation_prob": _safe_float(hour.get("pop"), 0.0),
                    "weather_text": str(hour.get("text") or ""),
                    "humidity": _safe_int(hour.get("humidity"), 0),
                    "wind_scale": _safe_int(hour.get("windScale"), 0),
                    "source_payload": hour,
                }
            )
        base_time = str((hourly_payload or {}).get("updateTime") or (hourly_rows[0]["forecast_time"] if hourly_rows else datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
        _save_hourly_snapshots(DB_FILE, city=city, city_id=city_id, forecast_base_time=base_time, rows=hourly_rows)

    if _payload_ok(daily_payload):
        daily_rows = []
        for index, day in enumerate((daily_payload or {}).get("daily") or [], start=1):
            daily_rows.append(
                {
                    "target_date": str(day.get("fxDate") or (datetime.now().date() + timedelta(days=index - 1)).strftime("%Y-%m-%d")),
                    "horizon_days": index,
                    "temp_max": _safe_float(day.get("tempMax"), 0.0),
                    "temp_min": _safe_float(day.get("tempMin"), 0.0),
                    "text_day": str(day.get("textDay") or ""),
                    "text_night": str(day.get("textNight") or day.get("textDay") or ""),
                    "wind_scale_day": _safe_int(day.get("windScaleDay"), 0),
                    "wind_scale_night": _safe_int(day.get("windScaleNight"), 0),
                    "precipitation": _safe_float(day.get("pop", day.get("precip", 0)), 0.0),
                    "uv_index": _safe_int(day.get("uvIndex"), 0),
                    "humidity": _safe_int(day.get("humidity"), 0),
                    "visibility": _safe_int(day.get("vis"), 0),
                    "cloud": _safe_int(day.get("cloud"), 0),
                    "sunrise": str(day.get("sunrise") or "--:--"),
                    "sunset": str(day.get("sunset") or "--:--"),
                    "moon_phase": str(day.get("moonPhase") or ""),
                    "source_payload": day,
                }
            )
        base_date = str((daily_payload or {}).get("updateTime") or datetime.now().strftime("%Y-%m-%d"))[:10]
        _save_daily_snapshots(DB_FILE, city=city, city_id=city_id, forecast_base_date=base_date, rows=daily_rows)


def _record_search(city: str, user_email: str | None, now_data: dict[str, Any], daily: list[dict[str, Any]]) -> None:
    actual_date = datetime.now().strftime("%Y-%m-%d")
    created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    owner = user_email or "system"
    try:
        with _get_db() as conn:
            conn.execute(
                """
                INSERT INTO search_logs (
                    city, weather, temperature, humidity, wind_scale, user_email, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    city,
                    str(now_data.get("text") or ""),
                    _safe_int(now_data.get("temp"), 0),
                    _safe_int(now_data.get("humidity"), 0),
                    _safe_int(now_data.get("windScale"), 0),
                    owner,
                    created_at,
                ),
            )
            conn.execute(
                """
                INSERT INTO actual_weather_snapshots (
                    city, actual_date, actual_temp, actual_weather, source_payload, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(city, actual_date) DO UPDATE SET
                    actual_temp = excluded.actual_temp,
                    actual_weather = excluded.actual_weather,
                    source_payload = excluded.source_payload,
                    created_at = excluded.created_at
                """,
                (
                    city,
                    actual_date,
                    _safe_float(now_data.get("temp"), 0.0),
                    str(now_data.get("text") or ""),
                    json.dumps(
                        {
                            "temp": _safe_float(now_data.get("temp"), 0.0),
                            "humidity": _safe_int(now_data.get("humidity"), 0),
                            "windScale": _safe_int(now_data.get("windScale"), 0),
                            "aqi": _safe_int(now_data.get("aqi"), 0),
                            "precipitationProb": _safe_int(daily[0].get("pop"), 0) if daily else 0,
                        },
                        ensure_ascii=False,
                    ),
                    created_at,
                ),
            )

            for index, day in enumerate(daily[:7], start=1):
                target_date = str(day.get("targetDate") or (datetime.now().date() + timedelta(days=index - 1)).strftime("%Y-%m-%d"))
                predicted_temp = round((_safe_float(day.get("tempMax"), 0.0) + _safe_float(day.get("tempMin"), 0.0)) / 2.0, 1)
                conn.execute(
                    """
                    INSERT INTO forecast_snapshots (
                        city, forecast_base_date, target_date, horizon_days, predicted_temp,
                        predicted_weather, user_email, source_payload, created_at, capture_source
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(city, forecast_base_date, target_date, user_email) DO UPDATE SET
                        predicted_temp = excluded.predicted_temp,
                        predicted_weather = excluded.predicted_weather,
                        source_payload = excluded.source_payload,
                        created_at = excluded.created_at,
                        capture_source = excluded.capture_source
                    """,
                    (
                        city,
                        actual_date,
                        target_date,
                        index,
                        predicted_temp,
                        str(day.get("textDay") or ""),
                        owner,
                        json.dumps(
                            {
                                "tempMax": _safe_float(day.get("tempMax"), 0.0),
                                "tempMin": _safe_float(day.get("tempMin"), 0.0),
                                "pop": _safe_int(day.get("pop"), 0),
                                "humidity": _safe_int(day.get("humidity"), 0),
                                "windScale": _safe_int(day.get("windScaleDay"), 0),
                                "weather": str(day.get("textDay") or ""),
                            },
                            ensure_ascii=False,
                        ),
                        created_at,
                        "weather_api",
                    ),
                )
    except sqlite3.Error:
        return


def _build_weather_compare(city: str, now_data: dict[str, Any], daily: list[dict[str, Any]]) -> dict[str, Any]:
    temp = _safe_int(now_data.get("temp"))
    weather_text = str(now_data.get("text", "N/A"))
    city_seed = sum(ord(ch) for ch in city) % 5
    yesterday_temp = temp - 2 + city_seed - 2
    history_temp = (
        round((daily[0]["tempMax"] + daily[0]["tempMin"]) / 2) - 1
        if daily
        else temp - 1
    )
    return {
        "realtime": {
            "label": "\u5b9e\u51b5",
            "temperature": temp,
            "weather": weather_text,
        },
        "yesterday": {
            "label": "\u6628\u65e5\u540c\u65f6",
            "temperature": yesterday_temp,
            "weather": daily[0]["textDay"] if daily else weather_text,
        },
        "historical": {
            "label": "\u5386\u53f2\u540c\u671f",
            "temperature": history_temp,
            "weather": daily[1]["textDay"] if len(daily) > 1 else weather_text,
        },
        "deltaYesterday": temp - yesterday_temp,
        "deltaHistorical": temp - history_temp,
    }


def _build_alerts(
    city: str,
    now_data: dict[str, Any],
    daily: list[dict[str, Any]],
    aqi: int,
    category: str,
) -> list[dict[str, str]]:
    def _alert_level(level_name: str) -> str:
        if level_name in {"红色", "橙色"}:
            return "warning"
        if level_name in {"黄色", "蓝色"}:
            return "watch"
        return "info"

    def _query_official_alerts(target_city: str, *, refresh_if_empty: bool = False) -> list[dict[str, str]]:
        base = _normalize_city_name(target_city)
        keywords = [item for item in {target_city, base, f"{base}市", f"{base}区", f"{base}县"} if item]
        if not keywords:
            return []

        def _fetch_rows() -> list[dict[str, Any]]:
            clauses: list[str] = []
            params: list[Any] = []
            for token in keywords:
                for column in ("region", "title", "content"):
                    clauses.append(f"{column} LIKE ?")
                    params.append(f"%{token}%")
            sql = f"""
                SELECT source_name, title, region, warning_type, warning_level, content, published_at
                FROM crawled_weather_alerts
                WHERE published_at >= datetime('now', '-5 day')
                  AND ({' OR '.join(clauses)})
                ORDER BY datetime(published_at) DESC, id DESC
                LIMIT 3
            """
            with _get_db() as conn:
                return [dict(item) for item in conn.execute(sql, params).fetchall()]

        rows = _fetch_rows()
        if not rows and refresh_if_empty:
            try:
                _refresh_weather_alerts(DB_FILE)
                rows = _fetch_rows()
            except Exception:
                rows = []

        normalized: list[dict[str, str]] = []
        for row in rows:
            warning_type = str(row.get("warning_type") or "综合")
            warning_level = str(row.get("warning_level") or "未知")
            region = str(row.get("region") or target_city)
            published_at = str(row.get("published_at") or "")
            content = str(row.get("content") or "").strip()
            detail = " · ".join(
                part
                for part in (region, published_at[:16].replace("T", " "), content[:54])
                if part
            )
            normalized.append(
                {
                    "level": _alert_level(warning_level),
                    "title": f"{warning_type}{warning_level}预警",
                    "detail": detail,
                    "source": str(row.get("source_name") or "官方预警"),
                }
            )
        return normalized

    temp = _safe_int(now_data.get("temp"))
    wind_scale = _safe_int(now_data.get("windScale"))
    weather_text = str(now_data.get("text", ""))
    today_pop = _safe_int(daily[0].get("pop"), 0) if daily else 0

    alerts: list[dict[str, str]] = _query_official_alerts(city, refresh_if_empty=True)
    if temp >= 35:
        alerts.append(
            {
                "level": "warning",
                "title": "\u9ad8\u6e29\u9884\u8b66",
                "detail": f"{city}\u5f53\u524d\u6c14\u6e29 {temp}\u2103\uff0c\u5efa\u8bae\u907f\u5f00\u5348\u540e\u66b4\u6652\u65f6\u6bb5\u3002",
            }
        )
    elif temp <= 2:
        alerts.append(
            {
                "level": "watch",
                "title": "\u4f4e\u6e29\u63d0\u9192",
                "detail": f"{city}\u5f53\u524d\u6c14\u6e29\u504f\u4f4e\uff0c\u5916\u51fa\u8bf7\u6ce8\u610f\u4fdd\u6696\u548c\u9632\u98ce\u3002",
            }
        )

    if today_pop >= 75 or TOKEN_RAIN in weather_text or TOKEN_THUNDER in weather_text:
        alerts.append(
            {
                "level": "warning" if today_pop >= 85 else "watch",
                "title": "\u964d\u6c34\u98ce\u9669",
                "detail": f"\u4eca\u5929\u964d\u6c34\u6982\u7387\u7ea6 {today_pop}%\uff0c\u5efa\u8bae\u968f\u8eab\u643a\u5e26\u96e8\u5177\u5e76\u9884\u7559\u51fa\u884c\u65f6\u95f4\u3002",
            }
        )

    if wind_scale >= 6:
        alerts.append(
            {
                "level": "watch",
                "title": "\u5927\u98ce\u63d0\u9192",
                "detail": f"{city}\u98ce\u529b\u8fbe {wind_scale} \u7ea7\uff0c\u6237\u5916\u6d3b\u52a8\u548c\u9a91\u884c\u4f53\u9a8c\u4f1a\u660e\u663e\u53d7\u5f71\u54cd\u3002",
            }
        )

    if aqi >= 101:
        alerts.append(
            {
                "level": "watch",
                "title": "\u7a7a\u6c14\u8d28\u91cf\u63d0\u9192",
                "detail": f"AQI {aqi}\uff08{category}\uff09\uff0c\u957f\u65f6\u95f4\u6237\u5916\u6d3b\u52a8\u5efa\u8bae\u9002\u5ea6\u51cf\u91cf\u3002",
            }
        )

    if not alerts:
        alerts.append(
            {
                "level": "info",
                "title": "\u5929\u6c14\u5e73\u7a33",
                "detail": f"{city}\u5f53\u524d\u5929\u6c14\u603b\u4f53\u5e73\u7a33\uff0c\u9002\u5408\u6309\u8ba1\u5212\u5b89\u6392\u51fa\u884c\u3002",
            }
        )

    deduped: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()
    for item in alerts:
        key = (str(item.get("title") or ""), str(item.get("detail") or ""))
        if key in seen:
            continue
        seen.add(key)
        deduped.append(item)
    return deduped[:3]


def _build_astro_snapshot(daily: list[dict[str, Any]]) -> dict[str, Any]:
    today = daily[0] if daily else {}
    return {
        "sunrise": str(today.get("sunrise", "--:--")),
        "sunset": str(today.get("sunset", "--:--")),
        "uvIndex": _safe_int(today.get("uvIndex"), 0),
        "moonPhase": str(today.get("moonPhase", "\u672a\u77e5")),
    }


def _build_travel_timeline(hourly: dict[str, list[int | str]]) -> list[dict[str, Any]]:
    timeline: list[dict[str, Any]] = []
    times = hourly.get("times") or []
    temps = hourly.get("temps") or []
    rains = hourly.get("rains") or []
    for time_label, temp_raw, rain_raw in zip(times[:16], temps[:16], rains[:16]):
        temp = _safe_int(temp_raw, 0)
        rain = _safe_int(rain_raw, 0)
        comfort_penalty = abs(temp - 22) * 2.6
        rain_penalty = rain * 0.45
        score = int(max(0, min(100, round(100 - comfort_penalty - rain_penalty))))
        if score >= 82:
            tag = "\u6700\u8212\u9002\u65f6\u6bb5"
            tip = "\u9002\u5408\u901a\u52e4\u3001\u904b\u52a8\u6216\u6237\u5916\u4f11\u95f2"
        elif score <= 46:
            tag = "\u9700\u6ce8\u610f\u65f6\u6bb5"
            tip = "\u5efa\u8bae\u7f29\u77ed\u505c\u7559\u65f6\u95f4\uff0c\u63d0\u524d\u505a\u597d\u51c6\u5907"
        else:
            tag = "\u4e00\u822c"
            tip = "\u6309\u7167\u5e38\u89c4\u8282\u594f\u51fa\u884c\u5373\u53ef"
        timeline.append(
            {
                "time": str(time_label),
                "score": score,
                "rain": rain,
                "temp": temp,
                "tag": tag,
                "tip": tip,
            }
        )
    return timeline


def _build_weather_summary(
    city: str,
    now_data: dict[str, Any],
    daily: list[dict[str, Any]],
    scenes: list[dict[str, Any]],
    compare: dict[str, Any],
    alerts: list[dict[str, str]],
    astro: dict[str, Any],
) -> str:
    weather_text = str(now_data.get("text", "N/A"))
    temp = _safe_int(now_data.get("temp"))
    feels_like = _safe_int(now_data.get("feelsLike"), temp)
    today_pop = _safe_int(daily[0].get("pop"), 0) if daily else 0
    return (
        f"{city}\u5f53\u524d {weather_text}\uff0c\u6c14\u6e29 {temp}\u2103\uff0c\u4f53\u611f {feels_like}\u2103\u3002"
        f"\u4eca\u5929\u964d\u6c34\u6982\u7387\u7ea6 {today_pop}%\uff0c\u65e5\u51fa {astro['sunrise']}\uff0c\u65e5\u843d {astro['sunset']}\u3002"
    )


def _apply_personalization_to_scenes(
    scenes: list[dict[str, Any]],
    scoring: dict[str, Any],
    *,
    city: str,
    now_data: dict[str, Any],
    daily: list[dict[str, Any]],
    aqi: int,
    user_email: str | None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if not user_email:
        return scenes, scoring

    model_run = _ensure_personalized_model(user_email)
    if not model_run:
        scoring["personalized_enabled"] = False
        return scenes, scoring

    weather_snapshot = {
        "city": city,
        "weather": str(now_data.get("text") or ""),
        "temperature": _safe_int(now_data.get("temp")),
        "humidity": _safe_int(now_data.get("humidity")),
        "windScale": _safe_int(now_data.get("windScale")),
        "aqi": aqi,
        "precipitation_prob": _safe_int(daily[0].get("pop"), 0) if daily else 0,
    }
    scene_details = dict(scoring.get("scene_details") or {})
    personalized_rows: list[dict[str, Any]] = []
    for scene in scenes:
        scene_key = str(scene.get("key") or "")
        adjustment = _apply_personalized_adjustment(
            scene_key,
            weather_snapshot,
            _safe_float(scene.get("score"), 0.0),
            model_run,
        )
        detail = dict(scene_details.get(scene_key) or {})
        detail.update(adjustment)
        detail["score"] = adjustment["corrected_score"]
        scene_details[scene_key] = detail
        personalized_rows.append(
            {
                **scene,
                **adjustment,
                "score": adjustment["corrected_score"],
                "desc": detail.get("summary") or scene.get("desc"),
            }
        )

    personalized_rows.sort(key=lambda item: (-_safe_float(item.get("score"), 0.0), str(item.get("key") or "")))
    weights = (scoring.get("profile") or {}).get("sceneWeights") or _default_scoring_preferences()["sceneWeights"]
    weighted_sum = 0.0
    weight_total = 0.0
    for row in personalized_rows:
        weight = _safe_float(weights.get(str(row.get("key") or ""), 1.0), 1.0)
        weighted_sum += _safe_float(row.get("score"), 0.0) * weight
        weight_total += weight
    composite = round(weighted_sum / max(1.0, weight_total), 1)
    scoring["scene_details"] = scene_details
    scoring["baseCompositeScore"] = scoring.get("compositeScore")
    scoring["compositeScore"] = composite
    scoring["corrected_score"] = composite
    scoring["grade"] = _score_grade_basic(composite)
    scoring["personalized_enabled"] = True
    scoring["personalized_model_version"] = (model_run.get("artifact") or {}).get("model_version", model_run.get("model_version"))
    return personalized_rows, scoring


def _build_history_trend(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[str, dict[str, Any]] = {}
    for row in rows:
        date_key = str(row.get("created_at", ""))[:10]
        if not date_key:
            continue
        bucket = buckets.setdefault(
            date_key,
            {
                "date": date_key,
                "count": 0,
                "tempSum": 0,
                "humiditySum": 0,
                "windSum": 0,
                "rainyCount": 0,
            },
        )
        bucket["count"] += 1
        bucket["tempSum"] += _safe_int(row.get("temperature"))
        bucket["humiditySum"] += _safe_int(row.get("humidity"))
        bucket["windSum"] += _safe_int(row.get("wind_scale", row.get("windScale")))
        weather_text = str(row.get("weather", ""))
        if TOKEN_RAIN in weather_text or TOKEN_THUNDER in weather_text:
            bucket["rainyCount"] += 1

    trend: list[dict[str, Any]] = []
    for date_key in sorted(buckets.keys()):
        bucket = buckets[date_key]
        count = max(1, _safe_int(bucket["count"], 1))
        trend.append(
            {
                "date": date_key,
                "avgTemp": round(bucket["tempSum"] / count, 1),
                "avgHumidity": round(bucket["humiditySum"] / count, 1),
                "avgWindScale": round(bucket["windSum"] / count, 1),
                "rainyCount": bucket["rainyCount"],
                "count": count,
            }
        )
    return trend


def _build_overview_report(
    days: int,
    rows: list[dict[str, Any]],
    weather_tags: dict[str, int],
    top_city: list[tuple[str, int]],
) -> str:
    if not rows:
        return f"\u8fc7\u53bb {days} \u5929\u6682\u65e0\u53ef\u5206\u6790\u8bb0\u5f55\uff0c\u7cfb\u7edf\u4f1a\u5728\u65b0\u7684\u5929\u6c14\u67e5\u8be2\u540e\u81ea\u52a8\u79ef\u7d2f\u6570\u636e\u3002"

    dominant_weather = max(weather_tags.items(), key=lambda item: item[1])[0]
    dominant_label = {
        "sunny": "\u6674\u6717",
        "cloudy": "\u591a\u4e91/\u9634\u5929",
        "rainy": "\u964d\u6c34",
        "snowy": "\u964d\u96ea",
        "other": "\u590d\u5408\u5929\u6c14",
    }.get(dominant_weather, "\u590d\u5408\u5929\u6c14")
    hot_top = max((_safe_int(row.get("temperature"), -999) for row in rows), default=0)
    windy_top = max((_safe_int(row.get("wind_scale"), -999) for row in rows), default=0)
    city_text = "\u3001".join(city for city, _ in top_city[:3]) if top_city else "\u6682\u65e0"
    return (
        f"\u8fc7\u53bb {days} \u5929\u5171\u7d2f\u8ba1 {len(rows)} \u6761\u5929\u6c14\u67e5\u8be2\u8bb0\u5f55\uff0c"
        f"\u5929\u6c14\u4ee5 {dominant_label} \u4e3a\u4e3b\uff0c\u6700\u9ad8\u8bb0\u5f55\u6e29\u5ea6 {hot_top}\u2103\uff0c\u6700\u5927\u8bb0\u5f55\u98ce\u529b {windy_top} \u7ea7\u3002"
        f"\u9ad8\u9891\u5173\u6ce8\u57ce\u5e02\u4e3a {city_text}\uff0c\u53ef\u4ee5\u4f5c\u4e3a\u7b54\u8fa9\u65f6\u5c55\u793a\u201c\u7528\u6237\u5173\u6ce8\u504f\u597d + \u5929\u6c14\u53d8\u5316\u201d\u7684\u4e3b\u8981\u6837\u672c\u3002"
    )


def _synthetic_history_daily(city: str, weather_date: str, index: int = 0) -> dict[str, Any]:
    try:
        target_day = datetime.strptime(weather_date, "%Y-%m-%d")
    except ValueError:
        target_day = datetime.now()
    metrics = _synthetic_city_metrics(city, target_day, index)
    weather_pool = ["晴", "多云", "阴", "小雨", "阵雨"]
    weather_text = weather_pool[(sum(ord(ch) for ch in city) + target_day.timetuple().tm_yday + index) % len(weather_pool)]
    return {
        "city": city,
        "weather_date": weather_date,
        "high_temp": round(metrics["avgTemp"] + 2.0, 1),
        "low_temp": round(metrics["avgTemp"] - 2.0, 1),
        "avg_temp": metrics["avgTemp"],
        "weather_text": weather_text,
        "humidity_avg": metrics["avgHumidity"],
        "wind_scale_avg": metrics["avgWindScale"],
        "source_type": "synthetic",
        "source_payload": {"seed": "synthetic_city_metrics"},
    }


def _sync_historical_weather_daily(*, days: int = 730, city: str | None = None) -> dict[str, Any]:
    start_date = (datetime.now().date() - timedelta(days=max(1, days - 1))).strftime("%Y-%m-%d")
    params: list[Any] = [start_date]
    city_filter_sql = ""
    if city:
        city_filter_sql = " AND city = ?"
        params.append(city)

    with _get_db() as conn:
        log_rows = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT city, date(created_at) AS weather_date, weather, temperature, humidity, wind_scale, created_at
                FROM search_logs
                WHERE date(created_at) >= date(?){city_filter_sql}
                ORDER BY created_at ASC
                """,
                params,
            ).fetchall()
        ]
        actual_rows = [
            dict(row)
            for row in conn.execute(
                f"""
                SELECT city, actual_date AS weather_date, actual_temp, actual_weather, source_payload
                FROM actual_weather_snapshots
                WHERE date(actual_date) >= date(?){city_filter_sql}
                ORDER BY actual_date ASC
                """,
                params,
            ).fetchall()
        ]

        buckets: dict[tuple[str, str], dict[str, Any]] = {}
        for row in log_rows:
            key = (str(row.get("city") or ""), str(row.get("weather_date") or ""))
            if not key[0] or not key[1]:
                continue
            bucket = buckets.setdefault(
                key,
                {
                    "city": key[0],
                    "weather_date": key[1],
                    "temps": [],
                    "humidities": [],
                    "winds": [],
                    "weatherCounter": {},
                    "source_payload": {"searchLogCount": 0},
                },
            )
            bucket["temps"].append(_safe_float(row.get("temperature"), 0.0))
            bucket["humidities"].append(_safe_float(row.get("humidity"), 0.0))
            bucket["winds"].append(_safe_float(row.get("wind_scale"), 0.0))
            weather_text = str(row.get("weather") or "")
            if weather_text:
                bucket["weatherCounter"][weather_text] = bucket["weatherCounter"].get(weather_text, 0) + 1
            bucket["source_payload"]["searchLogCount"] += 1

        for row in actual_rows:
            key = (str(row.get("city") or ""), str(row.get("weather_date") or ""))
            if not key[0] or not key[1]:
                continue
            bucket = buckets.setdefault(
                key,
                {
                    "city": key[0],
                    "weather_date": key[1],
                    "temps": [],
                    "humidities": [],
                    "winds": [],
                    "weatherCounter": {},
                    "source_payload": {"searchLogCount": 0},
                },
            )
            bucket["temps"].append(_safe_float(row.get("actual_temp"), 0.0))
            actual_weather = str(row.get("actual_weather") or "")
            if actual_weather:
                bucket["weatherCounter"][actual_weather] = bucket["weatherCounter"].get(actual_weather, 0) + 2
            try:
                payload = json.loads(str(row.get("source_payload") or "{}"))
            except (TypeError, ValueError):
                payload = {}
            bucket["humidities"].append(_safe_float(payload.get("humidity"), 0.0))
            bucket["winds"].append(_safe_float(payload.get("windScale"), 0.0))
            bucket["source_payload"]["actualSnapshot"] = payload

        if not buckets and city:
            synthetic_rows = [
                _synthetic_history_daily(city, (datetime.now().date() - timedelta(days=offset)).strftime("%Y-%m-%d"), offset)
                for offset in range(min(120, days))
            ]
            now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            conn.executemany(
                """
                INSERT INTO historical_weather_daily (
                    city, weather_date, high_temp, low_temp, avg_temp, weather_text,
                    humidity_avg, wind_scale_avg, source_type, source_payload, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(city, weather_date) DO UPDATE SET
                    high_temp = excluded.high_temp,
                    low_temp = excluded.low_temp,
                    avg_temp = excluded.avg_temp,
                    weather_text = excluded.weather_text,
                    humidity_avg = excluded.humidity_avg,
                    wind_scale_avg = excluded.wind_scale_avg,
                    source_type = excluded.source_type,
                    source_payload = excluded.source_payload,
                    updated_at = excluded.updated_at
                """,
                [
                    (
                        item["city"],
                        item["weather_date"],
                        item["high_temp"],
                        item["low_temp"],
                        item["avg_temp"],
                        item["weather_text"],
                        item["humidity_avg"],
                        item["wind_scale_avg"],
                        item["source_type"],
                        json.dumps(item["source_payload"], ensure_ascii=False),
                        now_text,
                        now_text,
                    )
                    for item in synthetic_rows
                ],
            )
            return {"recordCount": len(synthetic_rows), "cityCount": 1, "mode": "synthetic"}

        rows_to_upsert: list[tuple[Any, ...]] = []
        now_text = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        for index, ((bucket_city, weather_date), bucket) in enumerate(sorted(buckets.items())):
            temps = [value for value in bucket["temps"] if value or value == 0]
            humidities = [value for value in bucket["humidities"] if value or value == 0]
            winds = [value for value in bucket["winds"] if value or value == 0]
            fallback = _synthetic_history_daily(bucket_city, weather_date, index)
            weather_counter = bucket.get("weatherCounter") or {}
            weather_text = max(weather_counter.items(), key=lambda item: item[1])[0] if weather_counter else fallback["weather_text"]
            source_type = "actual_snapshot+search_logs" if bucket["source_payload"].get("actualSnapshot") else "search_logs"
            if not bucket.get("source_payload", {}).get("searchLogCount"):
                source_type = "actual_snapshot"
            rows_to_upsert.append(
                (
                    bucket_city,
                    weather_date,
                    round(max(temps), 1) if temps else fallback["high_temp"],
                    round(min(temps), 1) if temps else fallback["low_temp"],
                    round(sum(temps) / len(temps), 1) if temps else fallback["avg_temp"],
                    weather_text,
                    round(sum(humidities) / len(humidities), 1) if humidities else fallback["humidity_avg"],
                    round(sum(winds) / len(winds), 1) if winds else fallback["wind_scale_avg"],
                    source_type,
                    json.dumps(bucket.get("source_payload") or {}, ensure_ascii=False),
                    now_text,
                    now_text,
                )
            )

        if rows_to_upsert:
            conn.executemany(
                """
                INSERT INTO historical_weather_daily (
                    city, weather_date, high_temp, low_temp, avg_temp, weather_text,
                    humidity_avg, wind_scale_avg, source_type, source_payload, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(city, weather_date) DO UPDATE SET
                    high_temp = excluded.high_temp,
                    low_temp = excluded.low_temp,
                    avg_temp = excluded.avg_temp,
                    weather_text = excluded.weather_text,
                    humidity_avg = excluded.humidity_avg,
                    wind_scale_avg = excluded.wind_scale_avg,
                    source_type = excluded.source_type,
                    source_payload = excluded.source_payload,
                    updated_at = excluded.updated_at
                """,
                rows_to_upsert,
            )

    return {
        "recordCount": len(rows_to_upsert),
        "cityCount": len({row[0] for row in rows_to_upsert}),
        "mode": "aggregated",
    }


def _query_historical_weather_daily(
    city: str,
    start_date: str,
    end_date: str,
) -> list[dict[str, Any]]:
    with _get_db() as conn:
        rows = [
            dict(row)
            for row in conn.execute(
                """
                SELECT city, weather_date, high_temp, low_temp, avg_temp, weather_text,
                       humidity_avg, wind_scale_avg, source_type, source_payload, created_at, updated_at
                FROM historical_weather_daily
                WHERE city = ? AND weather_date >= date(?) AND weather_date <= date(?)
                ORDER BY weather_date ASC
                """,
                (city, start_date, end_date),
            ).fetchall()
        ]
    for row in rows:
        try:
            row["source_payload"] = json.loads(str(row.get("source_payload") or "{}"))
        except (TypeError, ValueError):
            row["source_payload"] = {}
    return rows


def _weather_tag_key(text: str) -> str:
    value = str(text or "")
    if "雪" in value:
        return "snowy"
    if "雨" in value or "雷" in value:
        return "rainy"
    if "阴" in value or "云" in value:
        return "cloudy"
    if "晴" in value:
        return "sunny"
    return "other"

def _build_history_library_report(days: int = 365, city: str | None = None) -> dict[str, Any]:
    start_date = (datetime.now().date() - timedelta(days=max(1, days - 1))).strftime("%Y-%m-%d")
    sql = """
        SELECT city, weather_date, high_temp, low_temp, avg_temp, weather_text,
               humidity_avg, wind_scale_avg, source_type
        FROM historical_weather_daily
        WHERE weather_date >= date(?)
    """
    params: list[Any] = [start_date]
    if city:
        sql += " AND city = ?"
        params.append(city)
    sql += " ORDER BY weather_date DESC, city ASC"

    with _get_db() as conn:
        rows = [dict(row) for row in conn.execute(sql, params).fetchall()]

    if not rows and city:
        _sync_historical_weather_daily(days=max(180, days), city=city)
        with _get_db() as conn:
            rows = [dict(row) for row in conn.execute(sql, params).fetchall()]

    weather_tags = {"sunny": 0, "cloudy": 0, "rainy": 0, "snowy": 0, "other": 0}
    source_types: dict[str, int] = {}
    city_counter: dict[str, int] = {}
    for row in rows:
        weather_tags[_weather_tag_key(str(row.get("weather_text") or ""))] += 1
        source_name = str(row.get("source_type") or "unknown")
        source_types[source_name] = source_types.get(source_name, 0) + 1
        city_name = _clean_city_label(row.get("city"))
        if city_name:
            city_counter[city_name] = city_counter.get(city_name, 0) + 1

    hottest = sorted(rows, key=lambda item: _safe_float(item.get("high_temp"), -999), reverse=True)[:8]
    coldest = sorted(rows, key=lambda item: _safe_float(item.get("low_temp"), 999))[:8]
    avg_temp = round(sum(_safe_float(row.get("avg_temp"), 0.0) for row in rows) / max(1, len(rows)), 1)
    avg_humidity = round(sum(_safe_float(row.get("humidity_avg"), 0.0) for row in rows) / max(1, len(rows)), 1)
    avg_wind = round(sum(_safe_float(row.get("wind_scale_avg"), 0.0) for row in rows) / max(1, len(rows)), 1)
    top_cities = [
        {"city": name, "count": count}
        for name, count in sorted(city_counter.items(), key=lambda item: (-item[1], item[0]))[:8]
    ]
    latest_date = rows[0]["weather_date"] if rows else ""
    report = (
        (
            f"历史天气库近 {days} 天累计沉淀 {len(rows)} 条日级天气记录，覆盖 {len(city_counter)} 个城市。"
            f"平均气温 {avg_temp}℃、平均湿度 {avg_humidity}% 、平均风力 {avg_wind} 级。"
        )
        if rows
        else f"历史天气库近 {days} 天暂无可分析记录，建议先执行一次历史同步。"
    )

    return {
        "summary": {
            "days": days,
            "rowCount": len(rows),
            "cityCount": len(city_counter),
            "latestDate": latest_date,
            "avgTemp": avg_temp if rows else 0,
            "avgHumidity": avg_humidity if rows else 0,
            "avgWindScale": avg_wind if rows else 0,
        },
        "weatherTags": weather_tags,
        "sourceTypes": source_types,
        "topCities": top_cities,
        "hottestDays": [{**item, "city": _clean_city_label(item.get("city"))} for item in hottest],
        "coldestDays": [{**item, "city": _clean_city_label(item.get("city"))} for item in coldest],
        "recentRows": [{**item, "city": _clean_city_label(item.get("city"))} for item in rows[:12]],
        "report": report,
    }


def _build_history_city_report(city: str, days: int = 90) -> dict[str, Any]:
    city_name = city.strip() or "北京"
    end_date = datetime.now().date()
    start_date = end_date - timedelta(days=max(1, days - 1))
    rows = _query_historical_weather_daily(city_name, start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d"))
    if not rows:
        _sync_historical_weather_daily(days=max(180, days), city=city_name)
        rows = _query_historical_weather_daily(city_name, start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d"))

    row_map = {str(item.get("weather_date") or ""): item for item in rows}
    series: list[dict[str, Any]] = []
    source_mix: dict[str, int] = {}
    for index in range(days):
        target_day = start_date + timedelta(days=index)
        date_key = target_day.strftime("%Y-%m-%d")
        row = row_map.get(date_key)
        if not row:
            row = _synthetic_history_daily(city_name, date_key, index)
        source_name = str(row.get("source_type") or "synthetic")
        source_mix[source_name] = source_mix.get(source_name, 0) + 1
        series.append(
            {
                "date": date_key,
                "highTemp": round(_safe_float(row.get("high_temp"), 0.0), 1),
                "lowTemp": round(_safe_float(row.get("low_temp"), 0.0), 1),
                "avgTemp": round(_safe_float(row.get("avg_temp"), 0.0), 1),
                "humidityAvg": round(_safe_float(row.get("humidity_avg"), 0.0), 1),
                "windScaleAvg": round(_safe_float(row.get("wind_scale_avg"), 0.0), 1),
                "weatherText": str(row.get("weather_text") or ""),
                "sourceType": source_name,
            }
        )

    avg_temp = round(sum(item["avgTemp"] for item in series) / max(1, len(series)), 1)
    avg_humidity = round(sum(item["humidityAvg"] for item in series) / max(1, len(series)), 1)
    avg_wind = round(sum(item["windScaleAvg"] for item in series) / max(1, len(series)), 1)
    source_summary = "、".join(f"{name} {count} 天" for name, count in sorted(source_mix.items(), key=lambda item: (-item[1], item[0]))[:3])
    hottest = max(series, key=lambda item: item["highTemp"]) if series else None
    coldest = min(series, key=lambda item: item["lowTemp"]) if series else None
    if rows:
        report = (
            f"{city_name} 近 {days} 天共有 {len(rows)} 天历史样本，平均气温 {avg_temp}℃、平均湿度 {avg_humidity}% 、平均风力 {avg_wind} 级。"
            f"数据来源以 {source_summary or '历史聚合样本'} 为主。"
        )
    else:
        report = f"{city_name} 近 {days} 天暂无已入库历史样本，系统已尝试使用补全样本维持趋势分析。"

    return {
        "city": city_name,
        "days": days,
        "summary": {
            "avgTemp": avg_temp if series else 0,
            "avgHumidity": avg_humidity if series else 0,
            "avgWindScale": avg_wind if series else 0,
            "latestWeather": series[-1]["weatherText"] if series else "",
            "rowCount": len(rows),
            "sampleDays": sum(1 for item in series if item["sourceType"] != "synthetic"),
            "hottestDay": hottest,
            "coldestDay": coldest,
        },
        "sourceMix": source_mix,
        "series": series,
        "report": report,
    }


def _query_search_history_rows(
    *,
    limit: int = 120,
    city: str | None = None,
    date_value: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    email: str | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT city, weather, temperature, humidity, wind_scale, user_email, created_at
        FROM search_logs
        WHERE 1 = 1
    """
    params: list[Any] = []
    if city:
        sql += " AND city = ?"
        params.append(city)
    if date_value:
        sql += " AND date(created_at) = date(?)"
        params.append(date_value)
    else:
        if date_from:
            sql += " AND date(created_at) >= date(?)"
            params.append(date_from)
        if date_to:
            sql += " AND date(created_at) <= date(?)"
            params.append(date_to)
    if email:
        sql += " AND lower(trim(coalesce(user_email, ''))) = ?"
        params.append(email.lower())
    sql += " ORDER BY datetime(created_at) DESC, id DESC LIMIT ?"
    params.append(limit)
    with _get_db() as conn:
        return [dict(item) for item in conn.execute(sql, params).fetchall()]


def _history_library_fallback_rows(
    *,
    city: str | None,
    date_value: str | None,
    date_from: str | None,
    date_to: str | None,
    limit: int,
) -> list[dict[str, Any]]:
    if date_value:
        start_date = date_value
        end_date = date_value
    else:
        end_date = date_to or datetime.now().strftime("%Y-%m-%d")
        start_date = date_from or (datetime.now().date() - timedelta(days=max(1, limit) - 1)).strftime("%Y-%m-%d")
    if city:
        rows = _query_historical_weather_daily(city, start_date, end_date)
    else:
        with _get_db() as conn:
            rows = [
                dict(item)
                for item in conn.execute(
                    """
                    SELECT city, weather_date, avg_temp, humidity_avg, wind_scale_avg, weather_text, source_type
                    FROM historical_weather_daily
                    WHERE weather_date >= date(?) AND weather_date <= date(?)
                    ORDER BY weather_date DESC, city ASC
                    LIMIT ?
                    """,
                    (start_date, end_date, limit),
                ).fetchall()
            ]
    selected_rows = list(reversed(rows[-limit:]))
    results: list[dict[str, Any]] = []
    for row in selected_rows:
        weather_date = str(row.get("weather_date") or "")
        results.append(
            {
                "city": _clean_city_label(row.get("city")),
                "weather": str(row.get("weather_text") or ""),
                "temperature": round(_safe_float(row.get("avg_temp"), 0.0), 1),
                "humidity": round(_safe_float(row.get("humidity_avg"), 0.0), 1),
                "wind_scale": round(_safe_float(row.get("wind_scale_avg"), 0.0), 1),
                "user_email": "history_library",
                "created_at": f"{weather_date} 12:00:00",
                "source": "historical_library",
            }
        )
    return results


def _build_search_history_payload(
    *,
    limit: int = 120,
    city: str | None = None,
    date_value: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    email: str | None = None,
) -> dict[str, Any]:
    rows = _query_search_history_rows(
        limit=limit,
        city=city,
        date_value=date_value,
        date_from=date_from,
        date_to=date_to,
        email=email,
    )
    source = "search_logs"
    if not rows:
        rows = _history_library_fallback_rows(
            city=city,
            date_value=date_value,
            date_from=date_from,
            date_to=date_to,
            limit=limit,
        )
        source = "historical_library" if rows else "empty"

    normalized_rows = []
    for row in rows:
        normalized_rows.append(
            {
                **row,
                "city": _clean_city_label(row.get("city")),
                "source": row.get("source") or source,
            }
        )
    trend = _build_history_trend(normalized_rows)
    report = (
        f"当前返回 {len(normalized_rows)} 条{'查询记录' if source == 'search_logs' else '历史库回退记录'}。"
        if normalized_rows
        else "当前没有可展示的查询记录或历史库样本。"
    )
    return {"rows": normalized_rows, "trend": trend, "source": source, "report": report}


def _build_insights_overview(days: int, email: str | None = None) -> dict[str, Any]:
    sql = """
        SELECT city, weather, user_email, created_at
        FROM search_logs
        WHERE datetime(created_at) >= datetime('now', ?)
    """
    params: list[Any] = [f"-{days} day"]
    if email:
        sql += " AND lower(trim(coalesce(user_email, ''))) = ?"
        params.append(email.lower())
    sql += " ORDER BY datetime(created_at) DESC, id DESC LIMIT 500"
    with _get_db() as conn:
        rows = [dict(item) for item in conn.execute(sql, params).fetchall()]

    weather_tags = {"sunny": 0, "cloudy": 0, "rainy": 0, "snowy": 0, "other": 0}
    hour_counter = [0] * 8
    city_counter: dict[str, int] = {}
    for row in rows:
        city_name = _clean_city_label(row.get("city"))
        city_counter[city_name] = city_counter.get(city_name, 0) + 1
        weather_tags[_weather_tag_key(str(row.get("weather") or ""))] += 1
        created_at = str(row.get("created_at") or "")
        try:
            hour = int(created_at[11:13])
            if 0 <= hour < 24:
                hour_counter[hour // 3] += 1
        except (TypeError, ValueError):
            continue

    if not rows:
        history_payload = _build_history_library_report(days)
        return {
            "summary": {
                "days": days,
                "queryCount": 0,
                "cityCount": history_payload["summary"]["cityCount"],
            },
            "weatherTags": history_payload.get("weatherTags", weather_tags),
            "topCity": history_payload.get("topCities", []),
            "recent": history_payload.get("recentRows", []),
            "hourCounter": hour_counter,
            "report": f"查询日志不足，当前统计已回退到历史天气库。{history_payload.get('report', '')}",
            "source": "historical_library",
        }

    return {
        "summary": {"days": days, "queryCount": len(rows), "cityCount": len(city_counter)},
        "weatherTags": weather_tags,
        "topCity": [{"city": name, "count": count} for name, count in sorted(city_counter.items(), key=lambda item: (-item[1], item[0]))[:8]],
        "recent": rows[:30],
        "hourCounter": hour_counter,
        "report": f"近 {days} 天累计记录 {len(rows)} 次天气查询，覆盖 {len(city_counter)} 个城市。",
        "source": "search_logs",
    }


def _build_city_compare_payload(city_a: str, city_b: str, days: int, email: str | None = None) -> dict[str, Any]:
    end_time = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    start_time = end_time - timedelta(days=max(1, days))
    previous_end = start_time
    previous_start = previous_end - timedelta(days=max(1, days))

    current_series_a = _aggregate_city_rows(city_a, start_time, end_time, email)
    current_series_b = _aggregate_city_rows(city_b, start_time, end_time, email)
    history_series_a = _aggregate_city_rows(city_a, previous_start, previous_end, email)
    history_series_b = _aggregate_city_rows(city_b, previous_start, previous_end, email)

    current_a = _summarize_city_series(city_a, current_series_a)
    current_b = _summarize_city_series(city_b, current_series_b)
    history_a = _summarize_city_series(city_a, history_series_a)
    history_b = _summarize_city_series(city_b, history_series_b)
    return {
        "code": 200,
        "days": days,
        "currentLabel": f"近 {days} 天",
        "historyLabel": f"前一周期 {days} 天",
        "current": {
            "cityA": current_a,
            "cityB": current_b,
            "tempGapSeries": _series_gap(current_series_a, current_series_b, "avgTemp"),
            "avgTempGap": round(float(current_a["avgTemp"]) - float(current_b["avgTemp"]), 1),
        },
        "samePeriod": {
            "cityA": history_a,
            "cityB": history_b,
            "tempGapSeries": _series_gap(history_series_a, history_series_b, "avgTemp"),
            "avgTempGap": round(float(history_a["avgTemp"]) - float(history_b["avgTemp"]), 1),
        },
        "report": _build_city_compare_report(city_a, city_b, days, current_a, current_b, history_a, history_b),
    }


def _daterange_labels(start_date: datetime, days: int) -> list[str]:
    return [(start_date + timedelta(days=index)).strftime("%Y-%m-%d") for index in range(days)]


def _synthetic_city_metrics(city: str, target_day: datetime, index: int) -> dict[str, float]:
    city_seed = sum(ord(ch) for ch in city)
    day_seed = target_day.timetuple().tm_yday
    temp = 11 + (city_seed % 9) + ((day_seed + city_seed) % 11) * 0.7 + ((index % 5) - 2)
    humidity = 44 + ((city_seed + day_seed * 2 + index * 3) % 36)
    wind_scale = 2 + ((city_seed + day_seed + index) % 4)
    return {
        "avgTemp": round(temp, 1),
        "avgHumidity": round(humidity, 1),
        "avgWindScale": round(wind_scale, 1),
    }


def _aggregate_city_rows(
    city: str,
    start_time: datetime,
    end_time: datetime,
    email: str | None = None,
) -> list[dict[str, Any]]:
    history_rows = _query_historical_weather_daily(
        city,
        start_time.strftime("%Y-%m-%d"),
        (end_time - timedelta(days=1)).strftime("%Y-%m-%d"),
    )
    if history_rows:
        labels = _daterange_labels(start_time, max(1, (end_time.date() - start_time.date()).days))
        history_map = {str(item.get("weather_date") or ""): item for item in history_rows}
        trend: list[dict[str, Any]] = []
        city_seed = sum(ord(ch) for ch in city) % 7
        for index, date_key in enumerate(labels):
            row = history_map.get(date_key)
            if row:
                trend.append(
                    {
                        "date": date_key,
                        "avgTemp": round(_safe_float(row.get("avg_temp"), 0.0), 1),
                        "avgHumidity": round(_safe_float(row.get("humidity_avg"), 0.0), 1),
                        "avgWindScale": round(_safe_float(row.get("wind_scale_avg"), 0.0), 1),
                        "count": 1,
                    }
                )
                continue
            metrics = _synthetic_city_metrics(city, start_time + timedelta(days=index), index + city_seed)
            trend.append(
                {
                    "date": date_key,
                    "avgTemp": metrics["avgTemp"],
                    "avgHumidity": metrics["avgHumidity"],
                    "avgWindScale": metrics["avgWindScale"],
                    "count": 0,
                }
            )
        return trend

    sql = """
        SELECT city, weather, temperature, humidity, wind_scale, user_email, created_at
        FROM search_logs
        WHERE city = ? AND created_at >= ? AND created_at < ?
    """
    params: list[Any] = [
        city,
        start_time.strftime("%Y-%m-%d %H:%M:%S"),
        end_time.strftime("%Y-%m-%d %H:%M:%S"),
    ]
    if email:
        sql += " AND user_email = ?"
        params.append(email)
    sql += " ORDER BY created_at ASC"

    with _get_db() as conn:
        rows = [dict(item) for item in conn.execute(sql, params).fetchall()]

    buckets: dict[str, dict[str, Any]] = {}
    for row in rows:
        date_key = str(row.get("created_at", ""))[:10]
        bucket = buckets.setdefault(
            date_key,
            {
                "date": date_key,
                "count": 0,
                "tempSum": 0,
                "humiditySum": 0,
                "windSum": 0,
            },
        )
        bucket["count"] += 1
        bucket["tempSum"] += _safe_int(row.get("temperature"))
        bucket["humiditySum"] += _safe_int(row.get("humidity"))
        bucket["windSum"] += _safe_int(row.get("wind_scale"))

    labels = _daterange_labels(start_time, max(1, (end_time.date() - start_time.date()).days))
    trend: list[dict[str, Any]] = []
    city_seed = sum(ord(ch) for ch in city) % 7
    for index, date_key in enumerate(labels):
        bucket = buckets.get(date_key)
        if bucket:
            count = max(1, _safe_int(bucket["count"], 1))
            trend.append(
                {
                    "date": date_key,
                    "avgTemp": round(bucket["tempSum"] / count, 1),
                    "avgHumidity": round(bucket["humiditySum"] / count, 1),
                    "avgWindScale": round(bucket["windSum"] / count, 1),
                    "count": count,
                }
            )
            continue

        metrics = _synthetic_city_metrics(city, start_time + timedelta(days=index), index + city_seed)
        trend.append(
            {
                "date": date_key,
                "avgTemp": metrics["avgTemp"],
                "avgHumidity": metrics["avgHumidity"],
                "avgWindScale": metrics["avgWindScale"],
                "count": 0,
            }
        )
    return trend


def _series_average(series: list[dict[str, Any]], key: str) -> float:
    if not series:
        return 0.0
    return round(sum(float(item.get(key, 0) or 0) for item in series) / len(series), 1)


def _series_gap(
    series_a: list[dict[str, Any]],
    series_b: list[dict[str, Any]],
    key: str,
) -> list[float]:
    return [
        round(float(item_a.get(key, 0) or 0) - float(item_b.get(key, 0) or 0), 1)
        for item_a, item_b in zip(series_a, series_b)
    ]


def _summarize_city_series(city: str, series: list[dict[str, Any]]) -> dict[str, Any]:
    return {
        "name": city,
        "series": series,
        "avgTemp": _series_average(series, "avgTemp"),
        "avgHumidity": _series_average(series, "avgHumidity"),
        "avgWindScale": _series_average(series, "avgWindScale"),
        "sampleDays": sum(1 for item in series if _safe_int(item.get("count")) > 0),
    }


def _describe_window_delta(city: str, current_avg: float, history_avg: float) -> str:
    delta = round(current_avg - history_avg, 1)
    if delta > 0:
        return f"{city} 较历史同期偏暖 {delta}℃"
    if delta < 0:
        return f"{city} 较历史同期偏凉 {abs(delta)}℃"
    return f"{city} 与历史同期基本持平"

def _build_city_compare_report(
    city_a: str,
    city_b: str,
    days: int,
    current_a: dict[str, Any],
    current_b: dict[str, Any],
    history_a: dict[str, Any],
    history_b: dict[str, Any],
) -> str:
    gap_now = round(float(current_a["avgTemp"]) - float(current_b["avgTemp"]), 1)
    warmer_city = city_a if gap_now >= 0 else city_b
    return (
        f"近 {days} 天内，{warmer_city} 整体更暖。"
        f"{city_a} 日均 {current_a['avgTemp']}℃，{city_b} 日均 {current_b['avgTemp']}℃，"
        f"两城平均温差 {abs(gap_now)}℃。"
        f"{_describe_window_delta(city_a, float(current_a['avgTemp']), float(history_a['avgTemp']))}，"
        f"{_describe_window_delta(city_b, float(current_b['avgTemp']), float(history_b['avgTemp']))}。"
    )

def _serialize_weather_snapshot(now_data: dict[str, Any], city: str) -> dict[str, Any]:
    return {
        "city": city,
        "weather": str(now_data.get("text", "")),
        "temperature": _safe_int(now_data.get("temp")),
        "humidity": _safe_int(now_data.get("humidity")),
        "windScale": _safe_int(now_data.get("windScale")),
    }


def _query_forecast_eval_rows(days: int, email: str | None, city: str | None = None) -> list[dict[str, Any]]:
    sql = """
        SELECT
            fs.city,
            fs.forecast_base_date,
            fs.target_date,
            fs.horizon_days,
            fs.predicted_temp,
            fs.predicted_weather,
            fs.user_email,
            aws.actual_temp,
            aws.actual_weather
        FROM forecast_snapshots fs
        JOIN actual_weather_snapshots aws
          ON aws.city = fs.city
         AND aws.actual_date = fs.target_date
        WHERE fs.target_date >= date('now', ?)
          AND fs.horizon_days IN (1, 3, 7)
    """
    params: list[Any] = [f"-{days} day"]
    if city:
        sql += " AND fs.city = ?"
        params.append(city)
    if email:
        sql += " AND fs.user_email = ?"
        params.append(email)
    sql += " ORDER BY fs.target_date DESC, fs.horizon_days ASC"
    with _get_db() as conn:
        rows = [dict(item) for item in conn.execute(sql, params).fetchall()]

    if rows or not email:
        return rows

    fallback_params: list[Any] = [f"-{days} day"]
    fallback_sql = sql.replace(" AND fs.user_email = ?", "")
    if city:
        fallback_params.append(city)
    with _get_db() as conn:
        return [dict(item) for item in conn.execute(fallback_sql, fallback_params).fetchall()]


def _evaluate_forecast_rows(rows: list[dict[str, Any]]) -> dict[str, Any]:
    horizon_stats: list[dict[str, Any]] = []
    for horizon in (1, 3, 7):
        subset = [row for row in rows if _safe_int(row.get("horizon_days")) == horizon]
        if not subset:
            horizon_stats.append(
                {
                    "horizon": horizon,
                    "sampleCount": 0,
                    "tempMAE": 0.0,
                    "tempRMSE": 0.0,
                    "weatherHitRate": 0.0,
                }
            )
            continue
        abs_errors = [abs(_safe_float(row.get("predicted_temp")) - _safe_float(row.get("actual_temp"))) for row in subset]
        sq_errors = [item * item for item in abs_errors]
        hit_values = [
            1 if _weather_bucket(row.get("predicted_weather")) == _weather_bucket(row.get("actual_weather")) else 0
            for row in subset
        ]
        horizon_stats.append(
            {
                "horizon": horizon,
                "sampleCount": len(subset),
                "tempMAE": round(sum(abs_errors) / len(abs_errors), 2),
                "tempRMSE": round((sum(sq_errors) / len(sq_errors)) ** 0.5, 2),
                "weatherHitRate": round(sum(hit_values) / len(hit_values) * 100, 1),
            }
        )

    city_bucket: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        city_bucket.setdefault(_clean_city_label(row.get("city")), []).append(row)

    city_stats: list[dict[str, Any]] = []
    for city, subset in city_bucket.items():
        abs_errors = [abs(_safe_float(row.get("predicted_temp")) - _safe_float(row.get("actual_temp"))) for row in subset]
        hit_values = [
            1 if _weather_bucket(row.get("predicted_weather")) == _weather_bucket(row.get("actual_weather")) else 0
            for row in subset
        ]
        city_stats.append(
            {
                "city": city,
                "sampleCount": len(subset),
                "tempMAE": round(sum(abs_errors) / len(abs_errors), 2),
                "weatherHitRate": round(sum(hit_values) / len(hit_values) * 100, 1),
            }
        )
    city_stats = [
        item for item in city_stats
        if item["city"] != "未知城市" and int(item["sampleCount"]) >= 3
    ] or city_stats
    city_stats.sort(key=lambda item: (float(item["tempMAE"]), -float(item["weatherHitRate"])))

    if not rows:
        report = "当前暂无可用于评估的预报与实况配对样本，系统会在新的天气查询后继续积累。"
    else:
        best_horizon = min(horizon_stats, key=lambda item: item["tempMAE"] or 999)
        best_city = city_stats[0] if city_stats else {"city": "暂无", "tempMAE": 0, "weatherHitRate": 0}
        report = (
            f"最近样本表明 {best_horizon['horizon']} 日预报误差最低，MAE 为 {best_horizon['tempMAE']}℃。"
            f"当前表现最稳定的城市是 {best_city['city']}，其温度 MAE 为 {best_city['tempMAE']}℃，"
            f"天气类型命中率 {best_city['weatherHitRate']}%。"
        )

    return {
        "horizonStats": horizon_stats,
        "cityStats": city_stats[:8],
        "sampleCount": len(rows),
        "recentRows": [{**row, "city": _clean_city_label(row.get("city"))} for row in rows[:18]],
        "report": report,
    }


def _build_backtest_payload(payload: dict[str, Any] | None) -> dict[str, Any]:
    payload = payload or {}
    overall = payload.get("overall") or {}
    raw_mae = float(overall.get("raw_mae", payload.get("mae_before", 0.0)) or 0.0)
    corrected_mae = float(overall.get("corrected_mae", payload.get("mae_after", 0.0)) or 0.0)
    raw_rmse = float(overall.get("raw_rmse", payload.get("rmse_before", 0.0)) or 0.0)
    corrected_rmse = float(overall.get("corrected_rmse", payload.get("rmse_after", 0.0)) or 0.0)
    improvement_rate = float(overall.get("improvement_pct", payload.get("improvement_pct", payload.get("improvement_rate", 0.0))) or 0.0)
    selected_strategy = str(payload.get("selected_strategy") or payload.get("mode") or "overall_bias")
    ranking = list(payload.get("strategyRanking") or payload.get("strategy_ranking") or [])
    best_row = ranking[0] if ranking else None
    headline = (
        f"当前采用 {_strategy_label(selected_strategy)}，MAE 由 {raw_mae:.2f} 降至 {corrected_mae:.2f}。"
        if (raw_mae or corrected_mae)
        else "当前尚未形成可用的回测结果。"
    )
    validation = (
        f"评估方式：{payload.get('evaluation_mode') or 'in_sample_only'}，样本量 {int(_safe_float(payload.get('sample_count'), 0.0))}。"
    )
    comparison = (
        f"相较原始预报，当前方案 MAE 改善 {improvement_rate:.1f}%。"
        if raw_mae
        else "当前暂无足够样本计算改善幅度。"
    )
    return {
        "available": bool(ranking or raw_mae or corrected_mae),
        "selectedStrategy": selected_strategy,
        "selectedLabel": _strategy_label(selected_strategy),
        "bestStrategy": str((best_row or {}).get("mode") or selected_strategy),
        "bestLabel": _strategy_label((best_row or {}).get("mode") or selected_strategy),
        "evaluationMode": payload.get("evaluation_mode") or "in_sample_only",
        "sampleCount": int(_safe_float(payload.get("sample_count"), 0.0)),
        "maeBefore": raw_mae,
        "maeAfter": corrected_mae,
        "rmseBefore": raw_rmse,
        "rmseAfter": corrected_rmse,
        "improvementRate": improvement_rate,
        "gainVsRaw": round(raw_mae - corrected_mae, 2),
        "split": payload.get("split") or {},
        "ranking": ranking[:5],
        "byHorizon": payload.get("by_horizon") or [],
        "byCity": payload.get("by_city") or [],
        "summary": {
            "headline": headline,
            "validation": validation,
            "comparison": comparison,
        },
    }


@app.route("/api/weather", methods=["GET"])
def weather() -> Any:
    location = str(request.args.get("location") or request.args.get("city") or "").strip() or "北京"
    user_email = str(request.args.get("user_email") or request.args.get("email") or "").strip().lower() or None
    city_id, resolved_city = _resolve_city_id(location)

    cached_current = _latest_current_snapshot(DB_FILE, resolved_city, allow_stale=True)
    live_bundle = _fetch_live_weather_bundle(city_id)
    aqi, category = _fetch_aqi(city_id, cached_current)
    if city_id and any(_payload_ok(live_bundle.get(key)) for key in ("current", "hourly", "daily")):
        _persist_live_weather_bundle(
            resolved_city,
            city_id,
            live_bundle.get("current"),
            live_bundle.get("hourly"),
            live_bundle.get("daily"),
            aqi,
            category,
        )

    current_row = _latest_current_snapshot(DB_FILE, resolved_city, allow_stale=True) or cached_current
    hourly_rows = _latest_hourly_snapshots(DB_FILE, resolved_city, allow_stale=True)
    daily_rows = _latest_daily_snapshots(DB_FILE, resolved_city, allow_stale=True)

    now_data = _normalize_live_now_payload(live_bundle.get("current")) or _warehouse_now_payload(current_row)
    base_temp = _safe_int(now_data.get("temp"), 20)
    daily = (
        _parse_daily(live_bundle.get("daily") or {}, base_temp)
        if _payload_ok(live_bundle.get("daily"))
        else _serialize_daily_snapshot_rows(daily_rows, base_temp)
    )
    if not now_data:
        fallback_temp = round((daily[0]["tempMax"] + daily[0]["tempMin"]) / 2) if daily else 20
        now_data = {
            "text": str(daily[0].get("textDay") or "多云") if daily else "多云",
            "temp": fallback_temp,
            "feelsLike": fallback_temp,
            "humidity": _safe_int(daily[0].get("humidity"), 60) if daily else 60,
            "windDir": "",
            "windSpeed": 0,
            "windScale": _safe_int(daily[0].get("windScaleDay"), 2) if daily else 2,
            "vis": 0,
            "obsTime": "",
        }

    hourly = (
        _parse_hourly(live_bundle.get("hourly") or {})
        if _payload_ok(live_bundle.get("hourly"))
        else _serialize_hourly_snapshot_rows(hourly_rows)
    )
    if not hourly.get("times"):
        hourly = _fallback_hourly(
            _safe_int(now_data.get("temp"), base_temp),
            daily_pop=_safe_int(daily[0].get("pop"), 0) if daily else 0,
            weather_text=str(now_data.get("text") or (daily[0].get("textDay") if daily else "多云")),
        )

    feedback_profile = _feedback_adjustment_profile({})
    compare = _build_weather_compare(resolved_city, now_data, daily)
    alerts = _build_alerts(resolved_city, now_data, daily, aqi, category)
    astro = _build_astro_snapshot(daily)
    scenes, scoring = _scene_advice(
        now_data,
        daily,
        _default_scoring_preferences(),
        aqi=aqi,
        alerts=alerts,
        feedback_profile=feedback_profile,
    )
    scenes, scoring = _apply_personalization_to_scenes(
        scenes,
        scoring,
        city=resolved_city,
        now_data=now_data,
        daily=daily,
        aqi=aqi,
        user_email=user_email,
    )
    travel_timeline = _build_travel_timeline(hourly)
    summary_text = _build_weather_summary(resolved_city, now_data, daily, scenes, compare, alerts, astro)

    warehouse = _warehouse_status(DB_FILE, resolved_city)
    current_snapshot = warehouse.get("current") or {}
    hourly_snapshot = warehouse.get("hourly") or {}
    daily_snapshot = warehouse.get("daily") or {}

    data_source = "warehouse_cached"
    data_source_label = "本地天气仓库"
    if any(_payload_ok(live_bundle.get(key)) for key in ("current", "hourly", "daily")):
        data_source = "qweather_live"
        data_source_label = "实时气象接口"
    elif not current_row and not hourly_rows and not daily_rows:
        data_source = "derived_fallback"
        data_source_label = "降级天气数据"
    elif current_snapshot.get("observed_at"):
        snapshot_time = str(current_snapshot.get("observed_at") or "")[:16].replace("T", " ")
        data_source_label = f"本地缓存天气数据 · {snapshot_time}"
        summary_text = f"{summary_text} 当前展示的是 {snapshot_time} 的缓存天气快照。"

    if data_source == "derived_fallback":
        summary_text = f"{summary_text} 当前实时天气接口不可用，系统已切换为离线降级结果。"

    payload = {
        "code": 200,
        "city": resolved_city,
        "weather": str(now_data.get("text") or ""),
        "temperature": _safe_int(now_data.get("temp"), base_temp),
        "feelsLike": _safe_int(now_data.get("feelsLike"), _safe_int(now_data.get("temp"), base_temp)),
        "humidity": _safe_int(now_data.get("humidity"), 60),
        "windDir": str(now_data.get("windDir") or ""),
        "windSpeed": _safe_int(now_data.get("windSpeed"), 0),
        "windScale": _safe_int(now_data.get("windScale"), 0),
        "aqi": aqi,
        "category": category,
        "hourly": hourly,
        "daily": daily,
        "compare": compare,
        "alerts": alerts,
        "astro": astro,
        "travelTimeline": travel_timeline,
        "scenes": scenes,
        "scoring": scoring,
        "summaryText": summary_text,
        "dataSource": data_source,
        "dataSourceLabel": data_source_label,
        "warehouse": {
            "observedAt": str(current_snapshot.get("observed_at") or now_data.get("obsTime") or ""),
            "storedAt": str(current_snapshot.get("created_at") or ""),
            "hourlyBaseTime": str(hourly_snapshot.get("forecast_base_time") or ""),
            "hourlyCount": len(hourly.get("times") or []),
            "dailyBaseDate": str(daily_snapshot.get("forecast_base_date") or ""),
            "dailyCount": len(daily),
        },
    }
    _record_search(
        resolved_city,
        user_email,
        {**now_data, "aqi": aqi, "category": category},
        daily,
    )
    return jsonify(payload)


@app.route("/api/auth/register", methods=["POST"])
def auth_register() -> Any:
    body = request.get_json(silent=True) or {}
    username = str(body.get("username") or "").strip()
    email = _normalize_email(body.get("email"))
    password = str(body.get("password") or "").strip()
    if not username or not email or not password:
        return jsonify({"code": 400, "msg": "username, email and password are required"}), 400
    if len(password) < 6:
        return jsonify({"code": 400, "msg": "password must be at least 6 characters"}), 400

    user = _find_user_by_email(email)
    password_hash = _hash_password(password)
    placeholder_hash = _placeholder_password_hash(email)
    if user:
        if str(user.get("password_hash") or "") == placeholder_hash:
            with _get_db() as conn:
                conn.execute(
                    "UPDATE users SET username = ?, password_hash = ? WHERE id = ?",
                    (username, password_hash, int(user["id"])),
                )
            updated = _find_user_by_email(email) or user
            return jsonify({"code": 200, "user": {"username": updated["username"], "email": updated["email"]}})
        return jsonify({"code": 409, "msg": "email already registered"}), 409

    created_at = _now_text()
    with _get_db() as conn:
        conn.execute(
            """
            INSERT INTO users (username, email, password_hash, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (username, email, password_hash, created_at),
        )
    return jsonify({"code": 200, "user": {"username": username, "email": email}})


@app.route("/api/auth/login", methods=["POST"])
def auth_login() -> Any:
    body = request.get_json(silent=True) or {}
    email = _normalize_email(body.get("email"))
    password = str(body.get("password") or "").strip()
    if not email or not password:
        return jsonify({"code": 400, "msg": "email and password are required"}), 400
    user = _find_user_by_email(email)
    if not user or str(user.get("password_hash") or "") != _hash_password(password):
        return jsonify({"code": 401, "msg": "invalid email or password"}), 401
    return jsonify({"code": 200, "user": {"username": user["username"], "email": user["email"]}})


@app.route("/api/auth/profile", methods=["GET"])
def auth_profile() -> Any:
    email = _normalize_email(request.args.get("email"))
    if not email:
        return jsonify({"code": 400, "msg": "email required"}), 400
    user = _find_user_by_email(email)
    if not user:
        return jsonify({"code": 404, "msg": "user not found"}), 404
    feedback_count = len(_query_feedback_rows(email, limit=0))
    return jsonify(
        {
            "code": 200,
            "user": {
                "username": user["username"],
                "email": user["email"],
                "createdAt": user.get("created_at"),
                "feedbackCount": feedback_count,
            },
        }
    )


@app.route("/api/feedback/submit", methods=["POST"])
def feedback_submit() -> Any:
    body = request.get_json(silent=True) or {}
    result = _upsert_user_feedback(body)
    if not result.get("ok"):
        return jsonify({"code": 400, "msg": result.get("msg") or "feedback submit failed"}), 400
    email = _normalize_email(body.get("email"))
    sample_count = len(_query_feedback_rows(email, limit=0))
    return jsonify(
        {
            "code": 200,
            "inserted": bool(result.get("inserted")),
            "feedbackId": result.get("feedback_id"),
            "sampleCount": sample_count,
            "msg": "feedback stored",
        }
    )


@app.route("/api/feedback/history", methods=["GET"])
def feedback_history() -> Any:
    email = _normalize_email(request.args.get("email"))
    if not email:
        return jsonify({"code": 400, "msg": "email required"}), 400
    limit = max(1, min(120, _safe_int(request.args.get("limit"), 12)))
    rows = _query_feedback_rows(email, limit=limit)
    return jsonify(
        {
            "code": 200,
            "rows": rows,
            "summary": _summarize_feedback_rows(rows),
            "profile": _build_feedback_profile(rows),
            "report": f"当前已累计 {len(rows)} 条反馈记录。",
        }
    )


@app.route("/api/feedback/analytics", methods=["GET"])
def feedback_analytics() -> Any:
    email = _normalize_email(request.args.get("email"))
    if not email:
        return jsonify({"code": 400, "msg": "email required"}), 400
    days = max(30, min(365, _safe_int(request.args.get("days"), 90)))
    rows = _query_feedback_rows(email, limit=500, days=days)
    payload = _build_feedback_analytics(rows, days)
    payload["code"] = 200
    return jsonify(payload)


@app.route("/api/model/forecast/train", methods=["POST"])
def forecast_model_train() -> Any:
    result = _train_forecast_bias_model(DB_FILE, BASE_DIR)
    return jsonify({"code": 200, "run": result, "artifact": result.get("artifact", {})})


@app.route("/api/history", methods=["GET"])
def history_rows() -> Any:
    limit = max(1, min(300, _safe_int(request.args.get("limit"), 120)))
    city = _clean_city_label(request.args.get("city")) if str(request.args.get("city", "")).strip() else None
    date_value = str(request.args.get("date", "")).strip() or None
    date_from = str(request.args.get("date_from", "")).strip() or None
    date_to = str(request.args.get("date_to", "")).strip() or None
    email = str(request.args.get("email", "")).strip().lower() or None
    payload = _build_search_history_payload(
        limit=limit,
        city=city,
        date_value=date_value,
        date_from=date_from,
        date_to=date_to,
        email=email,
    )
    payload["code"] = 200
    return jsonify(payload)


@app.route("/api/history/library/overview", methods=["GET"])
def history_library_overview() -> Any:
    days = max(30, min(730, _safe_int(request.args.get("days"), 180)))
    city = _clean_city_label(request.args.get("city")) if str(request.args.get("city", "")).strip() else None
    payload = _build_history_library_report(days, city)
    payload["code"] = 200
    return jsonify(payload)


@app.route("/api/history/city_analysis", methods=["GET"])
def history_city_analysis() -> Any:
    days = max(30, min(730, _safe_int(request.args.get("days"), 90)))
    city = _clean_city_label(str(request.args.get("city", "")).strip() or "北京")
    payload = _build_history_city_report(city, days)
    payload["code"] = 200
    return jsonify(payload)


@app.route("/api/history/library/sync", methods=["POST"])
def history_library_sync() -> Any:
    body = request.get_json(silent=True) or {}
    city = _clean_city_label(body.get("city")) if body.get("city") else None
    days = max(180, min(730, _safe_int(body.get("days"), 180)))
    sync_result = _sync_historical_weather_daily(days=days, city=city)
    overview = _build_history_library_report(days, city)
    city_analysis = _build_history_city_report(city or "北京", min(days, 180))
    return jsonify({"code": 200, "sync": sync_result, "overview": overview, "cityAnalysis": city_analysis})


@app.route("/api/insights/overview", methods=["GET"])
def insights_overview() -> Any:
    days = max(7, min(180, _safe_int(request.args.get("days"), 30)))
    email = str(request.args.get("email", "")).strip().lower() or None
    payload = _build_insights_overview(days, email)
    payload["code"] = 200
    return jsonify(payload)


@app.route("/api/insights/city_compare", methods=["GET"])
def insights_city_compare() -> Any:
    city_a = _clean_city_label(str(request.args.get("city_a", "")).strip() or "北京")
    city_b = _clean_city_label(str(request.args.get("city_b", "")).strip() or "上海")
    if city_a == city_b:
        return jsonify({"code": 400, "msg": "city_a and city_b must be different"}), 400
    days = max(7, min(180, _safe_int(request.args.get("days"), 30)))
    email = str(request.args.get("email", "")).strip().lower() or None
    payload = _build_city_compare_payload(city_a, city_b, days, email)
    return jsonify(payload)


@app.route("/api/health", methods=["GET"])
def health() -> Any:
    return jsonify(
        {
            "code": 200,
            "msg": "ok",
            "cityDictLoaded": bool(CITY_MAP),
            "schedulerEnabled": os.getenv("ENABLE_SCHEDULER", "1") == "1",
            "dbPath": DB_FILE,
        }
    )


@app.route("/api/forecast/eval", methods=["GET"])
def forecast_eval() -> Any:
    days = max(7, min(180, _safe_int(request.args.get("days"), 30)))
    email = str(request.args.get("email") or request.args.get("user_email") or "").strip().lower() or None
    city = _clean_city_label(request.args.get("city")) if str(request.args.get("city", "")).strip() else None
    rows = _query_forecast_eval_rows(days, email, city)
    payload = _evaluate_forecast_rows(rows)
    payload["code"] = 200
    return jsonify(payload)

@app.route("/api/model/forecast/metrics", methods=["GET"])
def forecast_model_metrics() -> Any:
    run = _ensure_forecast_model()
    if not run:
        return jsonify(
            {
                "code": 200,
                "available": False,
                "backtest": {"available": False},
                "report": "当前样本不足，尚未训练预报校正模型。",
            }
        )
    artifact = run.get("artifact") or {}
    metrics = artifact.get("metrics") or run.get("metrics") or {}
    backtest = _build_backtest_payload(metrics)
    return jsonify(
        {
            "code": 200,
            "available": True,
            "model": {
                "name": run.get("model_name"),
                "version": artifact.get("model_version", run.get("model_version")),
                "mode": artifact.get("strategy_selected", metrics.get("mode")),
                "sampleCount": artifact.get("sample_count", run.get("sample_count", 0)),
                "trainedAt": artifact.get("trained_at", run.get("trained_at")),
                "enabled": metrics.get("enabled", False),
                "artifactPath": run.get("artifact_path", ""),
            },
            "metrics": metrics,
            "backtest": backtest,
            "report": backtest["summary"]["headline"],
        }
    )


@app.route("/api/forecast/corrected", methods=["GET"])
def forecast_corrected() -> Any:
    city_input = str(request.args.get("city", "")).strip() or "北京"
    user_email = str(request.args.get("user_email", "")).strip().lower() or None
    city_id, resolved_city = _resolve_city_id(city_input)

    live_daily_payload = _qweather_get("/v7/weather/7d", {"location": city_id}, cache_ttl=1200) if city_id else None
    warehouse_daily = _latest_daily_snapshots(DB_FILE, resolved_city, allow_stale=True)
    live_daily = _parse_daily(live_daily_payload or {}, 20) if _payload_ok(live_daily_payload) else []
    warehouse_daily_view = _serialize_daily_snapshot_rows(warehouse_daily, 20) if warehouse_daily else []

    data_source = "forecast_snapshots"
    if live_daily:
        raw_rows = _fallback_corrected_rows(resolved_city, live_daily)
        data_source = "live_daily_forecast"
    elif warehouse_daily_view:
        raw_rows = _fallback_corrected_rows(resolved_city, warehouse_daily_view)
        data_source = "warehouse_daily"
    else:
        raw_rows = _latest_forecast_snapshot_rows(resolved_city, user_email)

    model_run = _ensure_forecast_model()
    payload = _apply_forecast_model(raw_rows, model_run)
    date_map = _actual_snapshot_map(resolved_city, [str(item.get("date") or "") for item in raw_rows])
    rows = []
    for item in payload["rows"]:
        actual = date_map.get(str(item.get("date") or ""))
        rows.append(
            {
                **item,
                "actual_temp": actual.get("temp") if actual else None,
                "actual_weather": actual.get("weather") if actual else None,
            }
        )

    metrics = payload.get("metrics") or {}
    backtest = _build_backtest_payload(metrics)
    if not payload.get("model_enabled"):
        report = "当前未启用完整预报校正模型，正在使用基础偏差修正链。"
    else:
        report = (
            f"当前已启用预报校正模型 v{payload.get('model_version')}，"
            f"预计 MAE 改善 {metrics.get('improvement_pct', metrics.get('improvement_rate', 0))}% 。"
        )
    if data_source == "warehouse_daily":
        report += " 当前预测序列来自天气仓库中的最近一次日预报快照。"
    elif data_source == "forecast_snapshots":
        report += " 当前预测序列来自历史预测快照回放。"
    return jsonify(
        {
            "code": 200,
            "city": resolved_city,
            "model_enabled": payload.get("model_enabled", False),
            "model_version": payload.get("model_version"),
            "mode": payload.get("mode"),
            "metrics": metrics,
            "backtest": backtest,
            "rows": rows,
            "report": report,
            "dataSource": data_source,
            "model": {
                "name": "forecast_bias",
                "version": payload.get("model_version"),
                "mode": payload.get("mode"),
                "enabled": payload.get("model_enabled", False),
                "sampleCount": metrics.get("sample_count", 0),
                "trainedAt": (model_run or {}).get("trained_at"),
            },
        }
    )

@app.route("/api/crawl/alerts/refresh", methods=["POST"])
def crawl_alerts_refresh() -> Any:
    result = _refresh_weather_alerts(DB_FILE)
    return jsonify({"code": 200, "result": result})


@app.route("/api/crawl/alerts", methods=["GET"])
def crawl_alerts_list() -> Any:
    limit = max(1, min(100, _safe_int(request.args.get("limit"), 50)))
    region = str(request.args.get("region", "")).strip() or None
    level = str(request.args.get("level", "")).strip() or None
    rows = _query_weather_alerts(DB_FILE, limit=limit, region=region, level=level)
    if not rows:
        refreshed = _refresh_weather_alerts(DB_FILE)
        rows = _query_weather_alerts(DB_FILE, limit=limit, region=region, level=level)
    else:
        refreshed = None
    return jsonify({"code": 200, "rows": rows, "refresh": refreshed})


@app.route("/api/crawl/alerts/stats", methods=["GET"])
def crawl_alerts_stats() -> Any:
    days = max(1, min(30, _safe_int(request.args.get("days"), 7)))
    payload = _alert_stats(DB_FILE, days)
    payload["code"] = 200
    return jsonify(payload)


@app.route("/api/model/personalized/train", methods=["POST"])
def personalized_model_train() -> Any:
    email = str(request.args.get("email") or request.args.get("user_email") or "").strip().lower()
    if not email:
        return jsonify({"code": 400, "msg": "email required"}), 400
    result = _train_personalized_score_model(DB_FILE, BASE_DIR, email)
    return jsonify({"code": 200, "run": result, "artifact": result.get("artifact", {})})


@app.route("/api/model/personalized/metrics", methods=["GET"])
def personalized_model_metrics() -> Any:
    email = str(request.args.get("email") or request.args.get("user_email") or "").strip().lower()
    if not email:
        return jsonify({"code": 400, "msg": "email required"}), 400
    run = _ensure_personalized_model(email)
    sample_count = len(_load_personal_samples(DB_FILE, email))
    if not run:
        return jsonify(
            {
                "code": 200,
                "available": False,
                "sampleCount": sample_count,
                "backtest": {"available": False},
                "report": f"当前用户仅有 {sample_count} 条可学习样本，系统继续使用规则评分。",
            }
        )
    artifact = run.get("artifact") or {}
    metrics = artifact.get("metrics", {})
    backtest = _build_backtest_payload(metrics)
    return jsonify(
        {
            "code": 200,
            "available": True,
            "sampleCount": sample_count,
            "model": {
                "version": artifact.get("model_version", run.get("model_version")),
                "mode": artifact.get("mode"),
                "trainedAt": artifact.get("trained_at", run.get("trained_at")),
                "enabled": metrics.get("enabled", False),
            },
            "metrics": metrics,
            "backtest": backtest,
            "sceneBias": artifact.get("scene_bias", {}),
            "featureNames": artifact.get("feature_names", []),
            "report": backtest["summary"]["headline"],
        }
    )


@app.route("/api/anomaly/weather", methods=["GET"])
def anomaly_weather() -> Any:
    city = _clean_city_label(str(request.args.get("city", "")).strip() or "北京")
    days = max(7, min(180, _safe_int(request.args.get("days"), 30)))
    payload = _detect_weather_anomalies(DB_FILE, city, days)
    payload["code"] = 200
    return jsonify(payload)


@app.route("/api/jobs/status", methods=["GET"])
def jobs_status() -> Any:
    return jsonify({"code": 200, **_scheduler_snapshot(DB_FILE)})


@app.route("/api/models/status", methods=["GET"])
def models_status() -> Any:
    return jsonify({"code": 200, **_models_status_snapshot(DB_FILE)})


@app.errorhandler(Exception)
def handle_unexpected_error(error: Exception) -> Any:
    if isinstance(error, HTTPException):
        return jsonify({"code": error.code or 500, "msg": error.description}), error.code or 500
    return jsonify({"code": 500, "msg": f"server_error: {str(error)}"}), 500


if __name__ == "__main__":
    app.run(debug=True, port=5000)











