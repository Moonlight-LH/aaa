from __future__ import annotations

import json
import math
import sqlite3
from datetime import datetime
from typing import Any

try:
    import numpy as np
except ImportError:
    np = None

try:
    from sklearn.linear_model import Ridge
except ImportError:
    Ridge = None

from backend.services.model_registry import (
    latest_training_run,
    load_json_artifact,
    next_model_version,
    record_training_run,
    save_json_artifact,
)

MODEL_NAME = "personalized_score_model"
MIN_PERSONAL_SAMPLES = 5
MIN_HOLDOUT_SAMPLES = 8

SCENE_KEYS = ("sport", "carWash", "dressing", "fishing", "commute", "drying")

LABEL_DELTA = {
    "\u63a8\u8350\u51c6\u786e": 0.0,
    "\u4e00\u822c": -6.0,
    "\u4e0d\u51c6\u786e": -15.0,
    "\u7a7f\u8863\u504f\u539a": -8.0,
    "\u7a7f\u8863\u504f\u8584": -8.0,
    "\u592a\u70ed": -10.0,
    "\u592a\u51b7": -10.0,
}

RAIN_MARKERS = ("\u96e8", "\u96f7")
SNOW_MARKER = "\u96ea"
SUNNY_MARKER = "\u6674"


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _safe_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(row["name"]) for row in rows}


def _feedback_target_score(rule_score: float, label: str, feedback_score: Any = None) -> float:
    explicit = _safe_float(feedback_score, float("nan"))
    if not math.isnan(explicit):
        if explicit > 5.0:
            return round(_clamp(explicit, 0.0, 100.0), 2)
        if 0.0 <= explicit <= 5.0:
            normalized = 50.0 + (explicit - 3.0) * 12.5
            return round(_clamp(normalized, 0.0, 100.0), 2)
    return round(_clamp(rule_score + _safe_float(LABEL_DELTA.get(label), -10.0), 0.0, 100.0), 2)


def _weather_flags(weather_text: str) -> tuple[float, float, float]:
    text = str(weather_text or "")
    return (
        1.0 if any(marker in text for marker in RAIN_MARKERS) else 0.0,
        1.0 if SNOW_MARKER in text else 0.0,
        1.0 if SUNNY_MARKER in text else 0.0,
    )


def _scene_one_hot(scene_type: str) -> list[float]:
    scene_key = str(scene_type or "sport")
    return [1.0 if scene_key == item else 0.0 for item in SCENE_KEYS]


def _parse_datetime(value: str) -> datetime:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(str(value or ""), fmt)
        except ValueError:
            continue
    return datetime.now()


def _recency_weight(created_at: str) -> float:
    age_days = max(0.0, (datetime.now() - _parse_datetime(created_at)).total_seconds() / 86400.0)
    return round(math.exp(-age_days / 120.0), 6)


def _feature_row(scene_type: str, snapshot: dict[str, Any], rule_score: float) -> list[float]:
    is_rain, is_snow, is_sunny = _weather_flags(str(snapshot.get("weather") or snapshot.get("weatherText") or ""))
    temp = _safe_float(snapshot.get("temperature"))
    humidity = _safe_float(snapshot.get("humidity"), 60)
    wind_scale = _safe_float(snapshot.get("windScale"), snapshot.get("wind_scale"))
    pop = _safe_float(snapshot.get("precipitation_prob"), snapshot.get("pop"))
    aqi = _safe_float(snapshot.get("aqi"), 0.0)
    return [
        rule_score,
        temp,
        humidity,
        wind_scale,
        pop,
        aqi,
        abs(temp - 22.0),
        is_rain,
        is_snow,
        is_sunny,
        *_scene_one_hot(scene_type),
    ]


def _scene_scores_from_snapshot(scene_snapshot: dict[str, Any]) -> dict[str, float]:
    if not isinstance(scene_snapshot, dict):
        return {}
    result: dict[str, float] = {}
    raw_scenes = scene_snapshot.get("scenes")
    if isinstance(raw_scenes, list):
        for item in raw_scenes:
            if not isinstance(item, dict):
                continue
            key = str(item.get("key") or item.get("scene_type") or "").strip()
            if key in SCENE_KEYS:
                result[key] = _safe_float(item.get("score"), 0.0)
    elif isinstance(raw_scenes, dict):
        for key, value in raw_scenes.items():
            if str(key) in SCENE_KEYS:
                result[str(key)] = _safe_float(value, 0.0)

    key = str(scene_snapshot.get("key") or "").strip()
    if key in SCENE_KEYS:
        result[key] = _safe_float(scene_snapshot.get("score"), 0.0)
    return result


