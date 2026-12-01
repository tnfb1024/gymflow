"""采集节奏：白天密一点，深夜稀一点。

健身房凌晨几乎没人，每 5 分钟去问一次纯属浪费。
默认：白天每 10 分钟，凌晨 1:00-7:00 每 60 分钟。
一天下来从 288 次降到 109 次，人流失真几乎看不出来。
"""

from __future__ import annotations


def _hour(cfg, ts: int) -> int:
    from gymflow.tz import get_tz
    from datetime import datetime

    return datetime.fromtimestamp(ts, get_tz(cfg.timezone)).hour


def is_night(cfg, ts: int) -> bool:
    hour = _hour(cfg, ts)
    start = cfg.night_start_hour % 24
    end = cfg.night_end_hour % 24
    if start == end:
        return False
    if start < end:
        return start <= hour < end
    return hour >= start or hour < end


def effective_interval_minutes(cfg, ts: int) -> int:
    if cfg.night_interval_minutes > 0 and is_night(cfg, ts):
        return cfg.night_interval_minutes
    return cfg.interval_minutes


def effective_interval_seconds(cfg, ts: int) -> int:
    return max(60, effective_interval_minutes(cfg, ts) * 60)


def next_tick(cfg, now: float) -> int:
    """下一个采集时刻：从当前时间往后找第一个落在自己间隔网格上的整分钟。"""
    start = int(now) + 1
    for ts in range(start, start + 24 * 3600, 60):
        if ts % effective_interval_seconds(cfg, ts) == 0:
            return ts
    return start + 60


def expected_slots(cfg, start_ts: int, end_ts: int) -> int:
    """一段时间内"本该采多少条"。按真实节奏算，夜间不会被误判成缺数据。"""
    if end_ts <= start_ts:
        return 0
    count = 0
    ts = start_ts - (start_ts % 60)
    while ts < end_ts:
        if ts >= start_ts and ts % effective_interval_seconds(cfg, ts) == 0:
            count += 1
        ts += 60
    return count


__all__ = [
    "is_night",
    "effective_interval_minutes",
    "effective_interval_seconds",
    "next_tick",
    "expected_slots",
]
