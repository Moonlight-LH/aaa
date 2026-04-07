from __future__ import annotations

from copy import deepcopy
from typing import Any

TOKEN_RAIN = "雨"
TOKEN_SNOW = "雪"
TOKEN_THUNDER = "雷"
TOKEN_FOG = "雾"
TOKEN_HAZE = "霾"

SCORING_DEFAULTS: dict[str, Any] = {
    "sceneWeights": {
        "sport": 1.0,
        "carWash": 1.0,
        "dressing": 1.0,
        "fishing": 1.0,
    },
    "sensitivity": {
        "rain": 1.0,
        "heat": 1.0,
        "cold": 1.0,
        "wind": 1.0,
        "humidity": 1.0,
    },
    "comfortTemp": {"min": 18, "max": 26},
    "version": 4,
}

SCENE_META: dict[str, dict[str, Any]] = {
    "sport": {"name": "户外运动", "icon": "🏃", "color": "#1f9d72"},
    "carWash": {"name": "洗车指数", "icon": "🚗", "color": "#3f7bf6"},
    "dressing": {"name": "穿衣舒适度", "icon": "🧥", "color": "#ef7d2d"},
    "fishing": {"name": "垂钓指数", "icon": "🎣", "color": "#7e53df"},
    "commute": {"name": "通勤出行", "icon": "🚌", "color": "#0ea5a3"},
    "drying": {"name": "晾晒指数", "icon": "🧺", "color": "#f59e0b"},
}

SCENE_FACTOR_WEIGHTS: dict[str, dict[str, float]] = {
    "sport": {"temperature": 25, "humidity": 8, "wind": 18, "aqi": 14, "precipitation": 22, "alerts": 11},
    "carWash": {"temperature": 6, "humidity": 8, "wind": 12, "aqi": 4, "precipitation": 48, "alerts": 10},
    "dressing": {"temperature": 32, "humidity": 14, "wind": 12, "aqi": 4, "precipitation": 8, "alerts": 10},
    "fishing": {"temperature": 16, "humidity": 8, "wind": 26, "aqi": 8, "precipitation": 22, "alerts": 12},
    "commute": {"temperature": 18, "humidity": 8, "wind": 12, "aqi": 12, "precipitation": 22, "alerts": 12},
    "drying": {"temperature": 10, "humidity": 22, "wind": 8, "aqi": 4, "precipitation": 36, "alerts": 10},
}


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


def _clamp_float(value: float, low: float, high: float) -> float:
    return max(low, min(high, float(value)))


def default_scoring_preferences() -> dict[str, Any]:
    return deepcopy(SCORING_DEFAULTS)


def scoring_model_version() -> int:
    return int(SCORING_DEFAULTS["version"])


def sanitize_scoring_preferences(raw: Any) -> dict[str, Any]:
    prefs = default_scoring_preferences()
    if not isinstance(raw, dict):
        return prefs

    scene_weights = raw.get("sceneWeights")
    if isinstance(scene_weights, dict):
        for key in prefs["sceneWeights"]:
            prefs["sceneWeights"][key] = _clamp_float(
                scene_weights.get(key, prefs["sceneWeights"][key]),
                0.4,
                2.5,
            )

    sensitivity = raw.get("sensitivity")
    if isinstance(sensitivity, dict):
        for key in prefs["sensitivity"]:
            prefs["sensitivity"][key] = _clamp_float(
                sensitivity.get(key, prefs["sensitivity"][key]),
                0.5,
                2.0,
            )

    comfort_temp = raw.get("comfortTemp")
    if isinstance(comfort_temp, dict):
        temp_min = _safe_int(comfort_temp.get("min"), prefs["comfortTemp"]["min"])
        temp_max = _safe_int(comfort_temp.get("max"), prefs["comfortTemp"]["max"])
        temp_min = int(_clamp_float(temp_min, -5, 30))
        temp_max = int(_clamp_float(temp_max, 10, 40))
        if temp_max < temp_min + 3:
            temp_max = min(40, temp_min + 3)
        prefs["comfortTemp"] = {"min": temp_min, "max": temp_max}

    prefs["version"] = SCORING_DEFAULTS["version"]
    return prefs


