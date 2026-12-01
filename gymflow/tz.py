"""时区解析。

Windows 上的 Python 不自带 IANA 时区库，没装 `tzdata` 时
`ZoneInfo("Asia/Shanghai")` 会直接抛异常。为了让项目"克隆下来就能跑"，
这里做一层兜底：认得的固定偏移时区直接用 offset 表示。

中国没有夏令时，UTC+8 与 Asia/Shanghai 完全等价，兜底不会引入误差。
"""

from __future__ import annotations

from datetime import timedelta, timezone, tzinfo

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python < 3.9
    ZoneInfo = None  # type: ignore[assignment]

# 没有 tzdata 时仍能正确工作的时区（这些地区不实行夏令时或偏移固定）
_FIXED_OFFSET_HOURS = {
    "Asia/Shanghai": 8,
    "Asia/Chongqing": 8,
    "Asia/Harbin": 8,
    "Asia/Urumqi": 8,   # 新疆官方时间按 +8 算
    "Asia/Macau": 8,
    "Asia/Hong_Kong": 8,
    "Asia/Taipei": 8,
    "Asia/Singapore": 8,
    "PRC": 8,
    "Asia/Tokyo": 9,
    "Asia/Seoul": 9,
    "UTC": 0,
    "Etc/UTC": 0,
}

def tzdata_available() -> bool:
    """本机是否装了 IANA 时区库（Windows 自带 Python 默认没有）。"""
    if ZoneInfo is None:
        return False
    try:
        ZoneInfo("Asia/Shanghai")
        return True
    except Exception:  # noqa: BLE001
        return False


def get_tz(name: str) -> tzinfo:
    """拿到时区对象；没装 tzdata 时对常见时区退化为固定偏移。"""
    if ZoneInfo is not None:
        try:
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - 缺 tzdata / 名称不认识
            pass

    hours = _FIXED_OFFSET_HOURS.get(name)
    if hours is not None:
        return timezone(timedelta(hours=hours), name)

    if ZoneInfo is not None:
        raise ValueError(f"无法识别的时区 {name!r}，请改成 Asia/Shanghai 这类标准名称")
    return timezone.utc


__all__ = ["get_tz", "tzdata_available"]
