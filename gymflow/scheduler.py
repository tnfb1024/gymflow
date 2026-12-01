"""定时调度：把「该几点采一次」做对。

要点：
  1. 对齐到整分钟网格（00:00 / 00:10 / 00:20），数据点整齐；
  2. 每一轮重新算下一次，机器休眠、时钟跳变后能自动纠正；
  3. 白天密、夜里稀（默认 10 分钟 / 60 分钟），凌晨没人时不空转；
  4. 单次失败不退出，连续失败会大声报警（那段时间的数据永久丢了）。
"""

from __future__ import annotations

import time

from gymflow import db
from gymflow.collector import CollectOutcome, collect_once
from gymflow.schedule import effective_interval_minutes, next_tick
from gymflow.util import fmt_ts, human_duration


def run(cfg, conn, provider, logger, max_ticks: int | None = None) -> int:
    failures = 0
    ticks = 0
    successes = 0

    logger.info("=" * 58)
    logger.info(" 门店      %s（%s）", cfg.store.name, cfg.store.id)
    logger.info(" 数据源    %s", provider.name)
    if cfg.night_interval_minutes > 0:
        logger.info(
            " 采集节奏  白天每 %d 分钟，%02d:00-%02d:00 每 %d 分钟",
            cfg.interval_minutes,
            cfg.night_start_hour,
            cfg.night_end_hour,
            cfg.night_interval_minutes,
        )
    else:
        logger.info(" 采集节奏  每 %d 分钟一次", cfg.interval_minutes)
    logger.info(" 数据库    %s", cfg.resolve_db())
    logger.info("=" * 58)

    try:
        while True:
            target = next_tick(cfg, time.time())
            wait = target - time.time()
            if wait > 0:
                logger.debug("下一次采集 %s", fmt_ts(target, cfg.timezone, "%H:%M:%S"))
                time.sleep(wait + 0.3)

            outcome = collect_once(cfg, conn, provider, logger)
            ticks += 1
            if outcome.ok:
                successes += 1
                failures = 0
            else:
                failures += 1
                gap = human_duration(failures * effective_interval_minutes(cfg, int(time.time())) * 60)
                if failures == 3:
                    logger.error(
                        "!!! 已连续 %d 次采集失败，这 %s 的数据会永久缺失，检查网络或接口", failures, gap
                    )
                elif failures > 3 and failures % 12 == 0:
                    logger.error("!!! 仍连续失败 %d 次，累计缺失约 %s", failures, gap)

            if max_ticks is not None and ticks >= max_ticks:
                logger.info("已采集 %d 轮（成功 %d），按参数退出", ticks, successes)
                break
    except KeyboardInterrupt:
        logger.info("收到 Ctrl+C，停止采集。本轮共 %d 次，成功 %d 次", ticks, successes)
    finally:
        try:
            db.set_meta(conn, "last_run_at", str(int(time.time())))
        except Exception:  # noqa: BLE001
            pass
    return 0 if failures == 0 else 1


__all__ = ["run", "CollectOutcome"]
