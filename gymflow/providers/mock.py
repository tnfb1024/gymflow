"""模拟数据源：不需要真实接口也能把整条流水线跑起来。

用途有两个：
  1. 第一次上手时先看到图长什么样，建立信心；
  2. 验证调度器、落库、看板是否正常，不受网络和 token 影响。

曲线按"健身房一天的真实节奏"造：凌晨几乎没人，早晚两个高峰，
晚间 19 点前后是主峰。同一天同一时刻的结果可复现（种子固定）。
"""

from __future__ import annotations

import math
import time
from datetime import datetime

from gymflow.providers.base import BaseProvider, FetchResult
from gymflow.tz import get_tz


def _gauss(x: float, mu: float, sigma: float, amp: float) -> float:
    return amp * math.exp(-0.5 * ((x - mu) / sigma) ** 2)


def profile(hour: float) -> float:
    """一天中某时刻的基准人数（不含随机波动）。"""
    v = 2.0
    v += _gauss(hour, 7.5, 1.6, 18)    # 早高峰
    v += _gauss(hour, 12.5, 1.7, 24)   # 午休
    v += _gauss(hour, 19.0, 2.1, 58)   # 晚主峰
    v += _gauss(hour, 21.5, 1.2, 20)   # 晚次峰
    if hour < 6:                        # 深夜几乎没人
        v *= max(0.02, (hour / 6.0) ** 2)
    return v


class MockProvider(BaseProvider):
    name = "mock"

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        self.tz = get_tz(cfg.timezone)
        self.seed = cfg.provider.seed

    def _count_at(self, ts: float) -> int:
        local = datetime.fromtimestamp(ts, self.tz)
        hour = local.hour + local.minute / 60 + local.second / 3600
        base = profile(hour)

        # 周末人多一点；同一天整体有个 0.85~1.15 的"状态系数"
        weekday = local.weekday()
        weekend = 1.12 if weekday >= 5 else 1.0
        day_key = int(local.strftime("%Y%m%d"))
        day_bias = 0.85 + ((day_key * 7919 + self.seed) % 31) / 100.0

        # 每 5 分钟的确定性抖动，让曲线不至于太"光滑"
        bucket = int(ts // 300)
        jitter = 0.92 + ((bucket * 2654435761 + self.seed) % 17) / 100.0

        return max(0, int(round(base * weekend * day_bias * jitter)))

    def fetch(self, at: float | None = None) -> FetchResult:
        ts = time.time() if at is None else float(at)
        people = self._count_at(ts)
        stamp = datetime.fromtimestamp(ts, self.tz).strftime("%Y-%m-%d %H:%M:%S")
        raw = f'{{"mock": true, "time": "{stamp}", "currentCount": {people}}}'
        return FetchResult(people=people, raw=raw, detail="模拟数据")
