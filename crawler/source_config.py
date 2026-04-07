from __future__ import annotations

ALERT_SOURCES = [
    {
        "name": "中央气象台预警",
        "url": "https://www.nmc.cn/publish/alarm.html",
        "parser": "nmc_alarm",
        "region_hint": "全国",
    },
    {
        "name": "中国气象局公报",
        "url": "https://www.cma.gov.cn/",
        "parser": "cma_bulletin",
        "region_hint": "全国",
    },
]
