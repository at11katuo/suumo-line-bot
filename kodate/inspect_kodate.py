"""
kodate.db の中身を確認する（読み取り専用。DBも通知も変更しない）。

    python -m kodate.inspect_kodate            # 件数の要約と、合格・要確認の家
    python -m kodate.inspect_kodate 矢野口      # 物件名・住所・URLに語を含む掲載の判定理由
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Optional

from kodate.config import DB_PATH

_JOIN = "kodate_listings l JOIN kodate_evaluations e USING (url)"


def summarize(conn: sqlite3.Connection) -> list[str]:
    count = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    lines = [
        f"掲載 {count('SELECT COUNT(*) FROM kodate_listings')}件"
        f"（詳細取得済み {count('SELECT COUNT(detail_fetched_at) FROM kodate_listings')}件）"
        f" / 通知済み {count('SELECT COUNT(*) FROM kodate_notifications')}件"
        f" / 最終取得 {count('SELECT MAX(last_seen) FROM kodate_listings')}",
    ]
    lines += [f"  {verdict}: {n}戸" for verdict, n in conn.execute(
        "SELECT verdict, COUNT(DISTINCT house_key) FROM kodate_evaluations GROUP BY verdict")]
    lines += [f"[{r['verdict']}] {r['house_key']} {r['price_man']}万円 比率{r['land_ratio']:.2f}"
              for r in conn.execute(
                  "SELECT DISTINCT house_key, verdict, price_man, land_ratio FROM kodate_evaluations "
                  "WHERE verdict != 'fail' ORDER BY verdict DESC, land_ratio DESC")]
    return lines


def explain(conn: sqlite3.Connection, word: str) -> list[str]:
    like = f"%{word}%"
    lines = []
    for r in conn.execute(
        f"SELECT l.*, e.* FROM {_JOIN} WHERE l.name LIKE ? OR l.address LIKE ? OR l.url LIKE ? "
        "ORDER BY e.verdict DESC, e.land_ratio DESC", (like, like, like),
    ):
        ratio = "不明" if r["land_ratio"] is None else f"{r['land_ratio']:.3f}"
        lines += [f"[{r['verdict']}] {r['address']} {r['price_man']}万円 土地{r['land_area']}㎡"
                  f"（判定{r['land_area_used']}㎡） 比率{ratio} {r['price_source']}", f"  {r['url']}"]
        lines += [f"  不合格: {x}" for x in json.loads(r["fail_reasons"])]
        lines += [f"  要確認: {x['label']}「{x['evidence']}」" for x in json.loads(r["flags"])]
    return lines or [f"「{word}」に一致する掲載はありません"]


def run(word: Optional[str], db_path: Path = DB_PATH) -> list[str]:
    if not db_path.exists():
        return [f"{db_path.name} がありません"]
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as conn:
        conn.row_factory = sqlite3.Row
        return explain(conn, word) if word else summarize(conn)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="kodate.db を確認する（読み取り専用）")
    parser.add_argument("word", nargs="?", help="物件名・住所・URLに含まれる語")
    print("\n".join(run(parser.parse_args().word)))
