"""本机 HTTP 小工具。

要点：访问 127.0.0.1 时一定要绕过系统代理。
用户机器上常常挂着一个代理软件，它一关，urllib 就会去连那个死代理，
表现成「看板明明起来了却检测不到」。
"""

from __future__ import annotations

import urllib.request


def local_status(url: str, timeout: float = 1.0):
    """GET 一个本机地址，返回状态码；连不上就返回 None。"""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(url, timeout=timeout) as resp:
            return resp.status
    except Exception:  # noqa: BLE001
        return None


def local_json(url: str, timeout: float = 5.0):
    import json

    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


__all__ = ["local_status", "local_json"]
