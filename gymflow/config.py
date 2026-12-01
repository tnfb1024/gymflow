"""配置加载：读取 config.toml，提供强类型访问。

设计原则：配置里只放"怎么连、怎么解析"，不放业务判断。
改接口时只动 config.toml，不动代码。
"""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG_NAME = "config.toml"
EXAMPLE_CONFIG_NAME = "config.example.toml"


class ConfigError(Exception):
    """配置文件缺失或字段不合法。"""


@dataclass(slots=True)
class StoreConfig:
    id: str = "store-001"
    name: str = "柑橘24小时健身"


@dataclass(slots=True)
class ParseConfig:
    """从响应里抠出人数的方式。

    mode = "json_path"：按点号路径取 JSON 字段，如 data.storeInfo.currentCount
    mode = "regex"    ：对原始响应文本跑正则，取第 1 个捕获组（页面是 HTML 时用这个）
    """

    mode: str = "json_path"
    path: str = "data.currentCount"
    regex: str = r"当前\s*(\d+)\s*人"


@dataclass(slots=True)
class ProviderConfig:
    kind: str = "http_api"          # http_api | mock
    method: str = "GET"
    url: str = ""
    headers: dict[str, str] = field(default_factory=dict)
    params: dict[str, str] = field(default_factory=dict)
    body: str = ""
    timeout: float = 10.0
    retries: int = 2
    retry_backoff: float = 3.0      # 秒，指数退避基数
    parse: ParseConfig = field(default_factory=ParseConfig)
    seed: int = 20260101            # mock 专用，保证可复现


@dataclass(slots=True)
class AppConfig:
    timezone: str = "Asia/Shanghai"
    interval_minutes: int = 10          # 白天间隔
    night_interval_minutes: int = 60    # 夜间间隔，填 0 表示夜间不降频
    night_start_hour: int = 0
    night_end_hour: int = 6
    db_path: str = "data/gymflow.db"
    max_people: int = 5000          # 超过这个数视为解析出错，拒绝入库
    store: StoreConfig = field(default_factory=StoreConfig)
    provider: ProviderConfig = field(default_factory=ProviderConfig)
    source_path: Path | None = None

    @property
    def root(self) -> Path:
        """项目根目录（config.toml 所在目录）。"""
        return self.source_path.parent if self.source_path else Path.cwd()

    @property
    def interval_seconds(self) -> int:
        return max(1, int(self.interval_minutes)) * 60

    def resolve_db(self, override: str | None = None) -> Path:
        """把 db_path 解析成绝对路径；相对路径以项目根为基准。"""
        raw = Path(override or self.db_path).expanduser()
        return raw if raw.is_absolute() else (self.root / raw).resolve()

    def resolve_path(self, relative: str) -> Path:
        p = Path(relative).expanduser()
        return p if p.is_absolute() else (self.root / p).resolve()


def _as_dict(value: object) -> dict:
    return value if isinstance(value, dict) else {}


def load_config(path: str | Path | None = None) -> AppConfig:
    """读取并校验配置文件。"""
    cfg_path = Path(path).expanduser() if path else Path.cwd() / DEFAULT_CONFIG_NAME
    cfg_path = cfg_path.resolve()
    if not cfg_path.is_file():
        raise ConfigError(
            f"找不到配置文件：{cfg_path}\n"
            f"先复制一份模板：copy {EXAMPLE_CONFIG_NAME} {DEFAULT_CONFIG_NAME}\n"
            f"或者直接运行：python -m gymflow init"
        )

    try:
        data = cfg_path.read_bytes()
        # 记事本 / PowerShell 可能写出带 BOM 的 UTF-8，tomllib 不认 BOM，这里先去掉
        if data.startswith(b"\xef\xbb\xbf"):
            data = data[3:]
        raw = tomllib.loads(data.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ConfigError(f"配置文件不是 UTF-8 编码：{cfg_path}\n{exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"配置文件格式有误：{cfg_path}\n{exc}") from exc

    app = _as_dict(raw.get("app"))
    store_raw = _as_dict(raw.get("store"))
    prov = _as_dict(raw.get("provider"))
    parse_raw = _as_dict(prov.get("parse"))

    cfg = AppConfig(
        timezone=str(app.get("timezone", "Asia/Shanghai")),
        interval_minutes=int(app.get("interval_minutes", 10)),
        night_interval_minutes=int(app.get("night_interval_minutes", 60)),
        night_start_hour=int(app.get("night_start_hour", 0)),
        night_end_hour=int(app.get("night_end_hour", 6)),
        db_path=str(app.get("db_path", "data/gymflow.db")),
        max_people=int(app.get("max_people", 5000)),
        store=StoreConfig(
            id=str(store_raw.get("id", "store-001")),
            name=str(store_raw.get("name", "柑橘24小时健身")),
        ),
        provider=ProviderConfig(
            kind=str(prov.get("kind", "http_api")).strip().lower(),
            method=str(prov.get("method", "GET")).strip().upper(),
            url=str(prov.get("url", "")),
            headers={str(k): str(v) for k, v in _as_dict(prov.get("headers")).items()},
            params={str(k): str(v) for k, v in _as_dict(prov.get("params")).items()},
            body=str(prov.get("body", "")),
            timeout=float(prov.get("timeout", 10.0)),
            retries=int(prov.get("retries", 2)),
            retry_backoff=float(prov.get("retry_backoff", 3.0)),
            parse=ParseConfig(
                mode=str(parse_raw.get("mode", "json_path")).strip().lower(),
                path=str(parse_raw.get("path", "data.currentCount")),
                regex=str(parse_raw.get("regex", r"当前\s*(\d+)\s*人")),
            ),
            seed=int(prov.get("seed", 20260101)),
        ),
        source_path=cfg_path,
    )

    _validate(cfg)
    return cfg


def _validate(cfg: AppConfig) -> None:
    if cfg.interval_minutes < 1:
        raise ConfigError("app.interval_minutes 必须 >= 1")
    if cfg.night_interval_minutes < 0:
        raise ConfigError("app.night_interval_minutes 不能是负数（填 0 表示夜间不降频）")
    if not (0 <= cfg.night_start_hour <= 23 and 0 <= cfg.night_end_hour <= 23):
        raise ConfigError("app.night_start_hour / night_end_hour 必须是 0-23")
    if cfg.provider.kind not in {"http_api", "mock"}:
        raise ConfigError(f"provider.kind 只能是 http_api 或 mock，当前是 {cfg.provider.kind!r}")
    if cfg.provider.kind == "http_api":
        if not cfg.provider.url or "REPLACE_ME" in cfg.provider.url:
            raise ConfigError(
                "provider.url 还没填。\n"
                "在控制台里点「抓包」抓一次，选中那条请求就会自动填好；"
                "也可以手动编辑 config.toml。"
            )
        if cfg.provider.parse.mode not in {"json_path", "regex"}:
            raise ConfigError("provider.parse.mode 只能是 json_path 或 regex")
    try:
        from gymflow.tz import get_tz

        get_tz(cfg.timezone)
    except Exception as exc:  # noqa: BLE001 - 时区错误直接给用户看
        raise ConfigError(f"时区 {cfg.timezone!r} 无法识别：{exc}") from exc
