"""数据源提供者。

一个 Provider 只干一件事：返回"此刻店里有几个人"。
换接口 = 换一个 Provider 实现，上层采集逻辑一行都不用改。
"""

from gymflow.providers.base import BaseProvider, FetchResult, ProviderError
from gymflow.providers.http_api import HttpApiProvider
from gymflow.providers.mock import MockProvider

_KINDS = {
    "http_api": HttpApiProvider,
    "mock": MockProvider,
}


def build_provider(cfg) -> BaseProvider:
    """按配置里的 provider.kind 造一个数据源。"""
    kind = cfg.provider.kind
    if kind not in _KINDS:
        raise ProviderError(f"未知的数据源类型 {kind!r}，可选：{', '.join(_KINDS)}")
    return _KINDS[kind](cfg)


__all__ = [
    "BaseProvider",
    "FetchResult",
    "ProviderError",
    "HttpApiProvider",
    "MockProvider",
    "build_provider",
]
