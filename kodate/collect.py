"""
一覧の取得 → 正規化 → 絞り込み → 詳細ページの取得 → 1戸ごとの判定、までを通しで行う。

    python -m kodate.collect             # 保存しない。詳細ページは3件だけ試す
    python -m kodate.collect --write     # kodate.db に保存する。未取得の詳細をすべて取る
"""

from __future__ import annotations

import argparse
import logging
import time
from collections import Counter
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Optional

import requests

from detail_fetcher import _build_label_map
from kodate import store
from kodate.evaluator_kodate import FAIL, evaluate
from kodate.exclusions import check
from kodate.house import House, group_by_house
from kodate.land_price import get_land_prices
from kodate.normalize import KodateListing, add_detail, normalize_list_item
from kodate.notify_kodate import build_house_text
from kodate.suumo_kodate import CityResult, scrape_all
from scraper import fetch_page

DETAIL_INTERVAL_SEC = 4.0
MAX_DETAILS_PER_RUN = 100   # 安全上限。残りは次回の実行で取る（2026-12時点の対象は58件）
DRY_RUN_DETAILS = 3


@dataclass(frozen=True)
class Collected:
    city_results: list[CityResult]
    listings: list[KodateListing]   # 一覧の全掲載
    houses: list[House]             # 判定した家（不合格も含む）
    pending: list[KodateListing]    # 詳細ページをまだ取れておらず、判定を保留した掲載


def collect(
    *, dry_run: bool = True, db_path: Optional[Path] = None, csv_path: Optional[Path] = None,
    detail_interval_sec: float = DETAIL_INTERVAL_SEC,
) -> Collected:
    city_results = scrape_all()
    if not any(r.listings for r in city_results):
        raise RuntimeError("SUUMOの一覧を1件も取得できませんでした（前回のデータは上書きしません）")
    if not dry_run:
        # 後の処理（地価の取得・詳細ページ・判定）が失敗しても取得した一覧を失わないよう、
        # 何よりも先に保存する。順序を変えないこと。
        store.save_csv(city_results, csv_path)
    listings = [normalize_list_item(raw) for r in city_results for raw in r.listings]
    if not dry_run:
        store.save_list_items(listings, datetime.now(), db_path)
    prices = {p.city_name: p for p in get_land_prices(dry_run=dry_run, db_path=db_path).values()}

    known = store.load_detailed(db_path)
    limit = DRY_RUN_DETAILS if dry_run else MAX_DETAILS_PER_RUN
    detailed: dict[str, KodateListing] = {}
    unread: set[str] = set()
    requested = 0
    for x in listings:
        if x.url in known:
            detailed[x.url] = _with_known_detail(x, known[x.url])
            continue
        if evaluate([x], prices[x.city]).verdict == FAIL:
            continue   # 詳細ページを読んでも合格しない
        result = None
        if requested < limit:
            if requested:
                time.sleep(detail_interval_sec)
            requested += 1
            result = _fetch_detail(x)
        if result is None:
            unread.add(x.url)
            continue
        if not dry_run:
            # 途中で止まっても取得済みの分が残るよう、1件ごとに保存する
            store.save_detail(result, datetime.now(), db_path)
        detailed[x.url] = result

    # 掲載が終わったものも含め、同じ家について過去に読んだ記載はすべて根拠に使う
    notes_by_house = group_by_house({**known, **detailed}.values())
    houses, pending = [], []
    for key, ads in group_by_house(listings).items():
        notes = notes_by_house.get(key)
        if notes is None and any(x.url in unread for x in ads):
            pending += ads
            continue
        # 先頭の掲載のURLを通知に載せる。安い順、同額なら制限を詳しく書いている順にして、
        # 要確認の根拠をリンク先で確かめられるようにする
        ads = sorted(
            (detailed.get(x.url, x) for x in ads),
            key=lambda x: (x.price_man is None, x.price_man or 0,
                           x.url not in detailed, -len(check(x).flags), x.url),
        )
        houses.append(House(key, tuple(ads), evaluate(ads, prices[ads[0].city], notes)))
    if not dry_run:
        store.save_evaluations(houses, datetime.now(), db_path)
    return Collected(city_results, listings, houses, pending)


def _with_known_detail(listing: KodateListing, known: KodateListing) -> KodateListing:
    """価格などは今回の一覧の値を使い、詳細ページの項目だけ保存済みの値を使う。"""
    return replace(listing, **{c: getattr(known, c) for c in store.DETAIL_COLUMNS})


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
    verdicts = Counter(h.evaluation.verdict for h in result.houses)
    for house in result.houses:
        if house.evaluation.verdict != FAIL:
            print("\n" + build_house_text(house))
    print(f"\n一覧{len(result.listings)}件 / {len(result.houses)}戸を判定 {dict(verdicts)} / "
          f"判定保留{len(result.pending)}件" + ("" if args.write else "\n[dry_run] DBには保存していません"))


if __name__ == "__main__":
    main()
