"""SQLite 连接与建表。

设计要点：
- 写入与查询都通过短连接，每次请求一个连接（FastAPI 依赖注入）。
- 清单报送在单事务内完成，成环时整体回滚，旧状态不变。
- 查询在单个连接（单个 WAL 快照）内完成，保证同一已提交状态、不重读原清单。
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from fastapi import Request
from typing_extensions import Annotated
from fastapi import Depends

DB_PATH = Path(os.environ.get("COREBOX_DB", "/data/corebox.db"))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)

import sqlite3  # noqa: E402

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

-- 每份报送清单（同一钻孔下清单号唯一）
CREATE TABLE IF NOT EXISTS manifests (
    id          INTEGER PRIMARY KEY,
    borehole_id TEXT NOT NULL,
    manifest_no TEXT NOT NULL,
    box_count   INTEGER NOT NULL,          -- 去重后的箱数
    updated_at  TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE (borehole_id, manifest_no)
);

-- 清单原始内容（仅留档；查位不读此表）
CREATE TABLE IF NOT EXISTS manifest_entries (
    id          INTEGER PRIMARY KEY,
    manifest_id INTEGER NOT NULL REFERENCES manifests(id) ON DELETE CASCADE,
    seq         INTEGER NOT NULL,          -- 去重后由浅到深的序号（从 1 起）
    box_no      TEXT NOT NULL
);

-- 现行状态：该钻孔所有现行清单合并后的箱子（同孔同箱号仅一行）
CREATE TABLE IF NOT EXISTS current_boxes (
    id          INTEGER PRIMARY KEY,
    borehole_id TEXT NOT NULL,
    box_no      TEXT NOT NULL,
    UNIQUE (borehole_id, box_no)
);

-- 现行状态：合并后的先后关系（边），边源自具体清单
CREATE TABLE IF NOT EXISTS current_relations (
    id          INTEGER PRIMARY KEY,
    borehole_id TEXT NOT NULL,
    src_box     TEXT NOT NULL,
    dst_box     TEXT NOT NULL,
    manifest_no TEXT NOT NULL,
    UNIQUE (borehole_id, src_box, dst_box, manifest_no)
);

CREATE INDEX IF NOT EXISTS idx_relations_bh ON current_relations(borehole_id);
CREATE INDEX IF NOT EXISTS idx_boxes_bh ON current_boxes(borehole_id);
"""


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH, timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def init_db() -> None:
    conn = connect()
    try:
        conn.executescript(SCHEMA)
    finally:
        conn.close()


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


DbConn = Annotated[sqlite3.Connection, Depends(get_conn)]