def _mae(actual: list[float], predicted: list[float]) -> float:
    if not actual:
        return 0.0
    return round(sum(abs(a - b) for a, b in zip(actual, predicted)) / len(actual), 3)


def _rmse(actual: list[float], predicted: list[float]) -> float:
    if not actual:
        return 0.0
    return round(math.sqrt(sum((a - b) ** 2 for a, b in zip(actual, predicted)) / len(actual)), 3)


def load_personal_samples(db_path: str, user_email: str) -> list[dict[str, Any]]:
    email = (user_email or "").strip().lower()
    if not email:
        return []
    with _connect(db_path) as conn:
        columns = _table_columns(conn, "user_feedback")
        feedback_kind_sql = "uf.feedback_kind" if "feedback_kind" in columns else "'scene'"
        feedback_score_sql = "uf.feedback_score" if "feedback_score" in columns else "NULL"
        feedback_reason_sql = "uf.feedback_reason" if "feedback_reason" in columns else "uf.feedback_label"
        weather_date_sql = "uf.weather_date" if "weather_date" in columns else "''"
        sql = f"""
            SELECT
                {feedback_kind_sql} AS feedback_kind,
                uf.scene_type,
                uf.city,
                uf.weather_snapshot,
                uf.predicted_score,
                uf.feedback_label,
                uf.feedback_text,
                {feedback_score_sql} AS feedback_score,
                {feedback_reason_sql} AS feedback_reason,
                {weather_date_sql} AS weather_date,
                uf.scene_snapshot,
                uf.created_at
            FROM user_feedback uf
            JOIN users u ON u.id = uf.user_id
            WHERE u.email = ?
            ORDER BY uf.created_at ASC, uf.id ASC
        """
        rows = [dict(item) for item in conn.execute(sql, (email,)).fetchall()]

    samples: list[dict[str, Any]] = []
    for row in rows:
        try:
            snapshot = json.loads(str(row.get("weather_snapshot") or "{}"))
        except (TypeError, ValueError):
            snapshot = {}
        try:
            scene_snapshot = json.loads(str(row.get("scene_snapshot") or "{}"))
        except (TypeError, ValueError):
            scene_snapshot = {}
        label = str(row.get("feedback_label") or "\u4e00\u822c")
        feedback_kind = str(row.get("feedback_kind") or "scene")
        score_map = _scene_scores_from_snapshot(scene_snapshot)
        if feedback_kind == "daily_review":
            if not score_map:
                baseline = _safe_float(row.get("predicted_score"), 0.0)
                score_map = {scene_key: baseline for scene_key in SCENE_KEYS}
            for scene_key, rule_score in score_map.items():
                target_score = _feedback_target_score(rule_score, label, row.get("feedback_score"))
                samples.append(
                    {
                        "scene_type": scene_key,
                        "city": str(row.get("city") or "Unknown"),
                        "snapshot": snapshot,
                        "rule_score": rule_score,
                        "feedback_kind": feedback_kind,
                        "feedback_label": label,
                        "feedback_reason": str(row.get("feedback_reason") or label),
                        "target_score": target_score,
                        "target_delta": round(target_score - rule_score, 4),
                        "created_at": str(row.get("created_at") or ""),
                        "weather_date": str(row.get("weather_date") or ""),
                        "sample_weight": 0.65,
                    }
                )
            continue

        rule_score = _safe_float(row.get("predicted_score"), 0.0)
        target_score = _feedback_target_score(rule_score, label, row.get("feedback_score"))
        samples.append(
            {
                "scene_type": str(row.get("scene_type") or "sport"),
                "city": str(row.get("city") or "Unknown"),
                "snapshot": snapshot,
                "rule_score": rule_score,
                "feedback_kind": feedback_kind,
                "feedback_label": label,
                "feedback_reason": str(row.get("feedback_reason") or label),
                "target_score": target_score,
                "target_delta": round(target_score - rule_score, 4),
                "created_at": str(row.get("created_at") or ""),
                "weather_date": str(row.get("weather_date") or ""),
                "sample_weight": 1.0,
            }
        )
    samples.sort(key=lambda item: _parse_datetime(item["created_at"]).timestamp())
    return samples


