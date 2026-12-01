"""SQLite 存储层。

只有两张业务表：
  sample        —— 每条 = 某个采集时刻店里有几个人
  collect_error —— 每次采集失败留下一行，用来事后解释"为什么这段没有数据"

时间段不可回溯，所以 sample 里每一次缺失都是永久损失；
collect_error 就是这份损失的账本。
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sample (
    store_id   TEXT    NOT NULL,
    bucket_ts  INTEGER NOT NULL,   -- 对齐到采集间隔的时刻（UTC 秒）
    sampled_at INTEGER NOT NULL,   -- 实际请求完成时刻（UTC 秒）
    people     INTEGER NOT NULL,   -- 当时店内人数
    raw        TEXT,               -- 原始响应，排查解析问题用
    PRIMARY KEY (store_id, bucket_ts)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS collect_error (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    store_id    TEXT    NOT NULL,
    occurred_at INTEGER NOT NULL,
    message     TEXT    NOT NULL,
    duration_ms INTEGER
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def connect(db_path: Path) -> sqlite3.Connection:
    """打开连接。每次采集开一个短连接，够用且不会锁库。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(_SCHEMA)
    conn.execute(
        "INSERT OR IGNORE INTO meta (key, value) VALUES ('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )
    conn.commit()


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()


def save_sample(
    conn: sqlite3.Connection,
    store_id: str,
    bucket: int,
    sampled_at: int,
    people: int,
    raw: str | None,
) -> str:
    """写入一条采样。同一时间桶重复写入会被覆盖（重启、补跑不会产生重复行）。"""
    existed = conn.execute(
        "SELECT 1 FROM sample WHERE store_id = ? AND bucket_ts = ?", (store_id, bucket)
    ).fetchone()
    conn.execute(
        "INSERT INTO sample (store_id, bucket_ts, sampled_at, people, raw) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(store_id, bucket_ts) DO UPDATE SET "
        "  sampled_at = excluded.sampled_at, "
        "  people = excluded.people, "
        "  raw = excluded.raw",
        (store_id, bucket, sampled_at, people, (raw or "")[:4000]),
    )
    conn.commit()
    return "updated" if existed else "inserted"


def bulk_save(conn: sqlite3.Connection, rows: list[tuple]) -> int:
    """批量写入 (store_id, bucket_ts, sampled_at, people, raw)，用于灌历史数据。"""
    if not rows:
        return 0
    conn.executemany(
        "INSERT INTO sample (store_id, bucket_ts, sampled_at, people, raw) "
        "VALUES (?, ?, ?, ?, ?) "
        "ON CONFLICT(store_id, bucket_ts) DO UPDATE SET "
        "  sampled_at = excluded.sampled_at, "
        "  people = excluded.people, "
        "  raw = excluded.raw",
        rows,
    )
    conn.commit()
    return len(rows)


def record_error(
    conn: sqlite3.Connection, store_id: str, occurred_at: int, message: str, duration_ms: int | None
) -> None:
    conn.execute(
        "INSERT INTO collect_error (store_id, occurred_at, message, duration_ms) VALUES (?, ?, ?, ?)",
        (store_id, occurred_at, message[:2000], duration_ms),
    )
    conn.commit()


def series(conn: sqlite3.Connection, store_id: str, start_ts: int, end_ts: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT bucket_ts, sampled_at, people FROM sample "
        "WHERE store_id = ? AND bucket_ts >= ? AND bucket_ts < ? "
        "ORDER BY bucket_ts",
        (store_id, start_ts, end_ts),
    ).fetchall()


def recent(conn: sqlite3.Connection, store_id: str, limit: int = 20) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT bucket_ts, sampled_at, people FROM sample "
        "WHERE store_id = ? ORDER BY bucket_ts DESC LIMIT ?",
        (store_id, limit),
    ).fetchall()


def latest(conn: sqlite3.Connection, store_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT bucket_ts, sampled_at, people FROM sample "
        "WHERE store_id = ? ORDER BY bucket_ts DESC LIMIT 1",
        (store_id,),
    ).fetchone()


def last_error(conn: sqlite3.Connection, store_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT occurred_at, message FROM collect_error WHERE store_id = ? "
        "ORDER BY occurred_at DESC LIMIT 1",
        (store_id,),
    ).fetchone()


def errors_between(conn: sqlite3.Connection, store_id: str, start_ts: int, end_ts: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM collect_error WHERE store_id = ? "
        "AND occurred_at >= ? AND occurred_at < ?",
        (store_id, start_ts, end_ts),
    ).fetchone()
    return int(row["n"])


def count_between(conn: sqlite3.Connection, store_id: str, start_ts: int, end_ts: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM sample WHERE store_id = ? AND bucket_ts >= ? AND bucket_ts < ?",
        (store_id, start_ts, end_ts),
    ).fetchone()
    return int(row["n"])


def first_and_last(conn: sqlite3.Connection, store_id: str) -> tuple[int | None, int | None]:
    row = conn.execute(
        "SELECT MIN(bucket_ts) AS lo, MAX(bucket_ts) AS hi FROM sample WHERE store_id = ?",
        (store_id,),
    ).fetchone()
    return (row["lo"], row["hi"]) if row else (None, None)


def distinct_dates(conn: sqlite3.Connection, store_id: str, tz_offset_seconds: int) -> list[str]:
    """返回有数据的所有日期（按本地时区偏移换算）。"""
    rows = conn.execute(
        "SELECT DISTINCT date(bucket_ts + ?, 'unixepoch') AS d FROM sample "
        "WHERE store_id = ? ORDER BY d DESC",
        (tz_offset_seconds, store_id),
    ).fetchall()
    return [r["d"] for r in rows]


def purge_store(conn: sqlite3.Connection, store_id: str) -> tuple[int, int]:
    n1 = conn.execute("SELECT COUNT(*) AS n FROM sample WHERE store_id = ?", (store_id,)).fetchone()["n"]
    n2 = conn.execute(
        "SELECT COUNT(*) AS n FROM collect_error WHERE store_id = ?", (store_id,)
    ).fetchone()["n"]
    conn.execute("DELETE FROM sample WHERE store_id = ?", (store_id,))
    conn.execute("DELETE FROM collect_error WHERE store_id = ?", (store_id,))
    conn.commit()
    return int(n1), int(n2)


def stats_overview(conn: sqlite3.Connection) -> dict:
    row = conn.execute(
        "SELECT (SELECT COUNT(*) FROM sample) AS samples, "
        "       (SELECT COUNT(*) FROM collect_error) AS errors, "
        "       (SELECT MIN(bucket_ts) FROM sample) AS lo, "
        "       (SELECT MAX(bucket_ts) FROM sample) AS hi"
    ).fetchone()
    return dict(row)
