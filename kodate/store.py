"""kodate.db の物件（kodate_listings）と判定結果（kodate_evaluations）の読み書き。"""

from __future__ import annotations

import csv
import json
import sqlite3
from contextlib import closing
from dataclasses import asdict, fields
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from kodate.config import CSV_PATH, DB_PATH
from kodate.evaluator_kodate import Evaluation
from kodate.house import House
from kodate.normalize import KodateListing
from kodate.suumo_kodate import CityResult, RawListing

DETAIL_COLUMNS = ("structure", "bcr", "far", "zoning", "land_right", "road_access", "remarks")
_LIST_COLUMNS = tuple(
    f.name for f in fields(KodateListing) if f.name not in ("url", *DETAIL_COLUMNS)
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
    conn.execute("""
        CREATE TABLE IF NOT EXISTS kodate_evaluations (
            url               TEXT PRIMARY KEY,
            house_key         TEXT,      -- 同じ家の掲載で共通
            price_man         INTEGER,   -- 判定に使った価格（掲載の中で最安）
            land_area_used    REAL,      -- 判定に使った土地面積（㎡、道路部分を差引後）
            area_note         TEXT,      -- 差し引いた根拠の原文
            land_value_min    INTEGER,   -- 万円
            land_value_max    INTEGER,   -- 万円
            land_ratio        REAL,
            price_min_per_sqm INTEGER,   -- 円/㎡
            price_max_per_sqm INTEGER,
            price_source      TEXT,      -- 'oaza:矢野口(n=4)' / 'city_fallback:稲城市(n=26)'
            price_points      INTEGER,
            price_year        INTEGER,
            price_is_fallback INTEGER,
            verdict           TEXT,      -- 'pass' / 'needs_check' / 'fail'
            fail_reasons      TEXT,      -- JSON配列
            flags             TEXT,      -- JSON配列。{label, evidence}
            evaluated_at      TEXT
        )
    """)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS kodate_notifications (
            notify_key  TEXT PRIMARY KEY,   -- 家 + 判定種別 + 価格
            notified_at TEXT
        )
    """)
    return conn


def save_csv(city_results: Iterable[CityResult], csv_path: Optional[Path] = None) -> None:
    """取得した一覧を画面の文字列のまま保存する。書き終えてから置き換えるので途中で壊れない。"""
    path = csv_path or CSV_PATH
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=[x.name for x in fields(RawListing)])
        writer.writeheader()
        writer.writerows(asdict(x) for r in city_results for x in r.listings)
    temporary.replace(path)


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
    assignments = ", ".join(f"{c} = ?" for c in (*DETAIL_COLUMNS, "detail_fetched_at"))
    with closing(_connect(db_path)) as conn, conn:
        cursor = conn.execute(
            f"UPDATE kodate_listings SET {assignments} WHERE url = ?",
            (*(values[c] for c in DETAIL_COLUMNS), now.isoformat(timespec="seconds"), listing.url),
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


def save_evaluations(
    houses: Iterable[House], now: datetime, db_path: Optional[Path] = None,
) -> None:
    """判定結果を上書き保存する。1掲載1行で、同じ家の掲載には同じ結果が入る。"""
    columns = [f.name for f in fields(Evaluation)]
    stamp = now.isoformat(timespec="seconds")
    rows = []
    for house in houses:
        values = asdict(house.evaluation)
        for column in ("fail_reasons", "flags"):
            values[column] = json.dumps(values[column], ensure_ascii=False)
        rows += [(ad.url, house.key, *(values[c] for c in columns), stamp) for ad in house.ads]
    with closing(_connect(db_path)) as conn, conn:
        conn.executemany(
            f"INSERT OR REPLACE INTO kodate_evaluations "
            f"(url, house_key, {', '.join(columns)}, evaluated_at) "
            f"VALUES ({', '.join('?' * (len(columns) + 3))})",
            rows,
        )


def load_notified_keys(db_path: Optional[Path] = None) -> set[str]:
    if not (db_path or DB_PATH).exists():
        return set()
    with closing(_connect(db_path)) as conn:
        return {row[0] for row in conn.execute("SELECT notify_key FROM kodate_notifications")}


def mark_notified(keys: Iterable[str], now: datetime, db_path: Optional[Path] = None) -> None:
    """通知済みとして記録する。LINEの送信が成功した後にだけ呼ぶこと。"""
    stamp = now.isoformat(timespec="seconds")
    with closing(_connect(db_path)) as conn, conn:
        conn.executemany(
            "INSERT OR REPLACE INTO kodate_notifications VALUES (?, ?)", [(k, stamp) for k in keys],
        )