def feedback_adjustment_profile(feedback_summary: dict[str, int] | None) -> dict[str, Any]:
    counts = feedback_summary or {}
    hot_votes = int(counts.get("穿衣偏厚", 0)) + int(counts.get("太热", 0))
    cold_votes = int(counts.get("穿衣偏薄", 0)) + int(counts.get("太冷", 0))
    inaccurate_votes = int(counts.get("不准确", 0))
    accurate_votes = int(counts.get("推荐准确", 0))

    comfort_shift = cold_votes - hot_votes
    comfort_shift = int(max(-3, min(3, comfort_shift)))

    heat_boost = round(min(0.28, hot_votes * 0.06 + inaccurate_votes * 0.02), 3)
    cold_boost = round(min(0.28, cold_votes * 0.06 + inaccurate_votes * 0.02), 3)
    dressing_bias = round(max(-0.18, min(0.18, (accurate_votes - inaccurate_votes) * 0.03)), 3)

    notes: list[str] = []
    if comfort_shift < 0:
        notes.append(f"近期反馈偏热，舒适温区下调 {abs(comfort_shift)}℃")
    elif comfort_shift > 0:
        notes.append(f"近期反馈偏冷，舒适温区上调 {comfort_shift}℃")
    if heat_boost:
        notes.append(f"高温惩罚增强 {round(heat_boost * 100)}%")
    if cold_boost:
        notes.append(f"低温惩罚增强 {round(cold_boost * 100)}%")
    if dressing_bias > 0:
        notes.append("近期反馈整体较准确，保留当前穿衣建议强度")
    elif dressing_bias < 0:
        notes.append("近期反馈波动较大，降低穿衣建议自信度")

    return {
        "comfort_shift": comfort_shift,
        "heat_boost": heat_boost,
        "cold_boost": cold_boost,
        "dressing_bias": dressing_bias,
        "notes": notes,
        "counts": {key: int(value) for key, value in counts.items()},
    }


