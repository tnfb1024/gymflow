"""统计与报表：把一行行采样变成"今天峰值多少、几点最挤、数据全不全"。"""

from __future__ import annotations

import time
from datetime import datetime

from gymflow import db
from gymflow.tz import get_tz
from gymflow.util import day_bounds, fmt_ts, shift_date, today_str

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]


def summarize(conn, cfg, date_str: str | None = None) -> dict:
    """某一天的概况。"""
    date_str = date_str or today_str(cfg.timezone)
    start, end = day_bounds(date_str, cfg.timezone)
    rows = db.series(conn, cfg.store.id, start, end)

    now = int(time.time())
    effective_end = min(now, end)
    from gymflow.schedule import expected_slots

    expected = expected_slots(cfg, start, effective_end)
    samples = len(rows)
    values = [r["people"] for r in rows]

    peak = low = avg = None
    peak_at = low_at = None
    if values:
        peak, low = max(values), min(values)
        peak_at = next(r["bucket_ts"] for r in rows if r["people"] == peak)
        low_at = next(r["bucket_ts"] for r in rows if r["people"] == low)
        avg = sum(values) / len(values)

    coverage = min(1.0, samples / expected) if expected > 0 else 0.0
    weekday = datetime.strptime(date_str, "%Y-%m-%d").weekday()

    return {
        "date": date_str,
        "weekday": WEEKDAYS[weekday],
        "store_id": cfg.store.id,
        "store_name": cfg.store.name,
        "samples": samples,
        "expected": expected,
        "coverage": coverage,
        "errors": db.errors_between(conn, cfg.store.id, start, end),
        "peak": peak,
        "peak_at": fmt_ts(peak_at, cfg.timezone, "%H:%M") if peak_at else None,
        "low": low,
        "low_at": fmt_ts(low_at, cfg.timezone, "%H:%M") if low_at else None,
        "avg": round(avg, 1) if avg is not None else None,
        "first_at": fmt_ts(rows[0]["bucket_ts"], cfg.timezone, "%H:%M") if rows else None,
        "last_at": fmt_ts(rows[-1]["bucket_ts"], cfg.timezone, "%H:%M") if rows else None,
        "sum": sum(values) if values else 0,
    }


def live_state(conn, cfg) -> dict:
    """最新一次采样 + 距今多久（判断采集器是否还活着）。"""
    row = db.latest(conn, cfg.store.id)
    if not row:
        return {"people": None, "at": None, "age_seconds": None, "stale": True}
    age = int(time.time()) - int(row["bucket_ts"])
    return {
        "people": int(row["people"]),
        "at": fmt_ts(row["bucket_ts"], cfg.timezone, "%H:%M"),
        "at_full": fmt_ts(row["bucket_ts"], cfg.timezone, "%Y-%m-%d %H:%M:%S"),
        "age_seconds": age,
        "stale": age > cfg.interval_seconds * 3,
    }


def daily_rollup(conn, cfg, end_date: str | None = None, days: int = 7) -> list[dict]:
    """最近 N 天，每天一个汇总。"""
    end_date = end_date or today_str(cfg.timezone)
    out = []
    for i in range(days - 1, -1, -1):
        d = shift_date(end_date, -i)
        s = summarize(conn, cfg, d)
        out.append(
            {
                "date": d,
                "weekday": s["weekday"],
                "peak": s["peak"],
                "avg": s["avg"],
                "samples": s["samples"],
                "coverage": round(s["coverage"], 3),
            }
        )
    return out


def hourly_profile(conn, cfg, date_str: str) -> list[dict]:
    """把一天切成 24 个小时段，算每段的平均人数（看"几点最挤"最直观）。"""
    start, end = day_bounds(date_str, cfg.timezone)
    rows = db.series(conn, cfg.store.id, start, end)
    buckets: list[list[int]] = [[] for _ in range(24)]
    tz = get_tz(cfg.timezone)
    for r in rows:
        hour = datetime.fromtimestamp(r["bucket_ts"], tz).hour
        buckets[hour].append(int(r["people"]))
    return [
        {
            "hour": h,
            "avg": round(sum(v) / len(v), 1) if v else None,
            "n": len(v),
        }
        for h, v in enumerate(buckets)
    ]


def render_console(cfg, summary: dict, rollup: list[dict]) -> str:
    """终端里能直接看的一段报表。"""
    lines: list[str] = []
    lines.append("")
    lines.append(f"  {cfg.store.name}  ·  {summary['date']}（{summary['weekday']}）")
    lines.append("  " + "─" * 56)

    if summary["samples"] == 0:
        lines.append("  这一天还没有数据。")
        return "\n".join(lines)

    lines.append(f"  采集条数    {summary['samples']:>5} 条（覆盖率 {summary['coverage'] * 100:.1f}%）")
    lines.append(f"  有效时段    {summary['first_at']} — {summary['last_at']}")
    lines.append(f"  峰值        {summary['peak']:>5} 人   出现在 {summary['peak_at']}")
    lines.append(f"  谷值        {summary['low']:>5} 人   出现在 {summary['low_at']}")
    lines.append(f"  全天平均    {summary['avg']:>5} 人")
    if summary["errors"]:
        lines.append(f"  采集失败    {summary['errors']:>5} 次（详见 collect_error 表）")

    if rollup:
        lines.append("")
        lines.append("  最近几天")
        lines.append("  " + "─" * 56)
        lines.append("  日期          星期    峰值    平均    条数")
        for d in rollup:
            peak = f"{d['peak']:>4} 人" if d["peak"] is not None else "   — "
            avg = f"{d['avg']:>4} 人" if d["avg"] is not None else "   — "
            lines.append(
                f"  {d['date']}  {d['weekday']}  {peak}  {avg}  {d['samples']:>5}"
            )
    lines.append("")
    return "\n".join(lines)


__all__ = ["summarize", "live_state", "daily_rollup", "hourly_profile", "render_console"]
