from __future__ import annotations

import os
import threading
from datetime import datetime
from typing import Any

try:
    from apscheduler.schedulers.background import BackgroundScheduler
except ImportError:  # pragma: no cover - optional dependency
    BackgroundScheduler = None

from backend.services.model_registry import latest_job_runs, models_status_snapshot, record_job_run

_SCHEDULER = None
_LOCK = threading.Lock()


def _safe_job_wrapper(db_path: str, job_name: str, handler, *, triggered_by: str = "scheduler") -> dict[str, Any]:
    started_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    try:
        details = handler()
        finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        record_job_run(
            db_path,
            job_name=job_name,
            status="success",
            details=details if isinstance(details, dict) else {"result": str(details)},
            triggered_by=triggered_by,
            started_at=started_at,
            finished_at=finished_at,
        )
        return {"job_name": job_name, "status": "success", "details": details or {}}
    except Exception as error:  # pragma: no cover - runtime protection
        finished_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        record_job_run(
            db_path,
            job_name=job_name,
            status="failed",
            details={},
            error_message=str(error),
            triggered_by=triggered_by,
            started_at=started_at,
            finished_at=finished_at,
        )
        return {"job_name": job_name, "status": "failed", "error": str(error)}


def _alert_refresh_handler(db_path: str):
    from crawler.weather_alert_spider import refresh_weather_alerts

    return refresh_weather_alerts(db_path)


def _weather_collect_handler():
    from backend.server import _collect_major_weather_snapshots

    return _collect_major_weather_snapshots(triggered_by="scheduler")


def _forecast_train_handler(db_path: str, base_dir: str):
    from backend.ml.forecast_bias_model import train_forecast_bias_model

    result = train_forecast_bias_model(db_path, base_dir)
    return {
        "model_name": result["model_name"],
        "model_version": result["model_version"],
        "sample_count": result["sample_count"],
    }


def _personalized_train_handler(db_path: str, base_dir: str):
    from backend.ml.personalized_score_model import load_personal_samples, train_personalized_score_model
    import sqlite3

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = conn.execute(
        """
        SELECT DISTINCT u.email
        FROM user_feedback uf
        JOIN users u ON u.id = uf.user_id
        ORDER BY uf.id DESC
        LIMIT 8
        """
    ).fetchall()
    conn.close()
    trained = []
    for row in rows:
        email = str(row["email"] or "").strip().lower()
        if len(load_personal_samples(db_path, email)) < 4:
            continue
        result = train_personalized_score_model(db_path, base_dir, email)
        trained.append(
            {
                "email": email,
                "model_version": result["model_version"],
                "sample_count": result["sample_count"],
            }
        )
    return {"trained_users": trained, "count": len(trained)}


def bootstrap_scheduler(db_path: str, base_dir: str) -> dict[str, Any]:
    global _SCHEDULER
    with _LOCK:
        if BackgroundScheduler is None:
            return {"available": False, "running": False, "reason": "apscheduler_not_installed"}
        if _SCHEDULER is not None:
            return scheduler_snapshot(db_path)

        scheduler = BackgroundScheduler(timezone=os.getenv("APP_TIMEZONE", "Asia/Shanghai"))
        scheduler.add_job(
            lambda: _safe_job_wrapper(db_path, "collect_weather_warehouse", _weather_collect_handler),
            "interval",
            hours=2,
            id="collect_weather_warehouse",
            replace_existing=True,
        )
        scheduler.add_job(
            lambda: _safe_job_wrapper(db_path, "crawl_weather_alerts", lambda: _alert_refresh_handler(db_path)),
            "interval",
            hours=3,
            id="crawl_weather_alerts",
            replace_existing=True,
        )
        scheduler.add_job(
            lambda: _safe_job_wrapper(db_path, "train_forecast_bias", lambda: _forecast_train_handler(db_path, base_dir)),
            "interval",
            hours=6,
            id="train_forecast_bias",
            replace_existing=True,
        )
        scheduler.add_job(
            lambda: _safe_job_wrapper(db_path, "train_personalized_models", lambda: _personalized_train_handler(db_path, base_dir)),
            "interval",
            hours=12,
            id="train_personalized_models",
            replace_existing=True,
        )
        scheduler.start()
        _SCHEDULER = scheduler
    return scheduler_snapshot(db_path)


def scheduler_snapshot(db_path: str) -> dict[str, Any]:
    if BackgroundScheduler is None:
        return {
            "available": False,
            "running": False,
            "jobs": [],
            "latestRuns": latest_job_runs(db_path),
        }
    jobs = []
    if _SCHEDULER is not None:
        jobs = [
            {
                "id": job.id,
                "nextRunTime": job.next_run_time.strftime("%Y-%m-%d %H:%M:%S") if job.next_run_time else None,
                "trigger": str(job.trigger),
            }
            for job in _SCHEDULER.get_jobs()
        ]
    return {
        "available": True,
        "running": bool(_SCHEDULER and _SCHEDULER.running),
        "jobs": jobs,
        "latestRuns": latest_job_runs(db_path),
        "models": models_status_snapshot(db_path),
    }
