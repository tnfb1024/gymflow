"""本地看板：一个只读的 HTTP 服务，页面 + JSON 接口。

刻意不引入 Flask/FastAPI —— 标准库够用，少一个依赖就少一个装不上的理由。
数据库连接按请求打开，天然线程安全。
"""

from __future__ import annotations

import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from gymflow import db
from gymflow.export import export_csv
from gymflow.stats import daily_rollup, hourly_profile, live_state, summarize
from gymflow.util import day_bounds, fmt_ts, today_str

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
}


def make_handler(cfg, web_dir: Path, logger):
    def fresh():
        """每个请求都重读一次 config.toml —— 改了设置不用重启看板。"""
        try:
            from gymflow.config import load_config

            if cfg.source_path:
                return load_config(cfg.source_path)
        except Exception:  # noqa: BLE001
            pass
        return cfg

    class Handler(BaseHTTPRequestHandler):
        server_version = "gymflow"

        # ---------------------------------------------------------- 路由

        def do_GET(self) -> None:  # noqa: N802 - 标准库命名
            parsed = urlparse(self.path)
            path = parsed.path.rstrip("/") or "/"
            query = parse_qs(parsed.query)

            try:
                if path == "/":
                    return self._serve_file(web_dir / "index.html")
                if path.startswith("/api/"):
                    return self._serve_api(path, query)
                return self._serve_file(web_dir / path.lstrip("/"))
            except BrokenPipeError:
                return
            except Exception as exc:  # noqa: BLE001
                logger.error("请求出错 %s：%s", self.path, exc)
                return self._json({"ok": False, "error": str(exc)}, status=500)

        # ---------------------------------------------------------- API

        def _serve_api(self, path: str, query: dict) -> None:
            cfg = fresh()
            conn = db.connect(cfg.resolve_db())
            try:
                date_str = (query.get("date") or [today_str(cfg.timezone)])[0]
                if path == "/api/meta":
                    dates = db.distinct_dates(
                        conn, cfg.store.id, _tz_offset(cfg.timezone)
                    )
                    return self._json(
                        {
                            "ok": True,
                            "store": {"id": cfg.store.id, "name": cfg.store.name},
                            "interval_minutes": cfg.interval_minutes,
                            "night_interval_minutes": cfg.night_interval_minutes,
                            "night_start_hour": cfg.night_start_hour,
                            "night_end_hour": cfg.night_end_hour,
                            "timezone": cfg.timezone,
                            "today": today_str(cfg.timezone),
                            "dates": dates,
                        }
                    )
                if path == "/api/summary":
                    return self._json(
                        {
                            "ok": True,
                            "summary": summarize(conn, cfg, date_str),
                            "live": live_state(conn, cfg),
                        }
                    )
                if path == "/api/series":
                    start, end = day_bounds(date_str, cfg.timezone)
                    rows = db.series(conn, cfg.store.id, start, end)
                    marks = {
                        int(r["bucket_ts"]): (r["raw"] or "")
                        for r in conn.execute(
                            "SELECT bucket_ts, raw FROM sample "
                            "WHERE store_id = ? AND bucket_ts >= ? AND bucket_ts < ?",
                            (cfg.store.id, start, end),
                        )
                    }

                    def source_of(ts):
                        raw = marks.get(int(ts), "")
                        if not raw:
                            return "api"
                        try:
                            data = json.loads(raw)
                        except Exception:  # noqa: BLE001
                            return "api"
                        if isinstance(data, dict):
                            if data.get("estimated"):
                                return "est"
                            if data.get("source") == "manual":
                                return "manual"
                        return "api"

                    points = [
                        {
                            "ts": int(r["bucket_ts"]),
                            "t": fmt_ts(r["bucket_ts"], cfg.timezone, "%H:%M"),
                            "v": int(r["people"]),
                            "src": source_of(r["bucket_ts"]),
                        }
                        for r in rows
                    ]
                    return self._json(
                        {
                            "ok": True,
                            "date": date_str,
                            "interval_minutes": cfg.interval_minutes,
                            "points": points,
                        }
                    )
                if path == "/api/daily":
                    days = int((query.get("days") or ["7"])[0])
                    return self._json(
                        {
                            "ok": True,
                            "rows": daily_rollup(conn, cfg, date_str, max(1, min(days, 60))),
                        }
                    )
                if path == "/api/hourly":
                    return self._json({"ok": True, "hours": hourly_profile(conn, cfg, date_str)})
                if path == "/api/recent":
                    limit = int((query.get("limit") or ["15"])[0])
                    rows = db.recent(conn, cfg.store.id, max(1, min(limit, 200)))
                    return self._json(
                        {
                            "ok": True,
                            "rows": [
                                {
                                    "t": fmt_ts(r["bucket_ts"], cfg.timezone, "%m-%d %H:%M"),
                                    "ts": int(r["bucket_ts"]),
                                    "v": int(r["people"]),
                                }
                                for r in rows
                            ],
                        }
                    )
                if path == "/api/export":
                    target = cfg.resolve_path("data/export.csv")
                    if date_str in ("all", ""):
                        export_csv(conn, cfg, target)
                    else:
                        start, end = day_bounds(date_str, cfg.timezone)
                        export_csv(conn, cfg, target, start, end)
                    payload = target.read_bytes()
                    self.send_response(200)
                    self.send_header("Content-Type", "text/csv; charset=utf-8")
                    self.send_header(
                        "Content-Disposition",
                        f'attachment; filename="gymflow-{date_str}.csv"',
                    )
                    self.send_header("Content-Length", str(len(payload)))
                    self.end_headers()
                    self.wfile.write(payload)
                    return
                return self._json({"ok": False, "error": "未知接口"}, status=404)
            finally:
                conn.close()

        # ---------------------------------------------------------- 工具

        def _json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _serve_file(self, file_path: Path) -> None:
            try:
                resolved = file_path.resolve()
                resolved.relative_to(web_dir.resolve())
            except (ValueError, OSError):
                return self._json({"ok": False, "error": "越界路径"}, status=403)
            if not resolved.is_file():
                return self._json({"ok": False, "error": "文件不存在"}, status=404)
            payload = resolved.read_bytes()
            self.send_response(200)
            self.send_header(
                "Content-Type",
                CONTENT_TYPES.get(resolved.suffix.lower(), "application/octet-stream"),
            )
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, fmt: str, *args) -> None:  # noqa: A003
            logger.debug("%s - %s", self.address_string(), fmt % args)

    return Handler


def _tz_offset(tz_name: str) -> int:
    from datetime import datetime

    from gymflow.tz import get_tz

    return int(datetime.now(get_tz(tz_name)).utcoffset().total_seconds())


def serve(cfg, logger, port: int = 8787, open_browser: bool = True) -> int:
    web_dir = cfg.resolve_path("web")
    if not (web_dir / "index.html").is_file():
        raise FileNotFoundError(f"找不到页面文件：{web_dir / 'index.html'}")

    db_path = cfg.resolve_db()
    conn = db.connect(db_path)
    db.init_db(conn)
    conn.close()

    handler = make_handler(cfg, web_dir, logger)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), handler)
    url = f"http://127.0.0.1:{port}/"

    logger.info("看板已启动：%s", url)
    logger.info("数据库：%s", db_path)
    logger.info("按 Ctrl+C 停止")

    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()

    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        logger.info("看板已停止")
    finally:
        httpd.server_close()
    return 0


__all__ = ["serve", "make_handler"]
