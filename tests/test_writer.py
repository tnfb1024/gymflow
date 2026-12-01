"""界面写配置的逻辑测试：不需要真的开窗口。"""

from __future__ import annotations

import contextlib
import shutil
import tomllib
import unittest
import uuid
from pathlib import Path

from gymflow.config import load_config
from gymflow.writer import build_config_toml, parse_pairs, save_config

ROOT = Path(__file__).resolve().parent.parent


@contextlib.contextmanager
def temp_dir():
    path = ROOT / "data" / f"_test_{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


class TestParsePairs(unittest.TestCase):
    def test_headers(self):
        text = "Authorization: Bearer abc.def\nUser-Agent: Mozilla/5.0 (Windows NT 10.0)\n"
        got = parse_pairs(text)
        self.assertEqual(got["Authorization"], "Bearer abc.def")
        self.assertEqual(got["User-Agent"], "Mozilla/5.0 (Windows NT 10.0)")

    def test_values_with_separators(self):
        """Cookie 值里带 = 时，不能把键切坏。"""
        got = parse_pairs("Cookie: a=1; b=2\nstoreId=8821\n")
        self.assertEqual(got["Cookie"], "a=1; b=2")
        self.assertEqual(got["storeId"], "8821")

    def test_blank_and_comment(self):
        got = parse_pairs("\n# 注释\n\nKey: v\n")
        self.assertEqual(got, {"Key": "v"})


class TestBuildConfig(unittest.TestCase):
    def test_roundtrip_is_loadable(self):
        text = build_config_toml(
            store_name="柑橘24小时健身",
            store_id="ganju-001",
            interval_minutes=10,
            url="https://api.example.com/v2/store/detail?a=1",
            method="GET",
            headers={"Authorization": "Bearer eyJhbGciOi", "User-Agent": "Mozilla/5.0"},
            params={"storeId": "8821"},
            parse_path="data.store.currentCount",
        )
        data = tomllib.loads(text)
        self.assertEqual(data["provider"]["kind"], "http_api")
        self.assertEqual(data["provider"]["headers"]["Authorization"], "Bearer eyJhbGciOi")
        self.assertEqual(data["provider"]["params"]["storeId"], "8821")
        self.assertEqual(data["app"]["interval_minutes"], 10)

        with temp_dir() as tmp:
            path = tmp / "config.toml"
            save_config(path, text)
            cfg = load_config(path)
            self.assertEqual(cfg.store.name, "柑橘24小时健身")
            self.assertEqual(cfg.provider.kind, "http_api")
            self.assertEqual(cfg.provider.parse.path, "data.store.currentCount")
            self.assertEqual(cfg.interval_minutes, 10)

    def test_chinese_and_quotes_survive(self):
        text = build_config_toml(
            store_name='测试"店"\\A',
            url="https://x.cn/a",
            headers={"X-Note": '值里有"引号"和\\反斜杠'},
        )
        data = tomllib.loads(text)
        self.assertEqual(data["store"]["name"], '测试"店"\\A')
        self.assertEqual(data["provider"]["headers"]["X-Note"], '值里有"引号"和\\反斜杠')

    def test_backup_created(self):
        with temp_dir() as tmp:
            path = tmp / "config.toml"
            path.write_text("old", encoding="utf-8")
            backup = save_config(path, "new")
            self.assertIsNotNone(backup)
            self.assertEqual(backup.read_text(encoding="utf-8"), "old")
            self.assertEqual(path.read_text(encoding="utf-8"), "new")


if __name__ == "__main__":
    unittest.main(verbosity=2)
