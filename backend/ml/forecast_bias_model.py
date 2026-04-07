from __future__ import annotations

import os
from datetime import datetime, timedelta
from typing import Any

try:
    import pandas as pd
except ImportError:
    pd = None

try:
    from sklearn.ensemble import GradientBoostingRegressor, RandomForestRegressor
except ImportError:
    GradientBoostingRegressor = None
    RandomForestRegressor = None

try:
    from sklearn.linear_model import Ridge
except ImportError:
    Ridge = None

from backend.ml.forecast_bias_eval import build_strategy_ranking, evaluate_forecast_bias_model
from backend.ml.forecast_bias_features import (
    build_feature_matrix,
    build_forecast_training_samples,
    build_recent_error_reference,
    horizon_bucket,
    normalize_weather_type,
    parse_datetime,
    safe_float,
    safe_int,
    samples_to_dataframe,
    season_from_month,
)
from backend.services.model_registry import (
    latest_training_run,
    load_joblib_artifact,
    load_json_artifact,
    next_model_version,
    record_training_run,
    save_joblib_artifact,
)

MODEL_NAME = "forecast_bias"
TARGET_NAME = "temperature"
MIN_TRAINING_SAMPLES = 24
MIN_CITY_SUPPORT = 4
MIN_CITY_HORIZON_SUPPORT = 3
FALLBACK_STRATEGIES = (
    "raw",
    "overall_bias",
    "city_bias",
    "city_horizon_bias",
    "residual_regression_global",
    "fallback_chain",
)


def load_training_samples(db_path: str, days: int = 240) -> list[dict[str, Any]]:
    return build_forecast_training_samples(db_path, days)


