"""
SUUMO 中古一戸建ての一覧を取得する。

使い方（DBにもファイルにも書かず、件数の照合結果を表示するだけ）:
    python -m kodate.suumo_kodate

検索URL（/jj/bukken/ichiran/JJ010FJ001/）は robots.txt で禁止されているため、
市別ページ（/chukoikkodate/tokyo/sc_*/）だけを使う。

この段階では画面の文字列をそのまま保持する。数値への変換はSTEP3で行う。
"""

from __future__ import annotations

import math
import re
import sys
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

from kodate.config import CITIES, City
from scraper import _extract_total_count, fetch_page, get_next_page_url

LIST_URL = "https://suumo.jp/chukoikkodate/tokyo/sc_{slug}/"
REQUEST_INTERVAL_SEC = 3.0
MAX_PAGES_PER_CITY = 20   # 安全上限（1ページ20件で400件）。2026-12時点の最多は府中市の9ページ


@dataclass(frozen=True)
class RawListing:
    """一覧の1掲載。取れなかった項目は None（推測で埋めない）。"""
    url: str
    city_code: str
    title: Optional[str]
    price: Optional[str]
    address: Optional[str]
    station: Optional[str]
    land_area: Optional[str]      # 「路地状部分」などの注記も含む原文
    building_area: Optional[str]
    floor_plan: Optional[str]
    built: Optional[str]


@dataclass(frozen=True)
class CityResult:
    city_code: str
    city_name: str
    total_count: Optional[int]    # 画面の総件数表示。読めなければ None
    listings: tuple[RawListing, ...]
    problems: tuple[str, ...]     # 取りこぼしの可能性がある理由。空なら全件取得

    @property
    def is_complete(self) -> bool:
        return not self.problems


def parse_list_page(soup: BeautifulSoup, city_code: str) -> list[RawListing]:
    results = []
    for card in soup.select("div.property_unit"):
        link = card.select_one("h2.property_unit-title a[href]")
        if link is None:
            continue
        fields: dict[str, str] = {}
        for dt in card.select("dt"):
            dd = dt.find_next_sibling("dd")
            if dd:
                fields[dt.get_text(strip=True)] = dd.get_text(strip=True)
        results.append(RawListing(
            # 掲載の同一性はURLで見るため、クエリ等を落として揃える
            url=re.sub(r"[?#].*$", "", urljoin("https://suumo.jp", link["href"])),
            city_code=city_code,
            title=link.get_text(strip=True) or None,
            price=fields.get("販売価格") or None,
            address=fields.get("所在地") or None,
            station=fields.get("沿線・駅") or None,
            land_area=fields.get("土地面積") or None,
            building_area=fields.get("建物面積") or None,
            floor_plan=fields.get("間取り") or None,
            built=fields.get("築年月") or None,
        ))
    return results


def scrape_city(city_code: str, city: City, interval_sec: float = REQUEST_INTERVAL_SEC) -> CityResult:
    """
    1つの市の全掲載を取得する。

    ページ数は1ページ目の「総件数 ÷ 実際の掲載数」で決める（1ページの件数が
    変わっても追随する）。総件数が読めないときは「次へ」がなくなるまで進む。
    途中で失敗しても取得済みの分は返し、不足の理由を problems に残す。
    """
    base = LIST_URL.format(slug=city.suumo_slug)
    found: dict[str, RawListing] = {}
    problems: list[str] = []
    total: Optional[int] = None
    pages: Optional[int] = None

    page = 1
    while True:
        try:
            soup = fetch_page(base if page == 1 else f"{base}?page={page}")
        except requests.RequestException as e:
            problems.append(f"{page}ページ目の取得に失敗: {e}")
            break
        listings = parse_list_page(soup, city_code)
        if page == 1:
            total = _extract_total_count(soup)
            if total is None:
                problems.append("総件数を読み取れない")
            elif listings:
                pages = math.ceil(total / len(listings))
        for listing in listings:
            found.setdefault(listing.url, listing)

        if not listings and total != 0:
            problems.append(f"{page}ページ目に掲載がない（ページ構造が変わった可能性）")
            break
        has_next = page < pages if pages is not None else bool(get_next_page_url(soup, base))
        if not has_next:
            break
        if page >= MAX_PAGES_PER_CITY:
            problems.append(f"安全上限の{MAX_PAGES_PER_CITY}ページで打ち切り")
            break
        page += 1
        time.sleep(interval_sec)

    if total is not None and len(found) != total:
        problems.append(f"総件数{total}件に対し取得{len(found)}件")
    return CityResult(city_code, city.name, total, tuple(found.values()), tuple(problems))


def scrape_all(
    cities: Optional[dict[str, City]] = None, interval_sec: float = REQUEST_INTERVAL_SEC,
) -> list[CityResult]:
    results = []
    for code, city in (CITIES if cities is None else cities).items():
        if results:
            time.sleep(interval_sec)
        results.append(scrape_city(code, city, interval_sec))
    return results


def main() -> int:
    results = scrape_all()
    print("\n市 / 総件数表示 / 取得件数")
    for r in results:
        print(f"  {r.city_name}: {r.total_count} / {len(r.listings)}  "
              f"{'一致' if r.is_complete else '[警告] ' + '、'.join(r.problems)}")
    everything = [listing for r in results for listing in r.listings]
    missing = {
        name: n for name in RawListing.__dataclass_fields__
        if (n := sum(getattr(x, name) is None for x in everything))
    }
    print(f"合計 {len(everything)}件 / 取れなかった項目: {missing or 'なし'}")
    return 0 if all(r.is_complete for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
