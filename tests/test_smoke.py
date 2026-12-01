"""冒烟测试：不依赖真实接口，跑 `python -m unittest discover -s tests` 即可。

注意：临时目录放在项目内的 data/_test_* 下，不用系统 TEMP ——
某些受限环境下系统临时目录不可清理，会让测试在收尾时报假错。
"""

from __future__ import annotations

import contextlib
import json
import logging
import shutil
import threading
import unittest
import urllib.request
import uuid
from http.server import ThreadingHTTPServer
from pathlib import Path

from gymflow import db
from gymflow.collector import collect_once
from gymflow.config import AppConfig
from gymflow.providers.mock import MockProvider
from gymflow.util import bucket_ts, dig_path, parse_number

ROOT = Path(__file__).resolve().parent.parent
FIXED_TS = 1_767_600_000  # 2026-01-05 16:20 (Asia/Shanghai)


@contextlib.contextmanager
def temp_dir():
    path = ROOT / "data" / f"_test_{uuid.uuid4().hex[:8]}"
    path.mkdir(parents=True, exist_ok=True)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def make_cfg(tmp: Path) -> AppConfig:
    return AppConfig(source_path=tmp / "config.toml", db_path="data/test.db", interval_minutes=5)


def quiet_logger() -> logging.Logger:
    logger = logging.getLogger("gymflow.test")
    logger.handlers.clear()
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    return logger


class TestUtil(unittest.TestCase):
    def test_parse_number(self):
        self.assertEqual(parse_number(65), 65)
        self.assertEqual(parse_number("65"), 65)
        self.assertEqual(parse_number("当前65人正在健身"), 65)
        self.assertEqual(parse_number(12.6), 13)
        with self.assertRaises(ValueError):
            parse_number("没有人")

    def test_dig_path(self):
        data = {"data": {"store": {"currentCount": 42}, "list": [{"n": 1}, {"n": 2}]}}
        self.assertEqual(dig_path(data, "data.store.currentCount"), 42)
        self.assertEqual(dig_path(data, "data.list[1].n"), 2)
        with self.assertRaises(KeyError):
            dig_path(data, "data.nope")

    def test_bucket(self):
        self.assertEqual(bucket_ts(600, 300), 600)
        self.assertEqual(bucket_ts(899, 300), 600)


class TestMockProvider(unittest.TestCase):
    def test_deterministic(self):
        with temp_dir() as td:
            cfg = make_cfg(td)
            provider = MockProvider(cfg)
            self.assertEqual(provider.fetch(at=FIXED_TS).people, provider.fetch(at=FIXED_TS).people)

    def test_day_shape(self):
        """凌晨应该比晚高峰人少得多。"""
        import datetime as dt

        from gymflow.tz import get_tz

        with temp_dir() as td:
            cfg = make_cfg(td)
            provider = MockProvider(cfg)
            base = dt.datetime(2026, 1, 5, tzinfo=get_tz("Asia/Shanghai"))
            night = provider.fetch(at=base.replace(hour=3).timestamp()).people
            evening = provider.fetch(at=base.replace(hour=19).timestamp()).people
            self.assertLess(night, 8)
            self.assertGreater(evening, 40)


class TestCollectAndStore(unittest.TestCase):
    def test_collect_once_writes_row(self):
        with temp_dir() as td:
            cfg = make_cfg(td)
            conn = db.connect(cfg.resolve_db())
            db.init_db(conn)
            provider = MockProvider(cfg)
            outcome = collect_once(cfg, conn, provider, quiet_logger())
            self.assertTrue(outcome.ok, outcome.message)
            self.assertEqual(db.count_between(conn, cfg.store.id, 0, 2**31), 1)
            # 同一时间桶重复采集不应产生第二行
            collect_once(cfg, conn, provider, quiet_logger())
            self.assertEqual(db.count_between(conn, cfg.store.id, 0, 2**31), 1)
            conn.close()

    def test_absurd_value_rejected(self):
        """解析出 99999 人时应当拒绝入库，并记一条错误。"""
        from gymflow.providers.base import FetchResult

        class BadProvider(MockProvider):
            def fetch(self, at=None):
                return FetchResult(people=99999, raw="oops", detail="坏数据")

        with temp_dir() as td:
            cfg = make_cfg(td)
            conn = db.connect(cfg.resolve_db())
            db.init_db(conn)
            outcome = collect_once(cfg, conn, BadProvider(cfg), quiet_logger())
            self.assertFalse(outcome.ok)
            self.assertEqual(db.count_between(conn, cfg.store.id, 0, 2**31), 0)
            self.assertIsNotNone(db.last_error(conn, cfg.store.id))
            conn.close()


class TestWebApi(unittest.TestCase):
    def test_endpoints(self):
        from datetime import datetime

        from gymflow.stats import summarize
        from gymflow.tz import get_tz
        from gymflow.webapp import make_handler

        with temp_dir() as td:
            cfg = make_cfg(td)
            conn = db.connect(cfg.resolve_db())
            db.init_db(conn)
            db.bulk_save(
                conn,
                [
                    (cfg.store.id, FIXED_TS + i * 300, FIXED_TS + i * 300, v, "x")
                    for i, v in enumerate([10, 55, 30])
                ],
            )
            date_str = datetime.fromtimestamp(FIXED_TS, get_tz("Asia/Shanghai")).strftime("%Y-%m-%d")
            summary = summarize(conn, cfg, date_str)
            self.assertEqual(summary["peak"], 55)
            self.assertEqual(summary["avg"], 31.7)
            conn.close()

            httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cfg, ROOT / "web", quiet_logger()))
            port = httpd.server_address[1]
            threading.Thread(target=httpd.serve_forever, daemon=True).start()
            try:
                from gymflow.net import local_json

                base = "http://127.0.0.1:%d" % port
                meta = local_json(base + "/api/meta")
                self.assertTrue(meta["ok"])
                self.assertIn("store", meta)

                payload = local_json(base + "/api/summary?date=" + date_str)
                self.assertEqual(payload["summary"]["peak"], 55)
                self.assertEqual(payload["live"]["people"], 30)

                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                html = opener.open(base + "/", timeout=5).read().decode("utf-8")
                self.assertIn("人流", html)
            finally:
                httpd.shutdown()
                httpd.server_close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
