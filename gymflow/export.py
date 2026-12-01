"""导出 CSV：给 Excel 用，所以带 BOM，双击不乱码。"""

from __future__ import annotations

import csv
import time
from pathlib import Path

from gymflow import db
from gymflow.util import fmt_ts


def export_csv(conn, cfg, path: str | Path | None = None, start_ts: int = 0, end_ts: int | None = None) -> Path:
    end_ts = end_ts or int(time.time()) + 1
    out = Path(path).expanduser() if path else cfg.resolve_path("data/export.csv")
    out.parent.mkdir(parents=True, exist_ok=True)

    rows = db.series(conn, cfg.store.id, start_ts, end_ts)
    with out.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.writer(fh)
        writer.writerow(["日期时间", "星期", "店内人数", "时间戳"])
        weekday_names = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        from datetime import datetime

        from gymflow.tz import get_tz

        tz = get_tz(cfg.timezone)
        for r in rows:
            dt = datetime.fromtimestamp(r["bucket_ts"], tz)
            writer.writerow(
                [
                    dt.strftime("%Y-%m-%d %H:%M"),
                    weekday_names[dt.weekday()],
                    int(r["people"]),
                    int(r["bucket_ts"]),
                ]
            )
    return out


__all__ = ["export_csv"]
