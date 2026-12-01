"""命令行入口：python -m gymflow <命令>"""

from __future__ import annotations

import argparse
import shutil
import sys
import time

from gymflow import __version__, db
from gymflow.config import (
    DEFAULT_CONFIG_NAME,
    EXAMPLE_CONFIG_NAME,
    ConfigError,
    load_config,
)
from gymflow.collector import collect_once
from gymflow.providers import ProviderError, build_provider
from gymflow.providers.mock import MockProvider
from gymflow.util import bucket_ts, setup_logging, today_str


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gymflow",
        description="记录健身房实时人数，存本地 SQLite，出一张折线图。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""常用流程：
  python -m gymflow init        生成配置文件
  python -m gymflow check       验证接口能不能取到人数
  python -m gymflow run         开始每 5 分钟采集（常驻）
  python -m gymflow serve       打开本地看板
""",
    )
    p.add_argument("--config", help="配置文件路径，默认 ./config.toml")
    p.add_argument("--db", help="临时指定数据库文件（覆盖配置里的 db_path）")
    p.add_argument("-v", "--verbose", action="store_true", help="输出调试日志")
    p.add_argument("--version", action="version", version=f"gymflow {__version__}")

    sub = p.add_subparsers(dest="command", metavar="命令")

    sp = sub.add_parser("init", help="生成配置文件（已存在则跳过）")
    sp.add_argument("--force", action="store_true", help="覆盖已存在的配置")
    sp.add_argument("--db", dest="db_opt", help="临时指定数据库文件")

    sub.add_parser("check", help="请求一次并把诊断信息全打印出来，不落库")

    sub.add_parser("collect", help="采集一次并落库")

    sp = sub.add_parser("run", help="常驻定时采集")
    sp.add_argument("--max-ticks", type=int, default=None, help="采几次后退出（调试用）")

    sp = sub.add_parser("demo", help="灌入模拟数据，用来看图表效果")
    sp.add_argument("--days", type=int, default=7, help="灌几天，默认 7")
    sp.add_argument("--db", dest="db_opt", help="临时指定数据库文件")

    sp = sub.add_parser("stats", help="终端里看统计报表")
    sp.add_argument("--date", help="指定日期 YYYY-MM-DD，默认今天")
    sp.add_argument("--days", type=int, default=7, help="报表里带几天对比")

    sp = sub.add_parser("export", help="导出 CSV")
    sp.add_argument("--date", help="指定日期，默认导出全部")
    sp.add_argument("--out", help="输出路径，默认 data/export.csv")

    sp = sub.add_parser("serve", help="启动本地看板")
    sp.add_argument("--port", type=int, default=8787, help="端口，默认 8787")
    sp.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")

    sp = sub.add_parser("reset", help="清空当前门店的所有数据")
    sp.add_argument("--yes", action="store_true", help="确认删除，不加会二次询问")
    sp.add_argument("--db", dest="db_opt", help="临时指定数据库文件")

    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    logger = setup_logging(args.verbose)

    if args.verbose:
        from gymflow.tz import tzdata_available

        if not tzdata_available():
            logger.info("提示：本机未安装 tzdata，时区按固定偏移处理（pip install tzdata 可消除）")

    if not args.command:
        parser.print_help()
        return 0

    if args.command == "init":
        return cmd_init(args, logger)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"\n[配置有误] {exc}\n", file=sys.stderr)
        return 2

    db_override = getattr(args, "db_opt", None) or args.db
    try:
        if args.command == "check":
            return cmd_check(cfg, logger)
        if args.command == "collect":
            return cmd_collect(cfg, logger, db_override)
        if args.command == "run":
            return cmd_run(cfg, logger, args.max_ticks, db_override)
        if args.command == "demo":
            return cmd_demo(cfg, logger, args.days, db_override)
        if args.command == "stats":
            return cmd_stats(cfg, logger, args.date, args.days, db_override)
        if args.command == "export":
            return cmd_export(cfg, logger, args.date, args.out, db_override)
        if args.command == "serve":
            return cmd_serve(cfg, logger, args.port, not args.no_browser, db_override)
        if args.command == "reset":
            return cmd_reset(cfg, logger, args.yes, db_override)
    except ProviderError as exc:
        print(f"\n[取数失败] {exc}\n", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\n已中断")
        return 130

    parser.print_help()
    return 0


# ---------------------------------------------------------------- 各命令


def cmd_init(args, logger) -> int:
    from pathlib import Path

    target = Path(args.config or DEFAULT_CONFIG_NAME).resolve()
    template = Path(__file__).resolve().parent.parent / EXAMPLE_CONFIG_NAME

    if target.exists() and not args.force:
        logger.info("配置已存在，跳过：%s", target)
        logger.info("想重新生成加 --force（会覆盖，记得先备份 token）")
    else:
        if not template.is_file():
            logger.error("找不到模板 %s", template)
            return 2
        shutil.copyfile(template, target)
        logger.info("已生成配置：%s", target)

    for d in ("data",):
        (target.parent / d).mkdir(parents=True, exist_ok=True)

    logger.info("")
    logger.info("下一步：")
    logger.info("  python -m gymflow demo     灌一批模拟数据看效果")
    logger.info("  python -m gymflow run      开始真实采集（记得先改 config.toml）")
    return 0


def _pad_label(text: str, width: int = 16) -> str:
    """按终端显示宽度补齐（中文占 2 列），让后面的值对齐。"""
    shown = sum(2 if ord(ch) > 127 else 1 for ch in text)
    return text + " " * max(1, width - shown)


def cmd_check(cfg, logger) -> int:
    provider = build_provider(cfg)
    logger.info("门店：%s（%s）", cfg.store.name, cfg.store.id)
    logger.info("数据源：%s", provider.name)

    if provider.name == "mock":
        result = provider.fetch()
        logger.info("\n模拟数据源，当前人数：%d", result.people)
        logger.info("想接真实接口：把 config.toml 里 provider.kind 改成 \"http_api\" 并填 url / headers")
        return 0

    logger.info("URL：%s %s", cfg.provider.method, cfg.provider.url)
    logger.info("解析：%s = %s", cfg.provider.parse.mode, cfg.provider.parse.path
                if cfg.provider.parse.mode == "json_path" else cfg.provider.parse.regex)
    logger.info("")
    report = provider.probe()

    for key, label in (
        ("status", "HTTP 状态"),
        ("elapsed_ms", "耗时(ms)"),
        ("bytes", "响应大小"),
        ("people", "解析到的人数"),
        ("detail", "命中位置"),
        ("error", "错误"),
        ("body", "响应片段"),
    ):
        if key in report and report[key] not in (None, ""):
            logger.info("  %s %s", _pad_label(label), report[key])
    logger.info("")

    if report.get("ok"):
        logger.info("✓ 接口可用，人数 = %s", report.get("people"))
        logger.info("  接下来：python -m gymflow collect   落一条看效果")
        return 0

    logger.error("✗ 取数失败，按上面的错误逐条排查")
    if report.get("status") == 401:
        logger.error("  → token 过期了，回小程序重新抓一次，整行替换 config.toml 里的 Authorization")
    return 1


def cmd_collect(cfg, logger, db_override) -> int:
    conn = db.connect(cfg.resolve_db(db_override))
    db.init_db(conn)
    try:
        provider = build_provider(cfg)
        outcome = collect_once(cfg, conn, provider, logger)
    finally:
        conn.close()
    if outcome.ok:
        logger.info("已写入 %s，当前 %d 人", cfg.store.name, outcome.people or 0)
        return 0
    return 1


def cmd_run(cfg, logger, max_ticks, db_override) -> int:
    from gymflow.scheduler import run

    conn = db.connect(cfg.resolve_db(db_override))
    db.init_db(conn)
    try:
        provider = build_provider(cfg)
        return run(cfg, conn, provider, logger, max_ticks=max_ticks)
    finally:
        conn.close()


def cmd_demo(cfg, logger, days: int, db_override) -> int:
    db_path = cfg.resolve_db(db_override)
    conn = db.connect(db_path)
    db.init_db(conn)

    provider = MockProvider(cfg)
    interval = cfg.interval_seconds
    end = bucket_ts(int(time.time()), interval)
    start = end - max(1, days) * 86400

    rows = []
    ts = start
    while ts <= end:
        result = provider.fetch(at=ts)
        rows.append((cfg.store.id, ts, ts + 2, result.people, result.raw))
        ts += interval

    try:
        n = db.bulk_save(conn, rows)
    finally:
        conn.close()

    logger.info("已生成 %d 条模拟数据（%d 天 × 每天 %d 条）", n, days, 86400 // interval)
    logger.info("数据库：%s", db_path)
    logger.info("")
    logger.info("看图表：python -m gymflow serve")
    logger.info("清掉模拟数据：python -m gymflow reset")
    return 0


def cmd_stats(cfg, logger, date_str, days, db_override) -> int:
    from gymflow.stats import daily_rollup, live_state, render_console, summarize

    conn = db.connect(cfg.resolve_db(db_override))
    db.init_db(conn)
    try:
        date_str = date_str or today_str(cfg.timezone)
        summary = summarize(conn, cfg, date_str)
        rollup = daily_rollup(conn, cfg, date_str, max(1, days))
        live = live_state(conn, cfg)
        print(render_console(cfg, summary, rollup))

        last_err = db.last_error(conn, cfg.store.id)
        if last_err:
            from gymflow.util import fmt_ts

            logger.warning(
                "最近一次失败：%s  %s",
                fmt_ts(int(last_err["occurred_at"]), cfg.timezone, "%m-%d %H:%M:%S"),
                last_err["message"][:160],
            )
        if live["stale"] and live["people"] is not None:
            logger.warning("注意：最新数据已经是 %s 前的了，采集器可能没在跑", 
                           f"{live['age_seconds'] // 60} 分钟")
    finally:
        conn.close()
    return 0


def cmd_export(cfg, logger, date_str, out, db_override) -> int:
    from gymflow.export import export_csv
    from gymflow.util import day_bounds

    conn = db.connect(cfg.resolve_db(db_override))
    db.init_db(conn)
    try:
        if date_str:
            start, end = day_bounds(date_str, cfg.timezone)
            path = export_csv(conn, cfg, out, start, end)
        else:
            path = export_csv(conn, cfg, out)
    finally:
        conn.close()
    logger.info("已导出：%s", path)
    return 0


def cmd_serve(cfg, logger, port, open_browser, db_override) -> int:
    from gymflow.webapp import serve

    if db_override:
        cfg.db_path = str(cfg.resolve_db(db_override))
    return serve(cfg, logger, port=port, open_browser=open_browser)


def cmd_reset(cfg, logger, assume_yes, db_override) -> int:
    db_path = cfg.resolve_db(db_override)
    if not db_path.exists():
        logger.info("数据库不存在，无需清理：%s", db_path)
        return 0

    if not assume_yes:
        answer = input(f"这会删掉 {cfg.store.name} 的全部采样和错误记录，确定吗？输入 yes 继续：")
        if answer.strip().lower() != "yes":
            logger.info("已取消")
            return 0

    conn = db.connect(db_path)
    db.init_db(conn)
    try:
        samples, errors = db.purge_store(conn, cfg.store.id)
    finally:
        conn.close()
    logger.info("已清空 %d 条采样、%d 条错误记录", samples, errors)
    return 0


if __name__ == "__main__":
    sys.exit(main())
