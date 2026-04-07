from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urljoin

import requests

try:
    from bs4 import BeautifulSoup
except ImportError:  # pragma: no cover - optional dependency
    BeautifulSoup = None

from crawler.source_config import ALERT_SOURCES

WARNING_TYPES = [
    "暴雨",
    "高温",
    "雷电",
    "大风",
    "寒潮",
    "台风",
    "暴雪",
    "大雾",
    "霾",
    "冰雹",
    "道路结冰",
    "沙尘暴",
    "森林火险",
]
WARNING_LEVELS = ["红色", "橙色", "黄色", "蓝色"]
KEYWORDS = WARNING_TYPES + ["降雨", "降温", "强对流", "出行", "停课", "积水", "能见度", "防风"]


def _connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    return conn


def _clean_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _extract_warning_type(text: str) -> str:
    clean = _clean_text(text)
    for token in WARNING_TYPES:
        if token in clean:
            return token
    return "综合预警"


def _extract_warning_level(text: str) -> str:
    clean = _clean_text(text)
    for token in WARNING_LEVELS:
        if token in clean:
            return token
    return "未知"


def _extract_region(text: str, region_hint: str = "全国") -> str:
    clean = _clean_text(text)
    matched = re.search(r"([\u4e00-\u9fa5]{2,10})(?:气象台|气象局|发布|继续发布|发布了)?", clean)
    if matched:
        region = matched.group(1)
        if region not in {"中央", "今天", "最新", "发布", "继续发布"}:
            return region
    return region_hint


