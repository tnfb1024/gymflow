"""把设置界面填的内容写成 config.toml。

单独放一个模块，是为了让「生成配置文件」这件事能被测试，
不需要真的打开窗口。
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path


def _str(value: str) -> str:
    """TOML 基本字符串。JSON 的转义规则在字符串这一层与 TOML 兼容。"""
    return json.dumps(value or "", ensure_ascii=False)


def parse_pairs(text: str) -> dict[str, str]:
    """把「一行一个键值」的文本解析成字典。

    支持 `Key: value` 和 `Key=value` 两种写法（请求头用冒号，查询参数常用等号）。
    按行内**最先出现**的分隔符切分，所以 `Cookie: a=1; b=2` 不会被误认成 key 是 `Cookie: a`。
    空行和 # 开头的行会被忽略。
    """
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        marks = [(line.find(sep), sep) for sep in (":", "：", "=") if line.find(sep) > 0]
        if not marks:
            continue
        index, sep = min(marks)
        key = line[:index].strip().strip('"').strip()
        value = line[index + len(sep):].strip()
        if key:
            out[key] = value
    return out


def build_config_toml(
    *,
    store_name: str,
    store_id: str = "store-001",
    interval_minutes: int = 5,
    url: str = "",
    method: str = "GET",
    headers: dict[str, str] | None = None,
    params: dict[str, str] | None = None,
    body: str = "",
    parse_mode: str = "json_path",
    parse_path: str = "data.currentCount",
    parse_regex: str = r"当前\s*(\d+)\s*人",
    timeout: float = 10.0,
    retries: int = 2,
    max_people: int = 5000,
    db_path: str = "data/gymflow.db",
    timezone: str = "Asia/Shanghai",
    night_interval_minutes: int = 60,
    night_start_hour: int = 0,
    night_end_hour: int = 6,
) -> str:
    """生成一份完整的 config.toml 文本。"""
    headers = headers or {}
    params = params or {}

    lines: list[str] = [
        "# ============================================================",
        "#  GymFlow 配置（由界面生成，也可以手动改）",
        "#  改完回界面点「测试连接」验证",
        "# ============================================================",
        "",
        "[app]",
        f"timezone              = {_str(timezone)}",
        f"interval_minutes      = {int(interval_minutes)}",
        f"night_interval_minutes = {int(night_interval_minutes)}",
        f"night_start_hour      = {int(night_start_hour)}",
        f"night_end_hour        = {int(night_end_hour)}",
        f"db_path               = {_str(db_path)}",
        f"max_people            = {int(max_people)}",
        "",
        "[store]",
        f"id   = {_str(store_id)}",
        f"name = {_str(store_name)}",
        "",
        "[provider]",
        'kind    = "http_api"',
        f"method  = {_str(method.upper())}",
        f"url     = {_str(url)}",
        f"body    = {_str(body)}",
        f"timeout = {float(timeout)}",
        f"retries = {int(retries)}",
        "",
        "[provider.headers]",
    ]
    if headers:
        lines.extend(f"{_str(k)} = {_str(v)}" for k, v in headers.items())
    else:
        lines.append("# 例：\"Authorization\" = \"Bearer xxx\"")

    lines.extend(["", "[provider.params]"])
    if params:
        lines.extend(f"{_str(k)} = {_str(v)}" for k, v in params.items())
    else:
        lines.append("# 例：\"storeId\" = \"12345\"")

    lines.extend(
        [
            "",
            "[provider.parse]",
            f"mode  = {_str(parse_mode)}",
            f"path  = {_str(parse_path)}",
            f"regex = {_str(parse_regex)}",
            "",
        ]
    )
    return "\n".join(lines)


def save_config(path: Path, text: str) -> Path | None:
    """写入配置，旧文件备份成 .toml.bak。返回备份路径（没有旧文件则为 None）。"""
    backup: Path | None = None
    if path.exists():
        backup = path.with_name(path.name + ".bak")
        shutil.copyfile(path, backup)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return backup


__all__ = ["build_config_toml", "save_config", "parse_pairs"]
