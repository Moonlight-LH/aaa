from __future__ import annotations

import math
from typing import Any

try:
    import pandas as pd
except ImportError:
    pd = None

from backend.ml.forecast_bias_features import horizon_bucket, safe_float


def mae(actual: list[float], predicted: list[float]) -> float:
    if not actual:
        return 0.0
    return round(sum(abs(a - b) for a, b in zip(actual, predicted)) / len(actual), 4)


def rmse(actual: list[float], predicted: list[float]) -> float:
    if not actual:
        return 0.0
    return round(math.sqrt(sum((a - b) ** 2 for a, b in zip(actual, predicted)) / len(actual)), 4)


def bias(actual: list[float], predicted: list[float]) -> float:
    if not actual:
        return 0.0
    return round(sum((p - a) for a, p in zip(actual, predicted)) / len(actual), 4)


def improvement_pct(raw_value: float, corrected_value: float) -> float:
    if not raw_value:
        return 0.0
    return round((raw_value - corrected_value) / raw_value * 100.0, 2)


def evaluate_metric_bucket(actual: list[float], raw: list[float], corrected: list[float]) -> dict[str, float]:
    raw_mae = mae(actual, raw)
    corrected_mae = mae(actual, corrected)
    raw_rmse = rmse(actual, raw)
    corrected_rmse = rmse(actual, corrected)
    raw_bias = bias(actual, raw)
    corrected_bias = bias(actual, corrected)
    return {
        "sample_count": len(actual),
        "raw_mae": raw_mae,
        "corrected_mae": corrected_mae,
        "raw_rmse": raw_rmse,
        "corrected_rmse": corrected_rmse,
        "raw_bias": raw_bias,
        "corrected_bias": corrected_bias,
        "improvement_pct": improvement_pct(raw_mae, corrected_mae),
    }


def evaluate_by_horizon(frame, *, raw_col: str = "raw_prediction", corrected_col: str = "corrected_prediction") -> list[dict[str, Any]]:
    if pd is None or frame is None or len(frame) == 0:
        return []
    work = frame.copy()
    work["horizon_bucket"] = work["forecast_horizon_hours"].apply(horizon_bucket)
    output: list[dict[str, Any]] = []
    for bucket in ("0-24h", "24-48h", "48-72h", "72h+"):
        subset = work[work["horizon_bucket"] == bucket]
        if subset.empty:
            output.append(
                {
                    "bucket": bucket,
                    "sample_count": 0,
                    "raw_mae": 0.0,
                    "corrected_mae": 0.0,
                    "improvement_pct": 0.0,
                }
            )
            continue
        metrics = evaluate_metric_bucket(
            subset["actual_temp"].astype(float).tolist(),
            subset[raw_col].astype(float).tolist(),
            subset[corrected_col].astype(float).tolist(),
        )
        output.append(
            {
                "bucket": bucket,
                "sample_count": metrics["sample_count"],
                "raw_mae": metrics["raw_mae"],
                "corrected_mae": metrics["corrected_mae"],
                "improvement_pct": metrics["improvement_pct"],
            }
        )
    return output


def evaluate_by_city(
    frame,
    *,
    raw_col: str = "raw_prediction",
    corrected_col: str = "corrected_prediction",
    min_samples: int = 4,
    limit: int = 8,
) -> list[dict[str, Any]]:
    if pd is None or frame is None or len(frame) == 0:
        return []
    city_counts = frame["city"].value_counts()
    selected_cities = city_counts[city_counts >= min_samples].head(limit).index.tolist()
    rows: list[dict[str, Any]] = []
    for city in selected_cities:
        subset = frame[frame["city"] == city]
        metrics = evaluate_metric_bucket(
            subset["actual_temp"].astype(float).tolist(),
            subset[raw_col].astype(float).tolist(),
            subset[corrected_col].astype(float).tolist(),
        )
        rows.append(
            {
                "city": city,
                "sample_count": metrics["sample_count"],
                "raw_mae": metrics["raw_mae"],
                "corrected_mae": metrics["corrected_mae"],
                "improvement_pct": metrics["improvement_pct"],
            }
        )
    return rows


def evaluate_forecast_bias_model(
    frame,
    *,
    raw_col: str = "raw_prediction",
    corrected_col: str = "corrected_prediction",
) -> dict[str, Any]:
    if pd is None or frame is None or len(frame) == 0:
        return {
            "overall": {
                "sample_count": 0,
                "raw_mae": 0.0,
                "corrected_mae": 0.0,
                "raw_rmse": 0.0,
                "corrected_rmse": 0.0,
                "raw_bias": 0.0,
                "corrected_bias": 0.0,
                "improvement_pct": 0.0,
            },
            "by_horizon": [],
            "by_city": [],
        }

    actual = frame["actual_temp"].astype(float).tolist()
    raw = frame[raw_col].astype(float).tolist()
    corrected = frame[corrected_col].astype(float).tolist()
    return {
        "overall": evaluate_metric_bucket(actual, raw, corrected),
        "by_horizon": evaluate_by_horizon(frame, raw_col=raw_col, corrected_col=corrected_col),
        "by_city": evaluate_by_city(frame, raw_col=raw_col, corrected_col=corrected_col),
    }


def build_strategy_ranking(strategy_metrics: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for mode, metrics in strategy_metrics.items():
        overall = metrics.get("overall") or {}
        rows.append(
            {
                "mode": mode,
                "mae": round(safe_float(overall.get("corrected_mae"), 0.0) or 0.0, 4),
                "rmse": round(safe_float(overall.get("corrected_rmse"), 0.0) or 0.0, 4),
                "improvement_pct": round(safe_float(overall.get("improvement_pct"), 0.0) or 0.0, 2),
                "sample_count": int(safe_float(overall.get("sample_count"), 0.0) or 0.0),
            }
        )
    rows.sort(key=lambda item: (item["mae"], 1 if item["mode"] == "raw" else 0, item["mode"]))
    return rows
