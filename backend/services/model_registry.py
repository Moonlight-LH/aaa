from __future__ import annotations

import json
import os
import pickle
import sqlite3
from datetime import datetime
from typing import Any

try:
    import joblib
except ImportError:
    joblib = None


def ensure_artifact_dir(base_dir: str) -> str:
    path = os.path.join(base_dir, "artifacts")
    os.makedirs(path, exist_ok=True)
    return path


def ensure_model_artifact_dir(base_dir: str) -> str:
    path = os.path.join(base_dir, "backend", "model_artifacts")
    os.makedirs(path, exist_ok=True)
    return path


def save_json_artifact(base_dir: str, folder: str, filename: str, payload: dict[str, Any]) -> str:
    artifact_root = ensure_artifact_dir(base_dir)
    target_dir = os.path.join(artifact_root, folder)
    os.makedirs(target_dir, exist_ok=True)
    artifact_path = os.path.join(target_dir, filename)
    with open(artifact_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    return artifact_path


def load_json_artifact(artifact_path: str | None) -> dict[str, Any] | None:
    if not artifact_path or not os.path.exists(artifact_path):
        return None
    try:
        with open(artifact_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError, TypeError):
        return None


def save_joblib_artifact(base_dir: str, folder: str, filename: str, payload: Any) -> str:
    target_root = ensure_model_artifact_dir(base_dir)
    target_dir = os.path.join(target_root, folder)
    os.makedirs(target_dir, exist_ok=True)
    artifact_path = os.path.join(target_dir, filename)
    if joblib is not None:
        joblib.dump(payload, artifact_path)
    else:
        with open(artifact_path, "wb") as f:
            pickle.dump(payload, f)
    return artifact_path


def load_joblib_artifact(artifact_path: str | None) -> Any | None:
    if not artifact_path or not os.path.exists(artifact_path):
        return None
    try:
        if joblib is not None:
            return joblib.load(artifact_path)
        with open(artifact_path, "rb") as f:
            return pickle.load(f)
    except (OSError, ValueError, TypeError, pickle.PickleError):
        if joblib is None:
            return None
        try:
            with open(artifact_path, "rb") as f:
                return pickle.load(f)
        except (OSError, ValueError, TypeError, pickle.PickleError):
            return None


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table_name})").fetchall()
    return {str(row["name"]) for row in rows}


def next_model_version(
    db_path: str,
    model_name: str,
    *,
    target_name: str | None = None,
    user_email: str | None = None,
) -> int:
    sql = """
        SELECT model_version
        FROM model_training_runs
        WHERE model_name = ?
    """
    params: list[Any] = [model_name]
    if target_name:
        sql += " AND target_name = ?"
        params.append(target_name)
    if user_email:
        sql += " AND user_email = ?"
        params.append(user_email)
    sql += " ORDER BY id DESC LIMIT 1"
    with _connect(db_path) as conn:
        row = conn.execute(sql, params).fetchone()
    if not row:
        return 1
    try:
        return int(row["model_version"]) + 1
    except (TypeError, ValueError):
        return 1


def record_training_run(
    db_path: str,
    *,
    model_name: str,
    model_version: int,
    target_name: str,
    sample_count: int,
    metrics: dict[str, Any],
    artifact_path: str,
    user_email: str | None = None,
    status: str = "success",
    train_start_time: str | None = None,
    train_end_time: str | None = None,
    feature_schema: dict[str, Any] | list[Any] | None = None,
    error_message: str = "",
    created_at: str | None = None,
) -> dict[str, Any]:
    timestamp = created_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    start_time = train_start_time or timestamp
    end_time = train_end_time or timestamp
    email = (user_email or "").strip().lower()
    metrics_json = json.dumps(metrics, ensure_ascii=False)
    feature_schema_json = json.dumps(feature_schema or {}, ensure_ascii=False)

    with _connect(db_path) as conn:
        columns = _table_columns(conn, "model_training_runs")
        values: dict[str, Any] = {
            "model_name": model_name,
            "model_version": model_version,
            "target_name": target_name,
            "sample_count": sample_count,
            "metrics_json": metrics_json,
            "artifact_path": artifact_path,
            "user_email": email,
            "status": status,
            "trained_at": end_time,
            "train_start_time": start_time,
            "train_end_time": end_time,
            "feature_schema_json": feature_schema_json,
            "error_message": error_message,
            "created_at": timestamp,
        }
        filtered = {key: value for key, value in values.items() if key in columns}
        sql = f"""
            INSERT INTO model_training_runs ({", ".join(filtered.keys())})
            VALUES ({", ".join("?" for _ in filtered)})
        """
        conn.execute(sql, list(filtered.values()))

    return {
        "model_name": model_name,
        "model_version": model_version,
        "target_name": target_name,
        "sample_count": sample_count,
        "metrics": metrics,
        "artifact_path": artifact_path,
        "user_email": email,
        "status": status,
        "trained_at": end_time,
        "train_start_time": start_time,
        "train_end_time": end_time,
        "feature_schema": feature_schema or {},
        "error_message": error_message,
        "created_at": timestamp,
    }