def _compute_scene_bias(samples: list[dict[str, Any]]) -> dict[str, Any]:
    scene_bucket: dict[str, list[float]] = {}
    scene_weight_bucket: dict[str, list[float]] = {}
    for item in samples:
        scene_key = item["scene_type"]
        scene_bucket.setdefault(scene_key, []).append(_safe_float(item.get("target_delta"), 0.0))
        scene_weight_bucket.setdefault(scene_key, []).append(_safe_float(item.get("sample_weight"), 1.0))
    scene_bias: dict[str, float] = {}
    for key, values in scene_bucket.items():
        weights = scene_weight_bucket.get(key) or [1.0] * len(values)
        weighted_sum = sum(value * weight for value, weight in zip(values, weights))
        weight_total = sum(weights) or float(len(values))
        scene_bias[key] = round(weighted_sum / weight_total, 4)
    scene_support = {key: len(values) for key, values in scene_bucket.items()}
    weight_total = sum(_safe_float(item.get("sample_weight"), 1.0) for item in samples) or float(len(samples))
    overall_delta = round(
        sum(_safe_float(item.get("target_delta"), 0.0) * _safe_float(item.get("sample_weight"), 1.0) for item in samples) / weight_total,
        4,
    )
    return {
        "scene_bias": scene_bias,
        "scene_support": scene_support,
        "overall_delta": overall_delta,
    }


def _split_samples(samples: list[dict[str, Any]]) -> dict[str, Any]:
    total = len(samples)
    if total >= MIN_HOLDOUT_SAMPLES:
        train_end = max(4, int(total * 0.7))
        valid_end = max(train_end + 1, int(total * 0.85))
        valid_end = min(valid_end, total - 1)
        train = samples[:train_end]
        valid = samples[train_end:valid_end]
        test = samples[valid_end:]
        mode = "time_train_valid_test"
    elif total >= MIN_PERSONAL_SAMPLES:
        train_end = max(4, int(total * 0.8))
        train = samples[:train_end]
        valid = samples[train_end:]
        test = []
        mode = "time_train_valid"
    else:
        train = samples
        valid = []
        test = []
        mode = "in_sample_only"

    def _range_info(items: list[dict[str, Any]]) -> dict[str, Any]:
        if not items:
            return {"count": 0, "start": "", "end": ""}
        return {
            "count": len(items),
            "start": str(items[0].get("created_at") or ""),
            "end": str(items[-1].get("created_at") or ""),
        }

    return {
        "mode": mode,
        "train": train,
        "valid": valid,
        "test": test,
        "ranges": {
            "train": _range_info(train),
            "valid": _range_info(valid),
            "test": _range_info(test),
        },
    }


def _corrected_score(sample: dict[str, Any], artifact: dict[str, Any], mode: str) -> float:
    rule_score = _safe_float(sample.get("rule_score"), 0.0)
    if mode == "raw":
        return round(rule_score, 2)
    if mode == "overall_delta":
        return round(_clamp(rule_score + _safe_float(artifact.get("overall_delta"), 0.0), 0.0, 100.0), 2)
    if mode == "scene_delta":
        delta = _safe_float((artifact.get("scene_bias") or {}).get(str(sample.get("scene_type") or "")), artifact.get("overall_delta", 0.0))
        return round(_clamp(rule_score + delta, 0.0, 100.0), 2)

    coefficients = artifact.get("coefficients") or []
    features = _feature_row(str(sample.get("scene_type") or ""), sample.get("snapshot") or {}, rule_score)
    delta = _safe_float(artifact.get("intercept"), 0.0) + sum(_safe_float(coeff) * value for coeff, value in zip(coefficients, features))
    return round(_clamp(rule_score + delta, 0.0, 100.0), 2)


def _evaluate_strategies(samples: list[dict[str, Any]], artifact: dict[str, Any]) -> dict[str, dict[str, float]]:
    if not samples:
        return {}
    actual = [_safe_float(item.get("target_score"), 0.0) for item in samples]
    out: dict[str, dict[str, float]] = {}
    for mode in ("raw", "overall_delta", "scene_delta", "ridge"):
        if mode == "ridge" and "coefficients" not in artifact:
            continue
        predicted = [_corrected_score(item, artifact, mode) for item in samples]
        out[mode] = {
            "mae": _mae(actual, predicted),
            "rmse": _rmse(actual, predicted),
        }
    return out


def _reference_metrics(metrics: dict[str, Any], selected_mode: str) -> dict[str, float]:
    reference_bucket = metrics.get("test_metrics") or metrics.get("validation_metrics") or metrics.get("train_metrics") or {}
    raw = reference_bucket.get("raw", {})
    selected = reference_bucket.get(selected_mode, raw)
    mae_before = _safe_float(raw.get("mae"), 0.0)
    mae_after = _safe_float(selected.get("mae"), mae_before)
    rmse_before = _safe_float(raw.get("rmse"), 0.0)
    rmse_after = _safe_float(selected.get("rmse"), rmse_before)
    improvement = round(mae_before - mae_after, 3)
    return {
        "mae_before": mae_before,
        "mae_after": mae_after,
        "rmse_before": rmse_before,
        "rmse_after": rmse_after,
        "mae_improvement": improvement,
        "improvement_rate": round(improvement / mae_before * 100, 2) if mae_before else 0.0,
    }


