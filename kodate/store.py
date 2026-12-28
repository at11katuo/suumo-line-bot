"""kodate.db の kodate_listings テーブルの読み書き。"""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import asdict, fields
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from kodate.config import DB_PATH
from kodate.normalize import KodateListing

_DETAIL_COLUMNS = ("structure", "bcr", "far", "zoning", "land_right", "road_access", "remarks")
_LIST_COLUMNS = tuple(
    f.name for f in fields(KodateListing) if f.name not in ("url", *_DETAIL_COLUMNS)
)


def _connect(db_path: Optional[Path]) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS kodate_listings (
            url               TEXT PRIMARY KEY,
            name              TEXT,
            price_man         INTEGER,   -- 万円
            land_area         REAL,      -- ㎡
            building_area     REAL,      -- ㎡
            built_ym          TEXT,      -- YYYY-MM
            structure         TEXT,
            address           TEXT,
            city              TEXT,
            oaza              TEXT,      -- 地価との照合キー
            station           TEXT,
            walk_min          INTEGER,
            bcr               REAL,      -- 建ぺい率 %
            far               REAL,      -- 容積率 %
            zoning            TEXT,      -- 用途地域（原文）
            land_right        TEXT,
            road_access       TEXT,      -- 私道負担・道路（原文）
            remarks           TEXT,      -- 「ラベル: 値」の改行区切り（原文）
            first_seen        TEXT,
            last_seen         TEXT,
            detail_fetched_at TEXT       -- 詳細ページを取得できた日時。未取得なら NULL
        )
    """)
    return conn


def save_list_items(
    listings: Iterable[KodateListing], now: datetime, db_path: Optional[Path] = None,
) -> None:
    """一覧の項目を保存する。既存行の first_seen と詳細ページの項目は残す。"""
    columns = ("url", *_LIST_COLUMNS, "first_seen", "last_seen")
    updates = ", ".join(f"{c} = excluded.{c}" for c in (*_LIST_COLUMNS, "last_seen"))
    stamp = now.isoformat(timespec="seconds")
    with closing(_connect(db_path)) as conn, conn:
        conn.executemany(
            f"INSERT INTO kodate_listings ({', '.join(columns)}) "
            f"VALUES ({', '.join('?' * len(columns))}) "
            f"ON CONFLICT(url) DO UPDATE SET {updates}",
            [
                (x.url, *(getattr(x, c) for c in _LIST_COLUMNS), stamp, stamp)
                for x in listings
            ],
        )


def save_detail(listing: KodateListing, now: datetime, db_path: Optional[Path] = None) -> None:
    """詳細ページの項目を、一覧の項目が保存済みの行に書く。"""
    values = asdict(listing)
    assignments = ", ".join(f"{c} = ?" for c in (*_DETAIL_COLUMNS, "detail_fetched_at"))
    with closing(_connect(db_path)) as conn, conn:
        cursor = conn.execute(
            f"UPDATE kodate_listings SET {assignments} WHERE url = ?",
            (*(values[c] for c in _DETAIL_COLUMNS), now.isoformat(timespec="seconds"), listing.url),
        )
        if cursor.rowcount != 1:
            raise ValueError(f"一覧が未保存の物件です: {listing.url}")


def load_detailed(db_path: Optional[Path] = None) -> dict[str, KodateListing]:
    """詳細ページを取得済みの物件を {url: KodateListing} で返す。"""
    if not (db_path or DB_PATH).exists():
        return {}
    names = [f.name for f in fields(KodateListing)]
    with closing(_connect(db_path)) as conn:
        rows = conn.execute(
            f"SELECT {', '.join(names)} FROM kodate_listings WHERE detail_fetched_at IS NOT NULL"
        ).fetchall()
    return {row["url"]: KodateListing(**dict(row)) for row in rows}
