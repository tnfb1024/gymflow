"""通用小工具：数字解析、时间换算、日志初始化。"""

from __future__ import annotations

import logging
import re
import sys
import time
from datetime import datetime, timedelta

from gymflow.tz import get_tz

_NUM_RE = re.compile(r"-?\d+(?:\.\d+)?")


def parse_number(value: object) -> int:
    """把各种形态的"人数"统一成 int。

    支持 int / float / "65" / "当前65人" / "65人正在健身"。
    """
    if isinstance(value, bool):
        raise ValueError("布尔值不是人数")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    if isinstance(value, str):
        match = _NUM_RE.search(value)
        if match:
            return int(round(float(match.group())))
    raise ValueError(f"无法从 {value!r} 中解析出人数")


def dig_path(data: object, path: str) -> object:
    """按 a.b[0].c 的路径从嵌套 dict/list 里取值。

    路径写错时抛 KeyError，并带上已经走到的位置，方便排查。
    """
    cur = data
    walked: list[str] = []
    for raw_part in path.split("."):
        part = raw_part.strip()
        if not part:
            continue
        # 支持 items[0] / items[0][1] 这种写法
        for name, index in re.findall(r"([^\[\]]*)(?:\[(\d+)\])?", part):
            if name:
                if not isinstance(cur, dict) or name not in cur:
                    raise KeyError(
                        f"字段 {'.'.join(walked) or '<root>'} 下没有 {name!r}"
                        f"（可用字段：{list(cur)[:12] if isinstance(cur, dict) else type(cur).__name__}）"
                    )
                cur = cur[name]
                walked.append(name)
            if index:
                idx = int(index)
                if not isinstance(cur, list) or idx >= len(cur):
                    raise KeyError(f"{'.'.join(walked)} 不是长度足够的数组")
                cur = cur[idx]
                walked.append(f"[{idx}]")
    return cur


def now_ts() -> int:
    return int(time.time())


def bucket_ts(ts: int, interval_seconds: int) -> int:
    """把时间戳向下对齐到采集间隔的整数倍（如 12:07 → 12:05）。"""
    return ts - (ts % interval_seconds)


def fmt_ts(ts: int, tz_name: str, pattern: str = "%Y-%m-%d %H:%M:%S") -> str:
    return datetime.fromtimestamp(ts, get_tz(tz_name)).strftime(pattern)


def day_bounds(date_str: str, tz_name: str) -> tuple[int, int]:
    """返回某一天在指定时区的 [起, 止) 时间戳。"""
    tz = get_tz(tz_name)
    start = datetime.strptime(date_str, "%Y-%m-%d").replace(tzinfo=tz)
    end = start + timedelta(days=1)
    return int(start.timestamp()), int(end.timestamp())


def today_str(tz_name: str) -> str:
    return datetime.now(get_tz(tz_name)).strftime("%Y-%m-%d")


def shift_date(date_str: str, days: int) -> str:
    d = datetime.strptime(date_str, "%Y-%m-%d") + timedelta(days=days)
    return d.strftime("%Y-%m-%d")


def setup_logging(verbose: bool = False) -> logging.Logger:
    """控制台日志；Windows 老控制台按 UTF-8 输出，避免中文乱码。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
        except Exception:
            pass

    logger = logging.getLogger("gymflow")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    logger.addHandler(handler)
    logger.propagate = False
    return logger


def human_duration(seconds: float) -> str:
    seconds = int(max(0, seconds))
    if seconds < 60:
        return f"{seconds}秒"
    if seconds < 3600:
        return f"{seconds // 60}分{seconds % 60}秒"
    return f"{seconds // 3600}小时{(seconds % 3600) // 60}分"