def train_personalized_score_model(db_path: str, base_dir: str, user_email: str) -> dict[str, Any]:
    email = (user_email or "").strip().lower()
    samples = load_personal_samples(db_path, email)
    sample_count = len(samples)
    version = next_model_version(db_path, MODEL_NAME, target_name="score_delta", user_email=email)
    trained_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    split = _split_samples(samples)
    train_samples = split["train"] or samples
    valid_samples = split["valid"]
    test_samples = split["test"]
    bias_info = _compute_scene_bias(train_samples if train_samples else samples)

    artifact: dict[str, Any] = {
        "model_name": MODEL_NAME,
        "model_version": version,
        "trained_at": trained_at,
        "target_name": "score_delta",
        "user_email": email,
        "sample_count": sample_count,
        "feature_names": [
            "rule_score",
            "temperature",
            "humidity",
            "wind_scale",
            "precipitation_prob",
            "aqi",
            "temp_gap_to_comfort",
            "is_rain",
            "is_snow",
            "is_sunny",
            "scene_sport",
            "scene_carWash",
            "scene_dressing",
            "scene_fishing",
            "scene_commute",
            "scene_drying",
        ],
        "scene_bias": bias_info["scene_bias"],
        "scene_support": bias_info["scene_support"],
        "overall_delta": bias_info["overall_delta"],
        "split": split["ranges"],
        "evaluation_mode": split["mode"],
    }

    if sample_count >= MIN_PERSONAL_SAMPLES and len(train_samples) >= MIN_PERSONAL_SAMPLES and Ridge is not None and np is not None:
        x_train = np.array([
            _feature_row(item["scene_type"], item["snapshot"], _safe_float(item["rule_score"], 0.0))
            for item in train_samples
        ], dtype=float)
        y_train = np.array([_safe_float(item.get("target_delta"), 0.0) for item in train_samples], dtype=float)
        weights = np.array(
            [
                _recency_weight(str(item.get("created_at") or "")) * _safe_float(item.get("sample_weight"), 1.0)
                for item in train_samples
            ],
            dtype=float,
        )
        model = Ridge(alpha=1.0)
        model.fit(x_train, y_train, sample_weight=weights)
        artifact.update(
            {
                "mode": "ridge",
                "intercept": round(float(model.intercept_), 6),
                "coefficients": [round(float(value), 6) for value in model.coef_.tolist()],
            }
        )
    else:
        artifact["mode"] = "scene_delta"

    validation_bucket = _evaluate_strategies(valid_samples or test_samples or train_samples, artifact)
    selected_mode = "raw"
    if validation_bucket:
        selected_mode = min(validation_bucket.items(), key=lambda item: (item[1].get("mae", 9999.0), 1 if item[0] == "raw" else 0, item[0]))[0]
    if selected_mode == "ridge" and "coefficients" not in artifact:
        selected_mode = "scene_delta"

    metrics: dict[str, Any] = {
        "mode": selected_mode,
        "selected_strategy": selected_mode,
        "enabled": sample_count >= MIN_PERSONAL_SAMPLES and selected_mode != "raw",
        "sample_count": sample_count,
        "evaluation_mode": split["mode"],
        "split": split["ranges"],
        "train_metrics": _evaluate_strategies(train_samples, artifact),
        "validation_metrics": _evaluate_strategies(valid_samples, artifact),
        "test_metrics": _evaluate_strategies(test_samples, artifact),
        "avg_rule_score": round(sum(_safe_float(item.get("rule_score"), 0.0) for item in samples) / max(1, len(samples)), 2) if samples else 0.0,
        "avg_target_score": round(sum(_safe_float(item.get("target_score"), 0.0) for item in samples) / max(1, len(samples)), 2) if samples else 0.0,
    }
    metrics.update(_reference_metrics(metrics, selected_mode))
    metrics["strategyRanking"] = [
        {"mode": name, "mae": values.get("mae", 0.0), "rmse": values.get("rmse", 0.0)}
        for name, values in sorted(
            (metrics.get("validation_metrics") or metrics.get("test_metrics") or metrics.get("train_metrics") or {}).items(),
            key=lambda item: item[1].get("mae", 9999.0),
        )
    ]
    artifact["metrics"] = metrics
    artifact["mode"] = selected_mode

    artifact_path = save_json_artifact(base_dir, "models", f"personalized_{email.replace('@', '_at_')}_v{version}.json", artifact)
    run = record_training_run(
        db_path,
        model_name=MODEL_NAME,
        model_version=version,
        target_name="score_delta",
        sample_count=sample_count,
        metrics=metrics,
        artifact_path=artifact_path,
        user_email=email,
        status="success" if sample_count else "insufficient_data",
    )
    run["artifact"] = artifact
    return run