def _split_record_samples(samples: list[dict[str, Any]], valid_ratio: float = 0.2) -> dict[str, Any]:
    ordered = sorted(samples, key=lambda item: (parse_datetime(item.get("target_time")).timestamp(), str(item.get("city") or "")))
    total = len(ordered)
    if total < MIN_TRAINING_SAMPLES:
        train = ordered
        valid: list[dict[str, Any]] = []
        test: list[dict[str, Any]] = []
        mode = "in_sample_only"
    else:
        valid_size = max(4, int(total * valid_ratio))
        test_size = max(4, int(total * 0.1)) if total >= 48 else 0
        if valid_size + test_size >= total:
            valid_size = max(2, total // 5)
            test_size = 0
        train_end = max(8, total - valid_size - test_size)
        valid_end = total - test_size if test_size else total
        train = ordered[:train_end]
        valid = ordered[train_end:valid_end]
        test = ordered[valid_end:] if test_size else []
        mode = "time_train_valid_test" if test_size else "time_train_valid"

    def _range_info(part: list[dict[str, Any]]) -> dict[str, Any]:
        if not part:
            return {"count": 0, "start": "", "end": ""}
        return {
            "count": len(part),
            "start": str(part[0].get("target_time") or ""),
            "end": str(part[-1].get("target_time") or ""),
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


def time_based_split(frame, valid_ratio: float = 0.2) -> dict[str, Any]:
    if pd is None:
        return _split_record_samples(frame.to_dict("records") if hasattr(frame, "to_dict") else list(frame or []), valid_ratio)
    if frame is None or frame.empty:
        empty = frame.iloc[0:0].copy() if frame is not None else pd.DataFrame()
        return {
            "mode": "empty",
            "train": empty,
            "valid": empty,
            "test": empty,
            "ranges": {
                "train": {"count": 0, "start": "", "end": ""},
                "valid": {"count": 0, "start": "", "end": ""},
                "test": {"count": 0, "start": "", "end": ""},
            },
        }

    work = frame.sort_values(["target_time", "forecast_issue_time", "city"]).reset_index(drop=True)
    total = len(work)

    if total < MIN_TRAINING_SAMPLES:
        train = work.copy()
        valid = work.iloc[0:0].copy()
        test = work.iloc[0:0].copy()
        mode = "in_sample_only"
    else:
        valid_size = max(4, int(total * valid_ratio))
        test_size = max(4, int(total * 0.1)) if total >= 48 else 0
        if valid_size + test_size >= total:
            valid_size = max(2, total // 5)
            test_size = 0
        train_end = max(8, total - valid_size - test_size)
        valid_end = total - test_size if test_size else total
        train = work.iloc[:train_end].copy()
        valid = work.iloc[train_end:valid_end].copy()
        test = work.iloc[valid_end:].copy() if test_size else work.iloc[0:0].copy()
        mode = "time_train_valid_test" if test_size else "time_train_valid"

    def _range_info(part):
        if part is None or part.empty:
            return {"count": 0, "start": "", "end": ""}
        return {
            "count": int(len(part)),
            "start": part.iloc[0]["target_time"].strftime("%Y-%m-%d %H:%M:%S"),
            "end": part.iloc[-1]["target_time"].strftime("%Y-%m-%d %H:%M:%S"),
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


def _make_regressor() -> tuple[str, Any | None]:
    if GradientBoostingRegressor is not None:
        return (
            "GradientBoostingRegressor",
            GradientBoostingRegressor(
                random_state=42,
                n_estimators=180,
                learning_rate=0.05,
                max_depth=3,
            ),
        )
    if RandomForestRegressor is not None:
        return (
            "RandomForestRegressor",
            RandomForestRegressor(
                random_state=42,
                n_estimators=220,
                max_depth=8,
                min_samples_leaf=2,
            ),
        )
    if Ridge is not None:
        return ("Ridge", Ridge(alpha=1.0))
    return ("unavailable", None)


def _to_float(value: Any, default: float = 0.0) -> float:
    result = safe_float(value, default)
    return float(result if result is not None else default)


def _build_bias_stats(train_frame) -> dict[str, Any]:
    if train_frame is None or (hasattr(train_frame, "empty") and train_frame.empty) or (isinstance(train_frame, list) and not train_frame):
        return {
            "overall_bias": 0.0,
            "overall_support": 0,
            "city_bias": {},
            "city_support": {},
            "horizon_bias": {},
            "horizon_support": {},
            "city_horizon_bias": {},
            "city_horizon_support": {},
            "recent_error_reference": {"__global__": {"sample_count": 0}},
            "cities": [],
        }

    if isinstance(train_frame, list):
        errors = [_to_float(item.get("residual_temp"), 0.0) for item in train_frame]
        overall_bias = round(sum(errors) / max(1, len(errors)), 4)
        city_bias: dict[str, list[float]] = {}
        horizon_bias: dict[str, list[float]] = {}
        city_horizon_bias: dict[str, list[float]] = {}
        for item in train_frame:
            city = str(item.get("city") or "Unknown")
            bucket = horizon_bucket(item.get("forecast_horizon_hours"))
            residual = _to_float(item.get("residual_temp"), 0.0)
            city_bias.setdefault(city, []).append(residual)
            horizon_bias.setdefault(bucket, []).append(residual)
            city_horizon_bias.setdefault(f"{city}|{bucket}", []).append(residual)
        return {
            "overall_bias": overall_bias,
            "overall_support": len(train_frame),
            "city_bias": {key: round(sum(values) / len(values), 4) for key, values in city_bias.items()},
            "city_support": {key: len(values) for key, values in city_bias.items()},
            "horizon_bias": {key: round(sum(values) / len(values), 4) for key, values in horizon_bias.items()},
            "horizon_support": {key: len(values) for key, values in horizon_bias.items()},
            "city_horizon_bias": {key: round(sum(values) / len(values), 4) for key, values in city_horizon_bias.items()},
            "city_horizon_support": {key: len(values) for key, values in city_horizon_bias.items()},
            "recent_error_reference": build_recent_error_reference(train_frame),
            "cities": sorted({str(item.get("city") or "Unknown") for item in train_frame}),
        }

    overall_bias = round(float(train_frame["residual_temp"].mean()), 4)
    city_group = train_frame.groupby("city")["residual_temp"].agg(["mean", "count"]).reset_index()
    horizon_group = train_frame.groupby("horizon_bucket")["residual_temp"].agg(["mean", "count"]).reset_index()
    city_horizon_group = train_frame.groupby(["city", "horizon_bucket"])["residual_temp"].agg(["mean", "count"]).reset_index()

    return {
        "overall_bias": overall_bias,
        "overall_support": int(len(train_frame)),
        "city_bias": {str(row["city"]): round(float(row["mean"]), 4) for _, row in city_group.iterrows()},
        "city_support": {str(row["city"]): int(row["count"]) for _, row in city_group.iterrows()},
        "horizon_bias": {str(row["horizon_bucket"]): round(float(row["mean"]), 4) for _, row in horizon_group.iterrows()},
        "horizon_support": {str(row["horizon_bucket"]): int(row["count"]) for _, row in horizon_group.iterrows()},
        "city_horizon_bias": {
            f"{row['city']}|{row['horizon_bucket']}": round(float(row["mean"]), 4)
            for _, row in city_horizon_group.iterrows()
        },
        "city_horizon_support": {
            f"{row['city']}|{row['horizon_bucket']}": int(row["count"])
            for _, row in city_horizon_group.iterrows()
        },
        "recent_error_reference": build_recent_error_reference(train_frame.to_dict("records")),
        "cities": sorted({str(city) for city in train_frame["city"].tolist()}),
    }


def _build_runtime_frame(raw_rows: list[dict[str, Any]], artifact: dict[str, Any]) -> Any:
    if pd is None:
        raise RuntimeError("pandas is required for forecast bias inference")

    recent_reference = (artifact.get("bias_stats") or {}).get("recent_error_reference") or {}
    rows: list[dict[str, Any]] = []
    default_issue_time = datetime.now().strftime("%Y-%m-%d 08:00:00")
    for row in raw_rows:
        city = str(row.get("city") or "Unknown")
        date_text = str(row.get("target_time") or row.get("date") or "").strip()
        if len(date_text) <= 10:
            date_text = f"{date_text} 12:00:00"
        target_dt = parse_datetime(date_text)
        memory = recent_reference.get(city) or recent_reference.get("__global__") or {}
        weather_text = str(row.get("weather") or row.get("forecast_weather_text") or "")
        rows.append(
            {
                "city": city,
                "target_time": target_dt.strftime("%Y-%m-%d %H:%M:%S"),
                "target_date": target_dt.strftime("%Y-%m-%d"),
                "forecast_issue_time": str(row.get("forecast_issue_time") or default_issue_time),
                "forecast_horizon_hours": safe_int(
                    row.get("forecast_horizon_hours"),
                    safe_int(row.get("horizon_days"), 1) * 24,
                ),
                "forecast_temp": _to_float(row.get("raw_temp", row.get("forecast_temp")), 0.0),
                "actual_temp": None,
                "residual_temp": None,
                "forecast_humidity": safe_float(row.get("humidity"), 0.0),
                "forecast_wind_speed": safe_float(row.get("wind_scale"), 0.0),
                "forecast_aqi": safe_float(row.get("aqi"), 0.0),
                "forecast_weather_type": normalize_weather_type(weather_text),
                "forecast_weather_text": weather_text,
                "forecast_precip_prob": safe_float(row.get("pop"), 0.0),
                "warning_flag": safe_int(row.get("warning_flag"), 0),
                "target_hour": target_dt.hour,
                "target_day_of_week": target_dt.weekday(),
                "target_month": target_dt.month,
                "season": season_from_month(target_dt.month),
                "city_recent_3d_mean_error": safe_float(memory.get("city_recent_3d_mean_error"), 0.0),
                "city_recent_7d_mean_error": safe_float(memory.get("city_recent_7d_mean_error"), 0.0),
                "city_same_hour_recent_mean_error": safe_float(memory.get("city_same_hour_recent_mean_error"), 0.0),
                "raw_temp": _to_float(row.get("raw_temp", row.get("forecast_temp")), 0.0),
                "date": target_dt.strftime("%Y-%m-%d"),
                "horizon_days": safe_int(row.get("horizon_days"), max(1, safe_int(row.get("forecast_horizon_hours"), 24) // 24)),
            }
        )

    runtime_frame = pd.DataFrame(rows)
    runtime_frame["target_time"] = pd.to_datetime(runtime_frame["target_time"])
    runtime_frame["forecast_issue_time"] = pd.to_datetime(runtime_frame["forecast_issue_time"])
    runtime_frame["horizon_bucket"] = runtime_frame["forecast_horizon_hours"].apply(horizon_bucket)
    return runtime_frame


def _predict_bias_with_regression(runtime_frame, artifact: dict[str, Any]) -> list[float]:
    model = artifact.get("global_model")
    if model is None or runtime_frame is None or runtime_frame.empty:
        return [0.0] * int(len(runtime_frame or []))
    matrix, _ = build_feature_matrix(runtime_frame, artifact.get("feature_schema") or [])
    try:
        return [round(float(value), 4) for value in model.predict(matrix)]
    except Exception:
        return [0.0] * len(runtime_frame)


def _evaluate_strategy(eval_frame, predicted_bias: list[float], mode: str) -> dict[str, Any]:
    if eval_frame is None or eval_frame.empty:
        return evaluate_forecast_bias_model(pd.DataFrame())
    work = eval_frame.copy()
    work["raw_prediction"] = work["forecast_temp"].astype(float)
    work["corrected_prediction"] = work["forecast_temp"].astype(float) + predicted_bias
    metrics = evaluate_forecast_bias_model(work, raw_col="raw_prediction", corrected_col="corrected_prediction")
    metrics["mode"] = mode
    return metrics


def _predict_from_bias_stats(row, bias_stats: dict[str, Any], mode: str) -> tuple[float, int]:
    city = str(row["city"])
    bucket = str(row["horizon_bucket"])
    overall_bias = _to_float(bias_stats.get("overall_bias"), 0.0)
    city_bias = bias_stats.get("city_bias") or {}
    city_support = bias_stats.get("city_support") or {}
    horizon_bias = bias_stats.get("horizon_bias") or {}
    city_horizon_bias = bias_stats.get("city_horizon_bias") or {}
    city_horizon_support = bias_stats.get("city_horizon_support") or {}

    if mode == "overall_bias":
        return overall_bias, safe_int(bias_stats.get("overall_support"), 0)
    if mode == "city_bias":
        return _to_float(city_bias.get(city), overall_bias), safe_int(city_support.get(city), 0)
    key = f"{city}|{bucket}"
    if mode == "city_horizon_bias":
        if key in city_horizon_bias:
            return _to_float(city_horizon_bias.get(key), overall_bias), safe_int(city_horizon_support.get(key), 0)
        if city in city_bias:
            return _to_float(city_bias.get(city), overall_bias), safe_int(city_support.get(city), 0)
    return _to_float(horizon_bias.get(bucket), overall_bias), safe_int((bias_stats.get("horizon_support") or {}).get(bucket), 0)


def _predict_eval_frame(eval_frame, artifact: dict[str, Any], mode: str) -> list[float]:
    if eval_frame is None or eval_frame.empty:
        return []
    if mode == "raw":
        return [0.0] * len(eval_frame)
    if mode == "residual_regression_global":
        return _predict_bias_with_regression(eval_frame, artifact)
    if mode == "fallback_chain":
        predictions = []
        for _, row in eval_frame.iterrows():
            forecast = predict_with_fallback(row.to_dict(), artifact)
            predictions.append(_to_float(forecast.get("predicted_bias"), 0.0))
        return predictions
    return [_predict_from_bias_stats(row, artifact.get("bias_stats") or {}, mode)[0] for _, row in eval_frame.iterrows()]


def _validation_split(split: dict[str, Any]):
    valid = split.get("valid")
    test = split.get("test")
    train = split.get("train")
    if valid is not None and ((hasattr(valid, "empty") and not valid.empty) or (isinstance(valid, list) and len(valid) > 0)):
        return valid, "validation"
    if test is not None and ((hasattr(test, "empty") and not test.empty) or (isinstance(test, list) and len(test) > 0)):
        return test, "test"
    return train, "train"


def _evaluate_strategy_records(records: list[dict[str, Any]], artifact: dict[str, Any], mode: str) -> dict[str, Any]:
    if not records:
        return evaluate_forecast_bias_model(pd.DataFrame() if pd is not None else [])

    rows: list[dict[str, Any]] = []
    horizon_buckets = ("0-24h", "24-48h", "48-72h", "72h+")
    by_horizon: dict[str, list[tuple[float, float, float]]] = {bucket: [] for bucket in horizon_buckets}
    by_city: dict[str, list[tuple[float, float, float]]] = {}
    for record in records:
        raw_temp = _to_float(record.get("forecast_temp"), 0.0)
        actual_temp = _to_float(record.get("actual_temp"), 0.0)
        if mode == "raw":
            predicted_bias = 0.0
        elif mode == "residual_regression_global" and artifact.get("global_model") is not None and pd is not None:
            runtime = _build_runtime_frame(
                [
                    {
                        "city": record.get("city"),
                        "date": record.get("target_date"),
                        "target_time": record.get("target_time"),
                        "forecast_issue_time": record.get("forecast_issue_time"),
                        "horizon_days": max(1, safe_int(record.get("forecast_horizon_hours"), 24) // 24),
                        "forecast_horizon_hours": record.get("forecast_horizon_hours"),
                        "raw_temp": record.get("forecast_temp"),
                        "humidity": record.get("forecast_humidity"),
                        "wind_scale": record.get("forecast_wind_speed"),
                        "aqi": record.get("forecast_aqi"),
                        "weather": record.get("forecast_weather_text"),
                        "pop": record.get("forecast_precip_prob"),
                    }
                ],
                artifact,
            )
            predicted_bias = _to_float(_predict_bias_with_regression(runtime, artifact)[0], 0.0)
        elif mode == "fallback_chain":
            predicted_bias = _to_float(
                predict_with_fallback(
                    {
                        **record,
                        "raw_temp": record.get("forecast_temp"),
                        "date": record.get("target_date"),
                        "horizon_bucket": horizon_bucket(record.get("forecast_horizon_hours")),
                    },
                    artifact,
                ).get("predicted_bias"),
                0.0,
            )
        else:
            predicted_bias = _predict_from_bias_stats(
                {
                    "city": record.get("city"),
                    "horizon_bucket": horizon_bucket(record.get("forecast_horizon_hours")),
                },
                artifact.get("bias_stats") or {},
                mode,
            )[0]

        corrected_temp = raw_temp + predicted_bias
        rows.append({"city": record.get("city"), "raw": raw_temp, "corrected": corrected_temp, "actual": actual_temp, "bucket": horizon_bucket(record.get("forecast_horizon_hours"))})
        by_horizon[rows[-1]["bucket"]].append((actual_temp, raw_temp, corrected_temp))
        by_city.setdefault(str(record.get("city") or "Unknown"), []).append((actual_temp, raw_temp, corrected_temp))

    def _bucket_metrics(triples: list[tuple[float, float, float]]) -> dict[str, Any]:
        actual = [item[0] for item in triples]
        raw = [item[1] for item in triples]
        corrected = [item[2] for item in triples]
        raw_mae = round(sum(abs(a - b) for a, b in zip(actual, raw)) / max(1, len(actual)), 4)
        corrected_mae = round(sum(abs(a - b) for a, b in zip(actual, corrected)) / max(1, len(actual)), 4)
        raw_rmse = round((sum((a - b) ** 2 for a, b in zip(actual, raw)) / max(1, len(actual))) ** 0.5, 4)
        corrected_rmse = round((sum((a - b) ** 2 for a, b in zip(actual, corrected)) / max(1, len(actual))) ** 0.5, 4)
        raw_bias = round(sum((b - a) for a, b in zip(actual, raw)) / max(1, len(actual)), 4)
        corrected_bias = round(sum((b - a) for a, b in zip(actual, corrected)) / max(1, len(actual)), 4)
        improvement_pct = round((raw_mae - corrected_mae) / raw_mae * 100.0, 2) if raw_mae else 0.0
        return {
            "sample_count": len(triples),
            "raw_mae": raw_mae,
            "corrected_mae": corrected_mae,
            "raw_rmse": raw_rmse,
            "corrected_rmse": corrected_rmse,
            "raw_bias": raw_bias,
            "corrected_bias": corrected_bias,
            "improvement_pct": improvement_pct,
        }

    overall = _bucket_metrics([(item["actual"], item["raw"], item["corrected"]) for item in rows])
    by_horizon_rows = []
    for bucket in horizon_buckets:
        metrics = _bucket_metrics(by_horizon.get(bucket) or [])
        by_horizon_rows.append(
            {
                "bucket": bucket,
                "sample_count": metrics["sample_count"],
                "raw_mae": metrics["raw_mae"],
                "corrected_mae": metrics["corrected_mae"],
                "improvement_pct": metrics["improvement_pct"],
            }
        )
    by_city_rows = []
    for city, triples in sorted(by_city.items(), key=lambda item: len(item[1]), reverse=True)[:8]:
        if len(triples) < 4:
            continue
        metrics = _bucket_metrics(triples)
        by_city_rows.append(
            {
                "city": city,
                "sample_count": metrics["sample_count"],
                "raw_mae": metrics["raw_mae"],
                "corrected_mae": metrics["corrected_mae"],
                "improvement_pct": metrics["improvement_pct"],
            }
        )
    return {"overall": overall, "by_horizon": by_horizon_rows, "by_city": by_city_rows, "mode": mode}


def _build_report_metrics(strategy_metrics: dict[str, dict[str, Any]], selected_strategy: str, split: dict[str, Any], sample_count: int) -> dict[str, Any]:
    selected = strategy_metrics.get(selected_strategy) or strategy_metrics.get("raw") or evaluate_forecast_bias_model(pd.DataFrame())
    raw_overall = (strategy_metrics.get("raw") or {}).get("overall") or {}
    selected_overall = selected.get("overall") or {}
    metrics: dict[str, Any] = {
        "mode": selected_strategy,
        "selected_strategy": selected_strategy,
        "enabled": bool(selected_strategy != "raw"),
        "sample_count": sample_count,
        "evaluation_mode": split.get("mode") or "in_sample_only",
        "split": split.get("ranges") or {},
        "overall": selected_overall,
        "by_horizon": selected.get("by_horizon") or [],
        "by_city": selected.get("by_city") or [],
        "raw_mae": _to_float(raw_overall.get("raw_mae"), 0.0),
        "corrected_mae": _to_float(selected_overall.get("corrected_mae"), 0.0),
        "raw_rmse": _to_float(raw_overall.get("raw_rmse"), 0.0),
        "corrected_rmse": _to_float(selected_overall.get("corrected_rmse"), 0.0),
        "raw_bias": _to_float(raw_overall.get("raw_bias"), 0.0),
        "corrected_bias": _to_float(selected_overall.get("corrected_bias"), 0.0),
        "improvement_pct": _to_float(selected_overall.get("improvement_pct"), 0.0),
        "strategyRanking": build_strategy_ranking(strategy_metrics),
        "strategy_metrics": strategy_metrics,
    }
    metrics["mae_before"] = metrics["raw_mae"]
    metrics["mae_after"] = metrics["corrected_mae"]
    metrics["rmse_before"] = metrics["raw_rmse"]
    metrics["rmse_after"] = metrics["corrected_rmse"]
    metrics["mae_improvement"] = round(metrics["mae_before"] - metrics["mae_after"], 4)
    return metrics


def train_forecast_bias_model(db_path: str, base_dir: str, days: int = 240) -> dict[str, Any]:
    train_started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    version = next_model_version(db_path, MODEL_NAME, target_name=TARGET_NAME)
    samples = load_training_samples(db_path, days)
    sample_count = len(samples)
    feature_schema: list[str] = []

    if pd is None:
        split = _split_record_samples(samples)
        train_records = split["train"] or samples
        valid_records, _selection_name = _validation_split(split)
        bias_stats = _build_bias_stats(train_records if train_records else samples)
        artifact = {
            "model_name": MODEL_NAME,
            "model_version": version,
            "target_name": TARGET_NAME,
            "trained_at": train_started_at,
            "sample_count": sample_count,
            "feature_schema": feature_schema,
            "feature_schema_json": {"columns": feature_schema},
            "bias_stats": bias_stats,
            "global_model_name": "bias_only",
            "global_model": None,
            "time_split": split["ranges"],
            "selection_split": "validation" if split["valid"] else "train",
        }
        selection_records = valid_records if valid_records else train_records
        strategy_metrics = {
            "raw": _evaluate_strategy_records(selection_records, artifact, "raw"),
            "overall_bias": _evaluate_strategy_records(selection_records, artifact, "overall_bias"),
            "city_bias": _evaluate_strategy_records(selection_records, artifact, "city_bias"),
            "city_horizon_bias": _evaluate_strategy_records(selection_records, artifact, "city_horizon_bias"),
            "fallback_chain": _evaluate_strategy_records(selection_records, artifact, "fallback_chain"),
        }
        ranking = build_strategy_ranking(strategy_metrics)
        selected_strategy = ranking[0]["mode"] if ranking else "overall_bias"
        metrics = _build_report_metrics(strategy_metrics, selected_strategy, split, sample_count)
        metrics["selection_split"] = "validation" if split["valid"] else "train"
        metrics["validation_mae"] = _to_float((metrics.get("overall") or {}).get("corrected_mae"), 0.0)
        metrics["model_name_used"] = "bias_only"
        metrics["fallback_reason"] = "pandas_unavailable_bias_only"
        metrics["enabled"] = bool(sample_count >= MIN_CITY_SUPPORT and selected_strategy != "raw")
        artifact["metrics"] = metrics
        artifact["strategy_selected"] = selected_strategy
        artifact["model_enabled"] = metrics["enabled"]
        artifact = {
            **artifact,
        }
        artifact_path = save_joblib_artifact(
            base_dir,
            "forecast_bias",
            f"forecast_bias_temperature_v{version}_{datetime.now().strftime('%Y%m%d%H%M%S')}.joblib",
            artifact,
        )
        run = record_training_run(
            db_path,
            model_name=MODEL_NAME,
            model_version=version,
            target_name=TARGET_NAME,
            sample_count=sample_count,
            metrics=metrics,
            artifact_path=artifact_path,
            status="success" if sample_count else "insufficient_data",
            train_start_time=train_started_at,
            train_end_time=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            feature_schema={"columns": feature_schema},
            error_message="" if sample_count else "insufficient_data",
        )
        run["artifact"] = artifact
        return run

    frame = samples_to_dataframe(samples)
    split = time_based_split(frame)
    train_frame = split["train"]
    valid_frame, selection_split_name = _validation_split(split)
    bias_stats = _build_bias_stats(train_frame if not train_frame.empty else frame)

    model_name_used, regressor = _make_regressor()
    global_model = None
    validation_mae = 0.0
    if regressor is not None and train_frame is not None and len(train_frame) >= MIN_TRAINING_SAMPLES:
        train_matrix, feature_schema = build_feature_matrix(train_frame)
        try:
            regressor.fit(train_matrix, train_frame["residual_temp"].astype(float))
            global_model = regressor
        except Exception:
            global_model = None
            feature_schema = train_matrix.columns.tolist()
    elif train_frame is not None and not train_frame.empty:
        _, feature_schema = build_feature_matrix(train_frame)

    artifact = {
        "model_name": MODEL_NAME,
        "model_version": version,
        "target_name": TARGET_NAME,
        "trained_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "sample_count": sample_count,
        "feature_schema": feature_schema,
        "feature_schema_json": {"columns": feature_schema},
        "bias_stats": bias_stats,
        "global_model_name": model_name_used,
        "global_model": global_model,
        "time_split": split["ranges"],
        "selection_split": selection_split_name,
    }

    strategy_metrics: dict[str, dict[str, Any]] = {}
    selection_frame = valid_frame if valid_frame is not None and not valid_frame.empty else train_frame
    for mode in FALLBACK_STRATEGIES:
        if mode == "residual_regression_global" and global_model is None:
            continue
        predicted_bias = _predict_eval_frame(selection_frame, artifact, mode)
        strategy_metrics[mode] = _evaluate_strategy(selection_frame, predicted_bias, mode)

    ranking = build_strategy_ranking(strategy_metrics)
    selected_strategy = ranking[0]["mode"] if ranking else "overall_bias"
    selected_metrics = strategy_metrics.get(selected_strategy) or {}
    selected_overall = selected_metrics.get("overall") or {}
    validation_mae = _to_float(selected_overall.get("corrected_mae"), 0.0)

    metrics = _build_report_metrics(strategy_metrics, selected_strategy, split, sample_count)
    metrics["selection_split"] = selection_split_name
    metrics["validation_mae"] = validation_mae
    metrics["model_name_used"] = model_name_used
    metrics["fallback_reason"] = "" if selected_strategy != "raw" else "insufficient_improvement"
    metrics["support_summary"] = {
        "overall": safe_int(bias_stats.get("overall_support"), 0),
        "city": len(bias_stats.get("city_support") or {}),
        "city_horizon": len(bias_stats.get("city_horizon_support") or {}),
    }
    metrics["enabled"] = bool(sample_count >= MIN_TRAINING_SAMPLES and selected_strategy != "raw")

    artifact["metrics"] = metrics
    artifact["strategy_selected"] = selected_strategy
    artifact["model_enabled"] = metrics["enabled"]
    artifact["validation_summary"] = {
        "selected_strategy": selected_strategy,
        "selected_mae": validation_mae,
        "ranking": ranking,
    }

    artifact_path = save_joblib_artifact(
        base_dir,
        "forecast_bias",
        f"forecast_bias_temperature_v{version}_{datetime.now().strftime('%Y%m%d%H%M%S')}.joblib",
        artifact,
    )
    run = record_training_run(
        db_path,
        model_name=MODEL_NAME,
        model_version=version,
        target_name=TARGET_NAME,
        sample_count=sample_count,
        metrics=metrics,
        artifact_path=artifact_path,
        status="success" if sample_count else "insufficient_data",
        train_start_time=train_started_at,
        train_end_time=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        feature_schema={"columns": feature_schema},
        error_message="",
    )
    run["artifact"] = artifact
    return run


def latest_forecast_model(db_path: str) -> dict[str, Any] | None:
    run = latest_training_run(db_path, model_name=MODEL_NAME, target_name=TARGET_NAME)
    if not run:
        return None
    artifact_path = str(run.get("artifact_path") or "")
    artifact = load_joblib_artifact(artifact_path)
    if artifact is None and artifact_path.endswith(".json"):
        artifact = load_json_artifact(artifact_path)
    run["artifact"] = artifact
    return run


def _confidence_score(strategy_used: str, support_sample_count: int, artifact: dict[str, Any], city_seen: bool, bucket_seen: bool) -> float:
    metrics = artifact.get("metrics") or {}
    validation_mae = _to_float(metrics.get("validation_mae"), _to_float(metrics.get("corrected_mae"), 0.0))
    base = 0.28
    base += min(0.28, support_sample_count / 40.0)
    if strategy_used == "city_horizon_bias":
        base += 0.16
    elif strategy_used == "city_bias":
        base += 0.1
    elif strategy_used == "residual_regression_global":
        base += 0.08
    else:
        base -= 0.06
    if city_seen:
        base += 0.08
    if bucket_seen:
        base += 0.05
    base -= min(0.18, validation_mae / 18.0)
    return round(max(0.12, min(0.96, base)), 2)


def predict_with_fallback(sample: dict[str, Any], artifact: dict[str, Any]) -> dict[str, Any]:
    bias_stats = artifact.get("bias_stats") or {}
    city = str(sample.get("city") or "Unknown")
    bucket = str(sample.get("horizon_bucket") or horizon_bucket(sample.get("forecast_horizon_hours")))
    city_key = f"{city}|{bucket}"

    city_horizon_support = safe_int((bias_stats.get("city_horizon_support") or {}).get(city_key), 0)
    city_support = safe_int((bias_stats.get("city_support") or {}).get(city), 0)
    overall_support = safe_int(bias_stats.get("overall_support"), 0)
    city_seen = city_support > 0
    bucket_seen = city_horizon_support > 0
    global_model_ready = artifact.get("global_model") is not None and bool(artifact.get("model_enabled"))

    if city_horizon_support >= MIN_CITY_HORIZON_SUPPORT:
        predicted_bias = _to_float((bias_stats.get("city_horizon_bias") or {}).get(city_key), _to_float(bias_stats.get("overall_bias"), 0.0))
        strategy = "city_horizon_bias"
        support_sample_count = city_horizon_support
        fallback_reason = ""
    elif city_support >= MIN_CITY_SUPPORT:
        predicted_bias = _to_float((bias_stats.get("city_bias") or {}).get(city), _to_float(bias_stats.get("overall_bias"), 0.0))
        strategy = "city_bias"
        support_sample_count = city_support
        fallback_reason = "insufficient_city_horizon_support"
    elif global_model_ready:
        runtime_frame = _build_runtime_frame([sample], artifact)
        predicted_bias = _to_float(_predict_bias_with_regression(runtime_frame, artifact)[0], 0.0)
        strategy = "residual_regression_global"
        support_sample_count = overall_support
        fallback_reason = "city_unseen_use_global_regression"
    else:
        predicted_bias = _to_float(bias_stats.get("overall_bias"), 0.0)
        strategy = "overall_bias"
        support_sample_count = overall_support
        fallback_reason = "global_model_unavailable_use_overall_bias"

    raw_temp = _to_float(sample.get("raw_temp", sample.get("forecast_temp")), 0.0)
    corrected_temp = round(raw_temp + predicted_bias, 1)
    return {
        "raw_temp": round(raw_temp, 1),
        "corrected_temp": corrected_temp,
        "predicted_bias": round(predicted_bias, 4),
        "strategy_used": strategy,
        "confidence_score": _confidence_score(strategy, support_sample_count, artifact, city_seen, bucket_seen),
        "support_sample_count": support_sample_count,
        "model_enabled": bool(artifact.get("model_enabled")),
        "fallback_reason": fallback_reason,
    }


def apply_forecast_model(raw_rows: list[dict[str, Any]], model_run: dict[str, Any] | None) -> dict[str, Any]:
    artifact = (model_run or {}).get("artifact") if isinstance(model_run, dict) else None
    if not isinstance(artifact, dict):
        corrected_rows = []
        for row in raw_rows:
            raw_temp = round(_to_float(row.get("raw_temp"), 0.0), 1)
            corrected_rows.append(
                {
                    **row,
                    "target_time": str(row.get("target_time") or f"{row.get('date')} 12:00:00"),
                    "corrected_temp": raw_temp,
                    "predicted_bias": 0.0,
                    "delta": 0.0,
                    "strategy_used": "raw",
                    "confidence_score": 0.12,
                    "support_sample_count": 0,
                    "model_enabled": False,
                    "fallback_reason": "model_not_trained",
                    "confidence": 0.12,
                }
            )
        return {
            "model_enabled": False,
            "model_version": None,
            "mode": "overall_bias",
            "rows": corrected_rows,
            "metrics": {
                "mode": "overall_bias",
                "selected_strategy": "overall_bias",
                "enabled": False,
                "sample_count": 0,
                "evaluation_mode": "not_trained",
                "overall": {"sample_count": 0, "raw_mae": 0.0, "corrected_mae": 0.0, "raw_rmse": 0.0, "corrected_rmse": 0.0, "raw_bias": 0.0, "corrected_bias": 0.0, "improvement_pct": 0.0},
                "by_horizon": [],
                "by_city": [],
                "strategyRanking": [],
                "mae_before": 0.0,
                "mae_after": 0.0,
                "rmse_before": 0.0,
                "rmse_after": 0.0,
                "mae_improvement": 0.0,
                "improvement_rate": 0.0,
                "fallback_reason": "model_not_trained",
            },
        }

    corrected_rows: list[dict[str, Any]] = []
    runtime_records = (
        _build_runtime_frame(raw_rows, artifact).to_dict("records")
        if pd is not None
        else [
            {
                "city": row.get("city"),
                "date": row.get("date"),
                "target_time": row.get("target_time") or f"{row.get('date')} 12:00:00",
                "forecast_issue_time": row.get("forecast_issue_time"),
                "forecast_horizon_hours": safe_int(row.get("forecast_horizon_hours"), safe_int(row.get("horizon_days"), 1) * 24),
                "horizon_bucket": horizon_bucket(safe_int(row.get("forecast_horizon_hours"), safe_int(row.get("horizon_days"), 1) * 24)),
                "raw_temp": row.get("raw_temp"),
                "forecast_temp": row.get("raw_temp"),
                "forecast_humidity": row.get("humidity"),
                "forecast_wind_speed": row.get("wind_scale"),
                "forecast_aqi": row.get("aqi"),
                "forecast_weather_type": normalize_weather_type(str(row.get("weather") or "")),
                "forecast_weather_text": row.get("weather"),
                "forecast_precip_prob": row.get("pop"),
                "warning_flag": row.get("warning_flag"),
            }
            for row in raw_rows
        ]
    )
    for index, frame_row in enumerate(runtime_records):
        base_row = raw_rows[index]
        result = predict_with_fallback(frame_row, artifact)
        corrected_rows.append(
            {
                **base_row,
                "target_time": str(frame_row.get("target_time")),
                "raw_temp": result["raw_temp"],
                "corrected_temp": result["corrected_temp"],
                "predicted_bias": result["predicted_bias"],
                "delta": round(result["corrected_temp"] - result["raw_temp"], 1),
                "strategy_used": result["strategy_used"],
                "confidence_score": result["confidence_score"],
                "support_sample_count": result["support_sample_count"],
                "model_enabled": result["model_enabled"],
                "fallback_reason": result["fallback_reason"],
                "confidence": result["confidence_score"],
            }
        )

    metrics = artifact.get("metrics") or {}
    return {
        "model_enabled": bool(artifact.get("model_enabled")),
        "model_version": artifact.get("model_version"),
        "mode": artifact.get("strategy_selected") or metrics.get("selected_strategy") or "overall_bias",
        "rows": corrected_rows,
        "metrics": metrics,
    }


def fallback_corrected_rows(city: str, daily: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    current_year = datetime.now().year
    issue_time = datetime.now().replace(hour=8, minute=0, second=0, microsecond=0)
    for index, day in enumerate(daily[:7], start=1):
        date_label = str(day.get("date") or "").strip()
        try:
            date_value = datetime.strptime(f"{current_year}-{date_label}", "%Y-%m-%d")
        except ValueError:
            date_value = datetime.now() + timedelta(days=index)
        raw_temp = round((_to_float(day.get("tempMax"), 0.0) + _to_float(day.get("tempMin"), 0.0)) / 2.0, 1)
        target_time = date_value.replace(hour=12, minute=0, second=0, microsecond=0)
        rows.append(
            {
                "city": city,
                "date": date_value.strftime("%Y-%m-%d"),
                "target_time": target_time.strftime("%Y-%m-%d %H:%M:%S"),
                "forecast_issue_time": issue_time.strftime("%Y-%m-%d %H:%M:%S"),
                "horizon_days": index,
                "forecast_horizon_hours": index * 24,
                "month": date_value.month,
                "weather": str(day.get("textDay") or ""),
                "raw_temp": raw_temp,
                "forecast_temp": raw_temp,
                "pop": _to_float(day.get("pop"), 0.0),
                "humidity": _to_float(day.get("humidity"), 0.0),
                "wind_scale": _to_float(day.get("windScaleDay", day.get("windScaleNight")), 0.0),
                "weather_type": normalize_weather_type(str(day.get("textDay") or "")),
            }
        )
    return rows
