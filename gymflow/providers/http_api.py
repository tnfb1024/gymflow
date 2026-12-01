"""真实接口数据源：按 config.toml 的配置发一个 HTTP 请求，把人数抠出来。

这里刻意做得很"啰嗦"：失败时把状态码、耗时、响应片段都带上，
因为接口挂了以后你只能靠这些线索判断是 token 过期、被风控，还是字段改了。
"""

from __future__ import annotations

import json
import re
import time

from gymflow.providers.base import BaseProvider, FetchResult, ProviderError
from gymflow.util import dig_path, parse_number

try:  # requests 不是必须的，没有就用标准库兜底
    import requests
except Exception:  # pragma: no cover
    requests = None  # type: ignore[assignment]

_HINTS = {
    401: "token 失效或未登录：回小程序重新抓一次，把 Authorization 整行复制过来",
    403: "被拒绝：可能是签名/风控，检查是否少了 sign、Referer 或设备相关请求头",
    404: "接口路径不存在：URL 里可能带了会变化的门店 ID 或版本号",
    429: "请求太频繁被限流：把 interval_minutes 调大一点",
}


class _Retryable(Exception):
    """可重试的失败（网络抖动、5xx、429）。"""


class HttpApiProvider(BaseProvider):
    name = "http_api"

    def __init__(self, cfg) -> None:
        self.cfg = cfg
        p = cfg.provider
        self.url = p.url
        self.method = p.method
        self.headers = dict(p.headers)
        self.params = dict(p.params)
        self.body = p.body
        self.timeout = p.timeout
        self.retries = max(0, p.retries)
        self.backoff = max(0.0, p.retry_backoff)
        self.parse_mode = p.parse.mode
        self.json_path = p.parse.path
        self.regex = p.parse.regex
        self._session = None

    # ------------------------------------------------------------------ 请求

    def _client(self):
        if self._session is None:
            if requests is None:
                raise ProviderError("缺少 requests 库：pip install requests")
            self._session = requests.Session()
        return self._session

    def _request(self) -> tuple[int, str, float]:
        client = self._client()
        t0 = time.monotonic()
        try:
            kwargs = {
                "headers": self.headers,
                "params": self.params or None,
                "timeout": self.timeout,
            }
            if self.method == "POST":
                if self.body:
                    kwargs["data"] = self.body.encode("utf-8")
                resp = client.post(self.url, **kwargs)
            else:
                resp = client.get(self.url, **kwargs)
        except Exception as exc:  # 连接超时、DNS、证书……
            raise _Retryable(f"网络请求失败：{type(exc).__name__}: {exc}") from exc
        elapsed = time.monotonic() - t0
        resp.encoding = resp.encoding or "utf-8"
        return resp.status_code, resp.text or "", elapsed

    # ------------------------------------------------------------------ 解析

    def parse_people(self, text: str) -> tuple[int, str]:
        """从响应文本里取出人数，返回 (人数, 命中说明)。"""
        if self.parse_mode == "regex":
            match = re.search(self.regex, text)
            if not match:
                raise ProviderError(
                    f"正则没有匹配到人数：/{self.regex}/\n响应片段：{_clip(text)}"
                )
            group = match.group(1) if match.groups() else match.group(0)
            return parse_number(group), f"正则命中 {group!r}"

        try:
            payload = json.loads(text)
        except json.JSONDecodeError:
            raise ProviderError(
                "响应不是 JSON，可能返回的是登录页/风控页。\n"
                f"响应片段：{_clip(text)}\n"
                "如果页面本身是 HTML，把 provider.parse.mode 改成 \"regex\" 试试。"
            ) from None

        try:
            value = dig_path(payload, self.json_path)
        except KeyError as exc:
            raise ProviderError(
                f"JSON 结构里找不到 {self.json_path}：{exc}\n响应片段：{_clip(text)}"
            ) from None

        return parse_number(value), f"字段 {self.json_path} = {value!r}"

    # ------------------------------------------------------------------ 对外

    def fetch(self, at: float | None = None) -> FetchResult:
        last_error: Exception | None = None
        for attempt in range(self.retries + 1):
            if attempt:
                time.sleep(self.backoff * (2 ** (attempt - 1)))
            try:
                status, text, _ = self._request()
                if status in (401, 403, 404):
                    raise ProviderError(
                        f"HTTP {status}（{_HINTS.get(status, '请求被拒绝')}）\n响应片段：{_clip(text)}"
                    )
                if status == 429 or status >= 500:
                    raise _Retryable(f"HTTP {status}（{_HINTS.get(status, '服务端异常')}）")
                if status >= 400:
                    raise ProviderError(f"HTTP {status}\n响应片段：{_clip(text)}")

                people, detail = self.parse_people(text)
                return FetchResult(people=people, raw=_clip(text, 2000), detail=detail)
            except _Retryable as exc:
                last_error = exc
                continue

        raise ProviderError(f"重试 {self.retries} 次后仍失败：{last_error}")

    def probe(self) -> dict:
        """诊断用：把一次请求的全过程摊开，给 `gymflow check` 用。"""
        report: dict = {
            "url": self.url,
            "method": self.method,
            "parse_mode": self.parse_mode,
            "path": self.json_path if self.parse_mode == "json_path" else self.regex,
        }
        try:
            status, text, elapsed = self._request()
        except _Retryable as exc:
            report.update(ok=False, error=str(exc))
            return report

        report.update(status=status, elapsed_ms=round(elapsed * 1000), bytes=len(text))
        if status >= 400:
            report.update(
                ok=False,
                error=f"HTTP {status}：{_HINTS.get(status, '请求被拒绝')}",
                body=_clip(text, 600),
            )
            return report

        try:
            people, detail = self.parse_people(text)
            report.update(ok=True, people=people, detail=detail)
        except ProviderError as exc:
            report.update(ok=False, error=str(exc))
        report["body"] = _clip(text, 600)
        return report


def _clip(text: str, limit: int = 400) -> str:
    text = (text or "").replace("\n", " ").strip()
    return text if len(text) <= limit else text[:limit] + "…"