def latest_personalized_model(db_path: str, user_email: str) -> dict[str, Any] | None:
    email = (user_email or "").strip().lower()
    if not email:
        return None
    run = latest_training_run(db_path, model_name=MODEL_NAME, target_name="score_delta", user_email=email)
    if not run:
        return None
    run["artifact"] = load_json_artifact(run.get("artifact_path"))
    return run


def _confidence_for_adjustment(scene_key: str, artifact: dict[str, Any]) -> float:
    metrics = artifact.get("metrics") or {}
    mode = str(artifact.get("mode") or metrics.get("mode") or "raw")
    support = _safe_int((artifact.get("scene_support") or {}).get(scene_key), 0)
    validation_bucket = metrics.get("validation_metrics") or metrics.get("test_metrics") or metrics.get("train_metrics") or {}
    validation_mae = _safe_float((validation_bucket.get(mode) or {}).get("mae"), metrics.get("mae_after", 0.0))
    base = 0.24
    base += min(0.22, _safe_int(artifact.get("sample_count"), 0) / 40.0)
    base += min(0.16, support / 12.0)
    base += min(0.18, max(0.0, _safe_float(metrics.get("improvement_rate"), 0.0)) / 100.0)
    if mode == "ridge":
        base += 0.08
    base -= min(0.14, validation_mae / 20.0)
    return round(max(0.12, min(0.95, base)), 2)


def apply_personalized_adjustment(
    scene_key: str,
    weather_snapshot: dict[str, Any],
    rule_score: float,
    model_run: dict[str, Any] | None,
) -> dict[str, Any]:
    artifact = (model_run or {}).get("artifact") if isinstance(model_run, dict) else None
    if not isinstance(artifact, dict):
        return {
            "rule_score": round(rule_score, 1),
            "corrected_score": round(rule_score, 1),
            "model_adjustment": 0.0,
            "model_enabled": False,
            "confidence": 0.0,
            "top_factors": [],
            "model_version": None,
        }

    mode = str(artifact.get("mode") or "raw")
    contributions: list[dict[str, Any]]
    if mode == "ridge" and artifact.get("coefficients"):
        coefficients = [float(value) for value in artifact.get("coefficients") or []]
        features = _feature_row(scene_key, weather_snapshot, rule_score)
        delta = _safe_float(artifact.get("intercept"), 0.0) + sum(coeff * value for coeff, value in zip(coefficients, features))
        corrected_score = round(_clamp(rule_score + delta, 0.0, 100.0), 1)
        contributions = [
            {
                "factor": name,
                "weight": round(coeff, 4),
                "value": round(value, 3),
                "impact": round(coeff * value, 3),
            }
            for name, coeff, value in zip(artifact.get("feature_names") or [], coefficients, features)
        ]
    elif mode == "scene_delta":
        delta = _safe_float((artifact.get("scene_bias") or {}).get(scene_key), artifact.get("overall_delta", 0.0))
        corrected_score = round(_clamp(rule_score + delta, 0.0, 100.0), 1)
        contributions = [
            {"factor": f"scene_bias:{scene_key}", "weight": round(delta, 4), "value": 1.0, "impact": round(delta, 3)}
        ]
    elif mode == "overall_delta":
        delta = _safe_float(artifact.get("overall_delta"), 0.0)
        corrected_score = round(_clamp(rule_score + delta, 0.0, 100.0), 1)
        contributions = [{"factor": "overall_delta", "weight": round(delta, 4), "value": 1.0, "impact": round(delta, 3)}]
    else:
        corrected_score = round(rule_score, 1)
        contributions = []

    top_factors = sorted(contributions, key=lambda item: abs(float(item["impact"])), reverse=True)[:5]
    return {
        "rule_score": round(rule_score, 1),
        "corrected_score": corrected_score,
        "model_adjustment": round(corrected_score - rule_score, 2),
        "model_enabled": bool((artifact.get("metrics") or {}).get("enabled")),
        "confidence": _confidence_for_adjustment(scene_key, artifact) if (artifact.get("metrics") or {}).get("enabled") else 0.0,
        "top_factors": top_factors,
        "model_version": artifact.get("model_version"),
    }