def _effective_preferences(
    preferences: dict[str, Any] | None,
    feedback_profile: dict[str, Any] | None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    prefs = sanitize_scoring_preferences(preferences)
    adjustments: list[dict[str, Any]] = []
    profile = feedback_profile or {}

    shift = int(profile.get("comfort_shift", 0) or 0)
    if shift:
        old_min = prefs["comfortTemp"]["min"]
        old_max = prefs["comfortTemp"]["max"]
        prefs["comfortTemp"]["min"] = int(_clamp_float(old_min + shift, -5, 30))
        prefs["comfortTemp"]["max"] = int(_clamp_float(old_max + shift, 10, 40))
        if prefs["comfortTemp"]["max"] < prefs["comfortTemp"]["min"] + 3:
            prefs["comfortTemp"]["max"] = min(40, prefs["comfortTemp"]["min"] + 3)
        adjustments.append(
            {
                "source": "feedback",
                "factor": "comfort_temp",
                "effect": shift,
                "label": f"舒适温区调整为 {prefs['comfortTemp']['min']}~{prefs['comfortTemp']['max']}℃",
            }
        )

    if profile.get("heat_boost"):
        prefs["sensitivity"]["heat"] = _clamp_float(
            prefs["sensitivity"]["heat"] * (1 + _safe_float(profile["heat_boost"])),
            0.5,
            2.0,
        )
        adjustments.append(
            {
                "source": "feedback",
                "factor": "heat",
                "effect": round(_safe_float(profile["heat_boost"]), 3),
                "label": f"高温敏感度提升到 {prefs['sensitivity']['heat']:.2f}",
            }
        )

    if profile.get("cold_boost"):
        prefs["sensitivity"]["cold"] = _clamp_float(
            prefs["sensitivity"]["cold"] * (1 + _safe_float(profile["cold_boost"])),
            0.5,
            2.0,
        )
        adjustments.append(
            {
                "source": "feedback",
                "factor": "cold",
                "effect": round(_safe_float(profile["cold_boost"]), 3),
                "label": f"低温敏感度提升到 {prefs['sensitivity']['cold']:.2f}",
            }
        )

    for key, value in prefs["sceneWeights"].items():
        if abs(value - 1.0) >= 0.15:
            adjustments.append(
                {
                    "source": "manual",
                    "factor": key,
                    "effect": round(value - 1.0, 2),
                    "label": f"{SCENE_META.get(key, {}).get('name', key)}权重设置为 {value:.1f}",
                }
            )

    return prefs, adjustments


def _precip_risk(weather_text: str, pop: int = 0) -> float:
    severe = ("大暴雨", "暴雨", "雷暴", "冰雹")
    heavy = ("大雨", "雪暴", "雷阵雨", "暴雪")
    moderate = ("中雨", "中雪")
    light = ("小雨", "阵雨", "小雪", "雨夹雪")
    if any(token in weather_text for token in severe):
        return 1.0
    if any(token in weather_text for token in heavy):
        return 0.85
    if any(token in weather_text for token in moderate):
        return 0.65
    if any(token in weather_text for token in light):
        return 0.45
    if TOKEN_RAIN in weather_text or TOKEN_SNOW in weather_text or TOKEN_THUNDER in weather_text:
        return 0.35
    return _clamp_float(pop / 100.0, 0.0, 1.0)


def _aqi_risk(aqi: int) -> float:
    if aqi <= 50:
        return 0.0
    return _clamp_float((aqi - 50) / 120.0, 0.0, 1.0)


def _visibility_risk(weather_text: str) -> float:
    if TOKEN_FOG in weather_text:
        return 0.75
    if TOKEN_HAZE in weather_text:
        return 0.55
    return 0.0


def _alert_risk(alerts: list[dict[str, Any]] | None) -> float:
    if not alerts:
        return 0.0
    mapping = {"warning": 0.9, "watch": 0.55, "info": 0.15}
    return max(mapping.get(str(item.get("level", "info")), 0.25) for item in alerts)


def _score_grade(score: int) -> str:
    if score >= 90:
        return "A+"
    if score >= 82:
        return "A"
    if score >= 72:
        return "B"
    if score >= 60:
        return "C"
    return "D"


def _score_label(score: int) -> str:
    if score >= 85:
        return "极佳"
    if score >= 70:
        return "良好"
    if score >= 55:
        return "一般"
    return "谨慎"


def _temperature_risks(temp: int, comfort_min: int, comfort_max: int) -> tuple[float, float, float]:
    heat_risk = _clamp_float((temp - comfort_max) / 12.0, 0.0, 1.0)
    cold_risk = _clamp_float((comfort_min - temp) / 12.0, 0.0, 1.0)
    return max(heat_risk, cold_risk), heat_risk, cold_risk


def _factor_summary_name(factor: str) -> str:
    mapping = {
        "temperature": "温度",
        "humidity": "湿度",
        "wind": "风速",
        "aqi": "AQI",
        "precipitation": "降雨/降雪",
        "alerts": "预警",
        "user_preference": "用户偏好修正",
    }
    return mapping.get(factor, factor)


def _factor_reason(factor: str, penalty: float, metrics: dict[str, Any]) -> str | None:
    if penalty < 4:
        return None
    if factor == "temperature":
        return f"当前温度 {metrics['temp']}℃ 偏离舒适区，带来 {round(penalty, 1)} 分扣减"
    if factor == "humidity":
        return f"当前湿度 {metrics['humidity']}% 增加体感负担，带来 {round(penalty, 1)} 分扣减"
    if factor == "wind":
        return f"风力 {metrics['wind_scale']} 级影响场景稳定性，带来 {round(penalty, 1)} 分扣减"
    if factor == "aqi":
        return f"AQI {metrics['aqi']} 对户外体验有影响，带来 {round(penalty, 1)} 分扣减"
    if factor == "precipitation":
        return f"降雨/降雪风险较高，带来 {round(penalty, 1)} 分扣减"
    if factor == "alerts":
        return f"天气预警提高了整体风险，带来 {round(penalty, 1)} 分扣减"
    return None


def _generate_scene_summary(
    scene_name: str,
    score: int,
    major_factors: list[dict[str, Any]],
    user_adjustments: list[dict[str, Any]],
) -> str:
    if not major_factors:
        return f"{scene_name}评分为 {score} 分，当前天气较稳定，适合按计划安排。"
    top_names = "、".join(item["label"] for item in major_factors[:2])
    adjustment_text = ""
    if user_adjustments:
        adjustment_text = f" 已结合你的个性化偏好：{user_adjustments[0]['label']}。"
    return f"由于 {top_names} 影响，{scene_name}当前评分为 {score} 分。{adjustment_text}"


def _scene_bias(scene_key: str, weights: dict[str, float]) -> float:
    if scene_key not in weights:
        return 0.0
    return round((float(weights[scene_key]) - 1.0) * 8.0, 2)


def _evaluate_scene(
    scene_key: str,
    now_data: dict[str, Any],
    daily: list[dict[str, Any]],
    preferences: dict[str, Any],
    *,
    aqi: int,
    alerts: list[dict[str, Any]] | None,
    feedback_profile: dict[str, Any] | None,
    hourly_pop: int | None = None,
) -> dict[str, Any]:
    effective_prefs, preference_adjustments = _effective_preferences(preferences, feedback_profile)
    scene_name = SCENE_META[scene_key]["name"]
    weather_text = str(now_data.get("text", ""))
    temp = _safe_int(now_data.get("temp"))
    humidity = _safe_int(now_data.get("humidity"))
    wind_scale = _safe_int(now_data.get("windScale"))
    pop = (
        _safe_int(hourly_pop, 0)
        if hourly_pop is not None
        else _safe_int(daily[0].get("pop"), 0) if daily else 0
    )

    comfort_min = int(effective_prefs["comfortTemp"]["min"])
    comfort_max = int(effective_prefs["comfortTemp"]["max"])
    temp_risk, heat_risk, cold_risk = _temperature_risks(temp, comfort_min, comfort_max)
    temp_sensitivity = (
        effective_prefs["sensitivity"]["heat"]
        if heat_risk >= cold_risk
        else effective_prefs["sensitivity"]["cold"]
    )
    humidity_risk = _clamp_float(abs(humidity - 58) / 45.0, 0.0, 1.0)
    wind_risk = _clamp_float((wind_scale - 2.0) / 6.0, 0.0, 1.0)
    precipitation_risk = _precip_risk(weather_text, pop)
    aqi_risk = _aqi_risk(aqi)
    visibility_risk = _visibility_risk(weather_text)
    alerts_risk = _alert_risk(alerts)

    factor_risks = {
        "temperature": min(1.0, temp_risk + visibility_risk * 0.1),
        "humidity": humidity_risk,
        "wind": wind_risk,
        "aqi": aqi_risk,
        "precipitation": precipitation_risk,
        "alerts": alerts_risk,
    }
    factor_multipliers = {
        "temperature": temp_sensitivity,
        "humidity": effective_prefs["sensitivity"]["humidity"],
        "wind": effective_prefs["sensitivity"]["wind"],
        "aqi": 1.0,
        "precipitation": effective_prefs["sensitivity"]["rain"],
        "alerts": 1.0,
    }

    factor_scores: dict[str, int] = {}
    factor_contributions: list[dict[str, Any]] = []
    penalty_reasons: list[dict[str, Any]] = []
    total_penalty = 0.0
    scene_weights = SCENE_FACTOR_WEIGHTS[scene_key]

    for factor, weight in scene_weights.items():
        risk = factor_risks[factor]
        multiplier = factor_multipliers[factor]
        penalty = round(weight * risk * multiplier, 2)
        total_penalty += penalty
        factor_score = int(round(max(0.0, 100 - risk * 100)))
        factor_scores[factor] = factor_score
        factor_contributions.append(
            {
                "factor": factor,
                "label": _factor_summary_name(factor),
                "score": factor_score,
                "contribution": round(-penalty, 2),
                "risk": round(risk, 3),
                "weight": weight,
            }
        )
        reason = _factor_reason(
            factor,
            penalty,
            {
                "temp": temp,
                "humidity": humidity,
                "wind_scale": wind_scale,
                "aqi": aqi,
            },
        )
        if reason:
            penalty_reasons.append(
                {
                    "factor": factor,
                    "label": _factor_summary_name(factor),
                    "penalty": round(penalty, 2),
                    "reason": reason,
                }
            )

    manual_bias = _scene_bias(scene_key, effective_prefs["sceneWeights"])
    feedback_bias = round(_safe_float((feedback_profile or {}).get("dressing_bias", 0.0)) * (8 if scene_key == "dressing" else 3), 2)
    user_adjustment_value = round(manual_bias + feedback_bias, 2)
    factor_contributions.append(
        {
            "factor": "user_preference",
            "label": "用户偏好修正",
            "score": int(round(max(0.0, min(100.0, 50 + user_adjustment_value * 4)))),
            "contribution": user_adjustment_value,
            "risk": 0.0,
            "weight": 0.0,
        }
    )

    bonus = 0.0
    if precipitation_risk < 0.15 and wind_risk < 0.25 and temp_risk < 0.2:
        bonus = 4.0
    if scene_key == "drying" and humidity_risk < 0.25 and precipitation_risk < 0.1:
        bonus += 3.0

    score = int(max(0, min(100, round(100 - total_penalty + user_adjustment_value + bonus))))
    factor_contributions.sort(key=lambda item: abs(float(item["contribution"])), reverse=True)
    penalty_reasons.sort(key=lambda item: float(item["penalty"]), reverse=True)
    user_scene_adjustments = [
        item
        for item in preference_adjustments
        if item["factor"] in {"comfort_temp", "heat", "cold", scene_key}
    ]
    if manual_bias:
        user_scene_adjustments.append(
            {
                "source": "manual",
                "factor": scene_key,
                "effect": manual_bias,
                "label": f"{scene_name}权重带来 {manual_bias:+.1f} 分修正",
            }
        )
    if feedback_bias:
        user_scene_adjustments.append(
            {
                "source": "feedback",
                "factor": "feedback_bias",
                "effect": feedback_bias,
                "label": f"反馈闭环带来 {feedback_bias:+.1f} 分修正",
            }
        )

    summary = _generate_scene_summary(scene_name, score, penalty_reasons, user_scene_adjustments)
    return {
        "key": scene_key,
        "name": scene_name,
        "icon": SCENE_META[scene_key]["icon"],
        "color": SCENE_META[scene_key]["color"],
        "score": score,
        "grade": _score_grade(score),
        "factor_scores": factor_scores,
        "factor_contributions": factor_contributions,
        "penalty_reasons": penalty_reasons,
        "user_pref_adjustments": user_scene_adjustments,
        "summary": summary,
    }


def _aggregate_overall_summary(
    scene_details: dict[str, dict[str, Any]],
    preferences: dict[str, Any],
    feedback_profile: dict[str, Any] | None,
) -> dict[str, Any]:
    weights = preferences["sceneWeights"]
    weight_sum = max(0.001, sum(float(value) for value in weights.values()))
    composite = int(
        round(
            sum(
                scene_details[key]["score"] * float(weights.get(key, 1.0))
                for key in ("sport", "carWash", "dressing", "fishing")
            )
            / weight_sum
        )
    )

    factor_scores: dict[str, int] = {}
    factor_contributions: list[dict[str, Any]] = []
    for factor in ("temperature", "humidity", "wind", "aqi", "precipitation", "alerts", "user_preference"):
        contributions = []
        scores = []
        for key in ("sport", "carWash", "dressing", "fishing"):
            detail = scene_details[key]
            for item in detail["factor_contributions"]:
                if item["factor"] == factor:
                    contributions.append(float(item["contribution"]))
            if factor in detail["factor_scores"]:
                scores.append(int(detail["factor_scores"][factor]))
        factor_scores[factor] = int(round(sum(scores) / len(scores))) if scores else 100
        factor_contributions.append(
            {
                "factor": factor,
                "label": _factor_summary_name(factor),
                "contribution": round(sum(contributions) / len(contributions), 2) if contributions else 0.0,
                "score": factor_scores[factor],
            }
        )

    factor_contributions.sort(key=lambda item: abs(float(item["contribution"])), reverse=True)
    penalty_reasons = []
    for key in ("sport", "carWash", "dressing", "fishing"):
        penalty_reasons.extend(scene_details[key]["penalty_reasons"][:2])
    penalty_reasons.sort(key=lambda item: float(item["penalty"]), reverse=True)

    user_adjustments = []
    for key in ("sport", "carWash", "dressing", "fishing"):
        user_adjustments.extend(scene_details[key]["user_pref_adjustments"])
    seen_labels: set[str] = set()
    deduped_adjustments = []
    for item in user_adjustments:
        label = str(item["label"])
        if label in seen_labels:
            continue
        seen_labels.add(label)
        deduped_adjustments.append(item)

    major_penalties = "、".join(item["label"] for item in penalty_reasons[:2]) if penalty_reasons else "天气较稳定"
    summary_text = f"由于 {major_penalties} 的影响，综合评分为 {composite} 分。"
    if feedback_profile and feedback_profile.get("notes"):
        summary_text += f" 反馈闭环已应用：{feedback_profile['notes'][0]}。"

    return {
        "version": preferences["version"],
        "compositeScore": composite,
        "grade": _score_grade(composite),
        "factor_scores": factor_scores,
        "factor_contributions": factor_contributions,
        "penalty_reasons": penalty_reasons[:6],
        "user_pref_adjustments": deduped_adjustments[:6],
        "summary_text": summary_text,
    }


def scene_advice(
    now_data: dict[str, Any],
    daily: list[dict[str, Any]],
    preferences: dict[str, Any] | None = None,
    *,
    aqi: int = 50,
    alerts: list[dict[str, Any]] | None = None,
    feedback_profile: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    prefs = sanitize_scoring_preferences(preferences)
    scene_details = {
        key: _evaluate_scene(
            key,
            now_data,
            daily,
            prefs,
            aqi=aqi,
            alerts=alerts,
            feedback_profile=feedback_profile,
        )
        for key in ("sport", "carWash", "dressing", "fishing")
    }

    scenes = [
        {
            "key": key,
            "icon": detail["icon"],
            "name": detail["name"],
            "score": detail["score"],
            "desc": detail["summary"],
            "color": detail["color"],
        }
        for key, detail in scene_details.items()
    ]
    scenes.sort(key=lambda item: int(item["score"]), reverse=True)

    summary = _aggregate_overall_summary(scene_details, prefs, feedback_profile)
    summary["scene_details"] = scene_details
    summary["profile"] = prefs
    summary["effective_profile"], summary["profile_adjustments"] = _effective_preferences(prefs, feedback_profile)
    summary["feedback_profile"] = feedback_profile or feedback_adjustment_profile({})
    summary["model_version"] = scoring_model_version()
    return scenes, summary


def explain_scene(
    scene_key: str,
    now_data: dict[str, Any],
    daily: list[dict[str, Any]],
    preferences: dict[str, Any] | None = None,
    *,
    aqi: int = 50,
    alerts: list[dict[str, Any]] | None = None,
    feedback_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scene_key = scene_key if scene_key in SCENE_META else "sport"
    prefs = sanitize_scoring_preferences(preferences)
    detail = _evaluate_scene(
        scene_key,
        now_data,
        daily,
        prefs,
        aqi=aqi,
        alerts=alerts,
        feedback_profile=feedback_profile,
    )
    detail["profile"] = prefs
    detail["feedback_profile"] = feedback_profile or feedback_adjustment_profile({})
    detail["model_version"] = scoring_model_version()
    return detail


def _best_window(hourly_scores: list[dict[str, Any]], pick_high: bool) -> dict[str, Any]:
    if not hourly_scores:
        return {"start": "--:--", "end": "--:--", "avgScore": 0, "hours": []}
    width = 2 if len(hourly_scores) >= 2 else 1
    best = None
    comparator = (lambda current, candidate: candidate > current) if pick_high else (lambda current, candidate: candidate < current)
    for start in range(0, len(hourly_scores) - width + 1):
        window = hourly_scores[start : start + width]
        avg_score = round(sum(float(item["score"]) for item in window) / len(window), 1)
        if best is None or comparator(float(best["avgScore"]), avg_score):
            best = {
                "start": window[0]["time"],
                "end": window[-1]["time"],
                "avgScore": avg_score,
                "hours": [item["time"] for item in window],
            }
    return best or {"start": "--:--", "end": "--:--", "avgScore": 0, "hours": []}


def best_hours_advice(
    hourly: dict[str, list[int | str]],
    now_data: dict[str, Any],
    daily: list[dict[str, Any]],
    preferences: dict[str, Any] | None = None,
    *,
    aqi: int = 50,
    alerts: list[dict[str, Any]] | None = None,
    feedback_profile: dict[str, Any] | None = None,
) -> dict[str, Any]:
    prefs = sanitize_scoring_preferences(preferences)
    times = list(hourly.get("times") or [])[:24]
    temps = list(hourly.get("temps") or [])[:24]
    rains = list(hourly.get("rains") or [])[:24]

    scene_series: dict[str, Any] = {}
    for scene_key in ("sport", "carWash", "commute", "drying"):
        hourly_scores: list[dict[str, Any]] = []
        for index, time_label in enumerate(times):
            temp = _safe_int(temps[index], _safe_int(now_data.get("temp")))
            pop = _safe_int(rains[index], 0)
            weather_text = str(now_data.get("text", "多云"))
            if pop >= 70:
                weather_text = "中雨"
            elif pop >= 40:
                weather_text = "小雨"
            snapshot = {
                **now_data,
                "temp": temp,
                "humidity": _safe_int(now_data.get("humidity"), 60) + ((index % 6) - 2) * 2,
                "windScale": max(1, _safe_int(now_data.get("windScale"), 2) + (1 if index % 5 == 0 else 0)),
                "text": weather_text,
            }
            detail = _evaluate_scene(
                scene_key,
                snapshot,
                daily,
                prefs,
                aqi=aqi,
                alerts=alerts,
                feedback_profile=feedback_profile,
                hourly_pop=pop,
            )
            hourly_scores.append(
                {
                    "time": str(time_label),
                    "score": detail["score"],
                    "temp": temp,
                    "rain": pop,
                    "summary": detail["summary"],
                }
            )

        best_window = _best_window(hourly_scores, True)
        avoid_window = _best_window(hourly_scores, False)
        best_score = max((item["score"] for item in hourly_scores), default=0)
        low_score = min((item["score"] for item in hourly_scores), default=0)
        scene_series[scene_key] = {
            "key": scene_key,
            "name": SCENE_META[scene_key]["name"],
            "icon": SCENE_META[scene_key]["icon"],
            "color": SCENE_META[scene_key]["color"],
            "hourly_scores": hourly_scores,
            "best_window": {
                **best_window,
                "reason": f"{SCENE_META[scene_key]['name']}在该时段平均得分 {best_window['avgScore']} 分，属于今日高点。"
                if best_window["hours"]
                else "暂无推荐时段",
            },
            "avoid_window": {
                **avoid_window,
                "reason": f"{SCENE_META[scene_key]['name']}在该时段平均得分 {avoid_window['avgScore']} 分，建议谨慎安排。"
                if avoid_window["hours"]
                else "暂无风险时段",
            },
            "best_score": best_score,
            "lowest_score": low_score,
        }

    return {
        "generated_at": "now",
        "model_version": scoring_model_version(),
        "scenes": scene_series,
    }