def _extract_published_at(text: str) -> str:
    clean = _clean_text(text)
    match = re.search(r"(20\d{2}[-/年]\d{1,2}[-/月]\d{1,2}(?:日)?(?:\s+\d{1,2}:\d{2})?)", clean)
    if not match:
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    raw = match.group(1).replace("年", "-").replace("月", "-").replace("日", "")
    for fmt in ("%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M", "%Y-%m-%d", "%Y/%m/%d"):
        try:
            return datetime.strptime(raw, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _dedup_hash(source_name: str, source_url: str, title: str, published_at: str) -> str:
    raw = f"{source_name}|{source_url}|{title}|{published_at}".encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _parse_candidates(source: dict[str, Any], html: str) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if BeautifulSoup is not None:
        soup = BeautifulSoup(html, "html.parser")
        parser_name = str(source.get("parser") or "generic_alert_list")
        selectors = {
            "nmc_alarm": [".alarm-item a", ".alarm-item", "li a", "li", "a"],
            "cma_bulletin": ["article a", ".news_list a", ".list a", "li a", "a"],
            "generic_alert_list": ["a, li, article, div"],
        }.get(parser_name, ["a, li, article, div"])
        candidates = []
        for selector in selectors:
            nodes = soup.select(selector)
            if nodes:
                candidates = nodes
                break
        if not candidates:
            candidates = soup.select("a, li, article, div")
        for node in candidates[:400]:
            text = _clean_text(node.get_text(" ", strip=True))
            if len(text) < 8:
                continue
            if "预警" not in text and "公报" not in text:
                continue
            href = node.get("href") if hasattr(node, "get") else ""
            records.append(
                {
                    "title": text[:120],
                    "content": text[:240],
                    "source_url": urljoin(source["url"], href) if href else source["url"],
                }
            )
    else:
        snippets = re.findall(r">([^<>]{8,160})<", html)
        for snippet in snippets[:200]:
            text = _clean_text(snippet)
            if "预警" not in text and "公报" not in text:
                continue
            records.append({"title": text[:120], "content": text[:240], "source_url": source["url"]})
    return records[:18]


def _normalize_records(source: dict[str, Any], items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    crawled_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for item in items:
        title = _clean_text(item.get("title") or "")
        content = _clean_text(item.get("content") or title)
        if not title:
            continue
        published_at = _extract_published_at(f"{title} {content}")
        region = _extract_region(title, source.get("region_hint", "全国"))
        warning_type = _extract_warning_type(f"{title} {content}")
        warning_level = _extract_warning_level(f"{title} {content}")
        source_url = str(item.get("source_url") or source["url"])
        normalized.append(
            {
                "source_name": source["name"],
                "source_url": source_url,
                "title": title,
                "region": region,
                "warning_type": warning_type,
                "warning_level": warning_level,
                "content": content,
                "published_at": published_at,
                "crawled_at": crawled_at,
                "dedup_hash": _dedup_hash(source["name"], source_url, title, published_at),
            }
        )
    return normalized


def _fetch_source(source: dict[str, Any], timeout: int = 8) -> list[dict[str, Any]]:
    try:
        response = requests.get(source["url"], timeout=timeout, headers={"User-Agent": "WeatherResearchBot/1.0"})
        response.raise_for_status()
        response.encoding = response.apparent_encoding or response.encoding or "utf-8"
        return _normalize_records(source, _parse_candidates(source, response.text))
    except requests.RequestException:
        return []


def _mock_alerts() -> list[dict[str, Any]]:
    now = datetime.now()
    mock_rows = [
        ("山东省气象台预警", "https://www.nmc.cn/publish/alarm.html", "济南市发布大风黄色预警", "济南", "大风", "黄色", "受冷空气影响，济南市阵风可达 8 级左右，请注意高空坠物和出行安全。"),
        ("中央气象台预警", "https://www.nmc.cn/publish/alarm.html", "华北地区发布大风蓝色预警", "华北", "大风", "蓝色", "受冷空气影响，华北部分地区阵风可达 7~8 级。"),
        ("中央气象台预警", "https://www.nmc.cn/publish/alarm.html", "江南地区发布暴雨黄色预警", "江南", "暴雨", "黄色", "未来 24 小时部分地区累计降雨量较大，需注意城市积水。"),
        ("中国气象局公报", "https://www.cma.gov.cn/", "华南高温气象公报", "华南", "高温", "橙色", "午后高温明显，户外活动需关注防暑和补水。"),
    ]
    rows: list[dict[str, Any]] = []
    for index, item in enumerate(mock_rows):
        published_at = (now - timedelta(hours=index * 6)).strftime("%Y-%m-%d %H:%M:%S")
        rows.append(
            {
                "source_name": item[0],
                "source_url": item[1],
                "title": item[2],
                "region": item[3],
                "warning_type": item[4],
                "warning_level": item[5],
                "content": item[6],
                "published_at": published_at,
                "crawled_at": now.strftime("%Y-%m-%d %H:%M:%S"),
                "dedup_hash": _dedup_hash(item[0], item[1], item[2], published_at),
            }
        )
    return rows


def refresh_weather_alerts(db_path: str, limit_per_source: int = 12) -> dict[str, Any]:
    collected: list[dict[str, Any]] = []
    for source in ALERT_SOURCES:
        rows = _fetch_source(source)
        collected.extend(rows[:limit_per_source])

    using_mock = False
    if not collected:
        collected = _mock_alerts()
        using_mock = True

    inserted = 0
    with _connect(db_path) as conn:
        for row in collected:
            cursor = conn.execute(
                """
                INSERT OR IGNORE INTO crawled_weather_alerts (
                    source_name, source_url, title, region, warning_type, warning_level,
                    content, published_at, crawled_at, dedup_hash
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["source_name"],
                    row["source_url"],
                    row["title"],
                    row["region"],
                    row["warning_type"],
                    row["warning_level"],
                    row["content"],
                    row["published_at"],
                    row["crawled_at"],
                    row["dedup_hash"],
                ),
            )
            inserted += int(cursor.rowcount or 0)

    return {
        "inserted": inserted,
        "fetched": len(collected),
        "using_mock": using_mock,
        "sources": [item["name"] for item in ALERT_SOURCES],
        "crawled_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    }


def query_weather_alerts(
    db_path: str,
    *,
    limit: int = 50,
    region: str | None = None,
    level: str | None = None,
) -> list[dict[str, Any]]:
    sql = """
        SELECT source_name, source_url, title, region, warning_type, warning_level,
               content, published_at, crawled_at, dedup_hash
        FROM crawled_weather_alerts
        WHERE 1 = 1
    """
    params: list[Any] = []
    if region:
        sql += " AND (region LIKE ? OR title LIKE ? OR content LIKE ?)"
        params.extend([f"%{region}%", f"%{region}%", f"%{region}%"])
    if level:
        sql += " AND warning_level = ?"
        params.append(level)
    sql += " ORDER BY datetime(published_at) DESC, id DESC LIMIT ?"
    params.append(max(1, min(limit, 100)))
    with _connect(db_path) as conn:
        return [dict(item) for item in conn.execute(sql, params).fetchall()]


def alert_stats(db_path: str, days: int = 7) -> dict[str, Any]:
    sql = """
        SELECT title, region, warning_type, warning_level, content, published_at
        FROM crawled_weather_alerts
        WHERE published_at >= datetime('now', ?)
        ORDER BY published_at DESC
    """
    with _connect(db_path) as conn:
        rows = [dict(item) for item in conn.execute(sql, (f"-{max(1, days)} day",)).fetchall()]

    level_counter = Counter()
    type_counter = Counter()
    region_counter = Counter()
    keyword_counter = Counter()
    trend_map: dict[str, int] = defaultdict(int)
    for row in rows:
        level_counter[str(row.get("warning_level") or "未知")] += 1
        type_counter[str(row.get("warning_type") or "综合预警")] += 1
        region_counter[str(row.get("region") or "未知地区")] += 1
        date_key = str(row.get("published_at") or "")[:10]
        trend_map[date_key] += 1
        text = _clean_text(f"{row.get('title')} {row.get('content')}")
        for keyword in KEYWORDS:
            if keyword in text:
                keyword_counter[keyword] += text.count(keyword)

    trend = [{"date": key, "count": trend_map[key]} for key in sorted(trend_map.keys())]
    return {
        "summary": {
            "days": days,
            "total": len(rows),
            "sourceCount": len({str(row.get("source_name") or "") for row in rows}),
            "regionCount": len(region_counter),
        },
        "levelDistribution": [{"name": key, "value": value} for key, value in level_counter.most_common()],
        "typeDistribution": [{"name": key, "value": value} for key, value in type_counter.most_common()],
        "regionDistribution": [{"name": key, "value": value} for key, value in region_counter.most_common(10)],
        "timeline": trend,
        "keywords": [{"name": key, "value": value} for key, value in keyword_counter.most_common(12)],
        "report": (
            "最近暂无预警情报数据。"
            if not rows
            else f"近 {days} 天共采集 {len(rows)} 条预警/公报信息，{level_counter.most_common(1)[0][0]}级别出现最频繁。"
        ),
    }
