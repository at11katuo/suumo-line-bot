"""
一覧の取得 → 正規化 → 絞り込み → 詳細ページの取得、までを通しで行う。

    python -m kodate.collect             # 保存しない。詳細ページは3件だけ試す
    python -m kodate.collect --write     # kodate.db に保存する。未取得の詳細をすべて取る
"""

from __future__ import annotations

import argparse
import logging
import time
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests

from detail_fetcher import _build_label_map
from kodate import store
from kodate.evaluator_kodate import passes_numeric_criteria
from kodate.land_price import get_land_prices
from kodate.normalize import KodateListing, add_detail, normalize_list_item
from kodate.suumo_kodate import CityResult, scrape_all
from scraper import fetch_page

DETAIL_INTERVAL_SEC = 4.0
MAX_DETAILS_PER_RUN = 100   # 安全上限。残りは次回の実行で取る（2026-12時点の対象は58件）
DRY_RUN_DETAILS = 3


@dataclass(frozen=True)
class Collected:
    city_results: list[CityResult]
    listings: list[KodateListing]      # 一覧の全掲載
    candidates: list[KodateListing]    # 数値条件を満たし、詳細も取得できた物件
    pending: list[KodateListing]       # 数値条件を満たすが、詳細をまだ取れていない物件


def collect(
    *, dry_run: bool = True, db_path: Optional[Path] = None,
    detail_interval_sec: float = DETAIL_INTERVAL_SEC,
) -> Collected:
    prices = get_land_prices(dry_run=dry_run, db_path=db_path)
    city_results = scrape_all()
    listings = [normalize_list_item(raw) for r in city_results for raw in r.listings]
    if not dry_run:
        store.save_list_items(listings, datetime.now(), db_path)

    prices_by_city = {p.city_name: p for p in prices.values()}
    matched = [x for x in listings if passes_numeric_criteria(x, prices_by_city[x.city])]
    known = store.load_detailed(db_path)
    limit = DRY_RUN_DETAILS if dry_run else MAX_DETAILS_PER_RUN

    candidates, pending, requested = [], [], 0
    for listing in matched:
        if listing.url in known:
            candidates.append(_with_known_detail(listing, known[listing.url]))
            continue
        if requested >= limit:
            pending.append(listing)
            continue
        if requested:
            time.sleep(detail_interval_sec)
        requested += 1
        detailed = _fetch_detail(listing)
        if detailed is None:
            pending.append(listing)
            continue
        if not dry_run:
            # 途中で止まっても取得済みの分が残るよう、1件ごとに保存する
            store.save_detail(detailed, datetime.now(), db_path)
        candidates.append(detailed)
    return Collected(city_results, listings, candidates, pending)


def _with_known_detail(listing: KodateListing, known: KodateListing) -> KodateListing:
    """価格などは今回の一覧の値を使い、詳細ページの項目だけ保存済みの値を使う。"""
    return replace(listing, **{c: getattr(known, c) for c in store._DETAIL_COLUMNS})


def _fetch_detail(listing: KodateListing) -> Optional[KodateListing]:
    try:
        labels = _build_label_map(fetch_page(listing.url))
    except requests.RequestException as e:
        print(f"  [警告] 詳細ページの取得に失敗（次回再試行）: {e}", flush=True)
        return None
    if not any(label.startswith("土地の権利形態") for label in labels):
        # 掲載終了ページなどを「権利の記載なし」として保存しないため
        print(f"  [警告] 詳細ページに物件概要がない（次回再試行）: {listing.url}", flush=True)
        return None
    return add_detail(listing, labels)


def main() -> None:
    parser = argparse.ArgumentParser(description="SUUMO中古戸建の一覧と詳細を取得する")
    parser.add_argument("--write", action="store_true", help="kodate.db に保存する（既定は保存しない）")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    result = collect(dry_run=not args.write)
    for r in result.city_results:
        for problem in r.problems:
            print(f"[警告] {r.city_name}: {problem}")
    for x in result.candidates:
        print(f"\n{x.city}{x.oaza} {x.price_man}万円 土地{x.land_area}㎡ 建物{x.building_area}㎡ 築{x.built_ym}\n"
              f"  {x.url}\n"
              f"  建ぺい率{x.bcr} 容積率{x.far} / {x.zoning} / {x.land_right} / {x.structure} / 道路: {x.road_access}\n"
              f"  {(x.remarks or '備考なし').replace(chr(10), chr(10) + '  ')}")
    print(f"\n一覧{len(result.listings)}件 / 数値条件を満たし詳細取得済み{len(result.candidates)}件 / "
          f"詳細未取得{len(result.pending)}件" + ("" if args.write else "\n[dry_run] DBには保存していません"))


if __name__ == "__main__":
    main()
