#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""GitHub Actions 每 10 分钟跑一次：取一个数，追加到 docs/data/samples.csv。

刻意只用标准库：CI 里不用装依赖，跑得也快。

失败不退出非零（否则每天 144 封失败邮件），
但会在日志里打清楚原因；页面那边会根据最后一条数据的时间显示"数据可能中断"。
"""

import json
import sys
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CSV = ROOT / "docs" / "data" / "samples.csv"
CFG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
TZ = timezone(timedelta(hours=8))
HEADER = "time,people,source"


def fetch_value():
    url = CFG["url"]
    method = CFG.get("method", "GET").upper()
    headers = dict(CFG.get("headers") or {})
    body = CFG.get("body") or ""
    data = body.encode("utf-8") if method == "POST" else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=25) as resp:
        payload = json.loads(resp.read().decode("utf-8", "replace"))
    cur = payload
    for part in CFG["parse_path"].split("."):
        if isinstance(cur, list):
            cur = cur[int(part)]
        else:
            cur = cur[part]
    return int(round(float(cur)))


def read_rows():
    if not CSV.exists():
        return []
    rows = []
    for line in CSV.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line == HEADER:
            continue
        parts = line.split(",")
        if len(parts) >= 2:
            rows.append((parts[0], parts[1], parts[2] if len(parts) > 2 else "auto"))
    return rows


def write_rows(rows):
    CSV.parent.mkdir(parents=True, exist_ok=True)
    lines = [HEADER] + ["%s,%s,%s" % r for r in rows]
    CSV.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main():
    now = datetime.now(TZ)
    step = max(1, int(CFG.get("interval_minutes", 10)))
    slot = now.replace(minute=now.minute - now.minute % step, second=0, microsecond=0)
    stamp = slot.strftime("%Y-%m-%d %H:%M")

    try:
        people = fetch_value()
    except Exception as exc:  # noqa: BLE001
        print("抓取失败：%s: %s" % (type(exc).__name__, exc))
        print("（接口从 GitHub 的机器上可能连不上；本地跑一般是通的）")
        return 0

    rows = [(t, v, s) for t, v, s in read_rows() if t != stamp]
    rows.append((stamp, str(people), "auto"))
    rows.sort(key=lambda r: r[0])
    write_rows(rows)
    print("%s  %s 人，共 %d 条" % (stamp, people, len(rows)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
