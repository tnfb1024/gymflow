"""采集一次：请求 → 校验 → 解析 → 落库。

所有失败都收敛成 CollectOutcome，由调用方决定怎么表现；
失败一定会写进 collect_error 表 —— 因为人数是快照，错过就永远补不回来，
"哪段时间没数据"必须能事后查清。
"""

from __future__ import annotations

import time
from dataclasses import dataclass

from gymflow import db
from gymflow.util import bucket_ts, fmt_ts, parse_number


@dataclass(slots=True)
class CollectOutcome:
    ok: bool
    bucket: int
    sampled_at: int
    people: int | None = None
    action: str = "failed"      # inserted | updated | failed
    message: str = ""
    duration_ms: int = 0


def collect_once(cfg, conn, provider, logger) -> CollectOutcome:
    sampled_at = int(time.time())
    from gymflow.schedule import effective_interval_seconds

    bucket = bucket_ts(sampled_at, effective_interval_seconds(cfg, sampled_at))
    t0 = time.monotonic()

    try:
        result = provider.fetch()
        people = parse_number(result.people)

        if people < 0:
            raise ValueError(f"人数为负：{people}")
        if people > cfg.max_people:
            raise ValueError(
                f"人数 {people} 超过上限 {cfg.max_people}，像是解析到了别的数字"
                f"（原始响应：{result.raw[:120]}）"
            )

        action = db.save_sample(
            conn, cfg.store.id, bucket, sampled_at, people, result.raw
        )
        duration_ms = int((time.monotonic() - t0) * 1000)
        conn.execute(
            "INSERT INTO meta (key, value) VALUES ('last_success_at', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(sampled_at),),
        )
        conn.commit()
        logger.info(
            "%s  采集成功：当前 %d 人  [%s]",
            fmt_ts(bucket, cfg.timezone, "%H:%M"),
            people,
            "新增" if action == "inserted" else "覆盖",
        )
        return CollectOutcome(
            ok=True,
            bucket=bucket,
            sampled_at=sampled_at,
            people=people,
            action=action,
            message=result.detail,
            duration_ms=duration_ms,
        )

    except Exception as exc:  # noqa: BLE001 - 采集失败不该让进程退出
        duration_ms = int((time.monotonic() - t0) * 1000)
        message = f"{type(exc).__name__}: {exc}"
        db.record_error(conn, cfg.store.id, sampled_at, message, duration_ms)
        logger.error(
            "%s  采集失败：%s",
            fmt_ts(sampled_at, cfg.timezone, "%H:%M"),
            message,
        )
        return CollectOutcome(
            ok=False,
            bucket=bucket,
            sampled_at=sampled_at,
            action="failed",
            message=message,
            duration_ms=duration_ms,
        )