def _decode_run(item: dict[str, Any]) -> dict[str, Any]:
    try:
        item["metrics"] = json.loads(str(item.pop("metrics_json") or "{}"))
    except (TypeError, ValueError):
        item["metrics"] = {}
    try:
        item["feature_schema"] = json.loads(str(item.pop("feature_schema_json") or "{}"))
    except (TypeError, ValueError):
        item["feature_schema"] = {}
    return item


def latest_training_run(
    db_path: str,
    *,
    model_name: str,
    target_name: str | None = None,
    user_email: str | None = None,
) -> dict[str, Any] | None:
    with _connect(db_path) as conn:
        columns = _table_columns(conn, "model_training_runs")
        selected_columns = [
            column
            for column in (
                "id",
                "model_name",
                "model_version",
                "target_name",
                "sample_count",
                "metrics_json",
                "feature_schema_json",
                "artifact_path",
                "user_email",
                "status",
                "trained_at",
                "train_start_time",
                "train_end_time",
                "error_message",
                "created_at",
            )
            if column in columns
        ]
        sql = f"""
            SELECT {", ".join(selected_columns)}
            FROM model_training_runs
            WHERE model_name = ?
        """
        params: list[Any] = [model_name]
        if target_name:
            sql += " AND target_name = ?"
            params.append(target_name)
        if user_email is not None and "user_email" in columns:
            sql += " AND user_email = ?"
            params.append(user_email.strip().lower())
        order_column = "created_at" if "created_at" in columns else "id"
        sql += f" ORDER BY {order_column} DESC LIMIT 1"
        row = conn.execute(sql, params).fetchone()
    if not row:
        return None
    return _decode_run(dict(row))


def list_latest_training_runs(db_path: str) -> list[dict[str, Any]]:
    with _connect(db_path) as conn:
        columns = _table_columns(conn, "model_training_runs")
        selected_columns = [
            column
            for column in (
                "id",
                "model_name",
                "model_version",
                "target_name",
                "sample_count",
                "metrics_json",
                "feature_schema_json",
                "artifact_path",
                "user_email",
                "status",
                "trained_at",
                "train_start_time",
                "train_end_time",
                "error_message",
                "created_at",
            )
            if column in columns
        ]
        order_column = "created_at" if "created_at" in columns else "id"
        rows = conn.execute(
            f"""
            SELECT {", ".join(selected_columns)}
            FROM model_training_runs
            ORDER BY {order_column} DESC
            """
        ).fetchall()

    seen: set[tuple[str, str, str]] = set()
    runs: list[dict[str, Any]] = []
    for row in rows:
        item = _decode_run(dict(row))
        key = (
            str(item.get("model_name") or ""),
            str(item.get("target_name") or ""),
            str(item.get("user_email") or ""),
        )
        if key in seen:
            continue
        seen.add(key)
        runs.append(item)
    return runs


def record_job_run(
    db_path: str,
    *,
    job_name: str,
    status: str,
    details: dict[str, Any] | None = None,
    error_message: str = "",
    triggered_by: str = "manual",
    started_at: str | None = None,
    finished_at: str | None = None,
) -> dict[str, Any]:
    start = started_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    finish = finished_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    payload = json.dumps(details or {}, ensure_ascii=False)
    with _connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO job_run_logs (
                job_name, status, details_json, error_message,
                triggered_by, started_at, finished_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (job_name, status, payload, error_message, triggered_by, start, finish),
        )
    return {
        "job_name": job_name,
        "status": status,
        "details": details or {},
        "error_message": error_message,
        "triggered_by": triggered_by,
        "started_at": start,
        "finished_at": finish,
    }


def latest_job_runs(db_path: str) -> list[dict[str, Any]]:
    sql = """
        SELECT id, job_name, status, details_json, error_message, triggered_by, started_at, finished_at
        FROM job_run_logs
        ORDER BY id DESC
    """
    seen: set[str] = set()
    runs: list[dict[str, Any]] = []
    with _connect(db_path) as conn:
        rows = conn.execute(sql).fetchall()
    for row in rows:
        item = dict(row)
        job_name = str(item.get("job_name") or "")
        if job_name in seen:
            continue
        seen.add(job_name)
        try:
            item["details"] = json.loads(str(item.pop("details_json") or "{}"))
        except (TypeError, ValueError):
            item["details"] = {}
        runs.append(item)
    return runs


def models_status_snapshot(db_path: str) -> dict[str, Any]:
    runs = list_latest_training_runs(db_path)
    return {
        "count": len(runs),
        "models": runs,
    }
