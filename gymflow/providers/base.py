"""数据源接口定义。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


class ProviderError(Exception):
    """取数失败。message 会原样写进 collect_error，所以要写人话。"""


@dataclass(slots=True)
class FetchResult:
    people: int
    raw: str          # 原始响应片段，落库便于事后排查
    detail: str = ""  # 给人看的额外说明（比如命中的字段路径）


class BaseProvider(ABC):
    name: str = "base"

    @abstractmethod
    def fetch(self, at: float | None = None) -> FetchResult:
        """返回当前店内人数。

        at 为 Unix 时间戳时表示"取那个时刻的数据"，只有模拟数据源支持；
        真实接口永远只能返回此刻，传入 at 会被忽略。
        """
