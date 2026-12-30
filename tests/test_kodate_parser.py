"""kodate/suumo_kodate.py のテスト。通信は差し替える。"""

import pytest
import requests
from bs4 import BeautifulSoup

from kodate import suumo_kodate as sk
from kodate.config import City

INAGI = City("稲城市", "inagi")
BASE = "https://suumo.jp/chukoikkodate/tokyo/sc_inagi/"


def _card(n, area="115.21m<sup>2</sup>（34.85坪）（登記）"):
    return f"""
    <div class="property_unit"><h2 class="property_unit-title">
      <a href="/chukoikkodate/tokyo/sc_inagi/nc_{n}/?x=1">築3年</a></h2>
      <dl><dt>販売価格</dt><dd><span class="dottable-value">4790万円</span></dd></dl>
      <dl><dt>所在地</dt><dd>東京都稲城市矢野口</dd></dl>
      <dl><dt>土地面積</dt><dd>{area}</dd></dl>
      <dl><dt>築年月</dt><dd>2023年8月</dd></dl></div>"""


def _page(ids, total=None, has_next=False):
    hit = f'<div class="pagination_set-hit">{total}<span>件</span></div>' if total is not None else ""
    nav = '<div class="pagination pagination_set-nav"><a href="?page=9">次へ</a></div>' if has_next else ""
    return BeautifulSoup(hit + nav + "".join(_card(i) for i in ids), "html.parser")


@pytest.fixture
def scrape(monkeypatch):
    def run(pages):
        calls = []

        def fake(url):
            calls.append(url)
            r = pages[len(calls) - 1] if isinstance(pages, list) else pages(len(calls))
            if isinstance(r, Exception):
                raise r
            return r

        monkeypatch.setattr(sk, "fetch_page", fake)
        return sk.scrape_city("13225", INAGI, interval_sec=0), calls
    return run


def test_parse_card_keeps_raw_text_and_none_for_missing():
    soup = BeautifulSoup(_card(1, "100m2（登記）、路地状部分：41.85㎡含"), "html.parser")
    [x] = sk.parse_list_page(soup, "13225")
    assert x.url == BASE + "nc_1/"
    assert (x.price, x.address, x.built) == ("4790万円", "東京都稲城市矢野口", "2023年8月")
    assert x.land_area == "100m2（登記）、路地状部分：41.85㎡含"
    assert x.station is None and x.building_area is None


def test_page_count_follows_total_and_actual_page_size(scrape):
    result, calls = scrape([_page(range(20), 45), _page(range(20, 40), 45), _page(range(40, 45), 45)])
    assert calls == [BASE, BASE + "?page=2", BASE + "?page=3"]
    assert len(result.listings) == 45 and result.is_complete


def test_exact_multiple_does_not_request_extra_page(scrape):
    result, calls = scrape([_page(range(20), 20)])
    assert len(calls) == 1 and result.is_complete


def test_zero_results_is_complete(scrape):
    result, _ = scrape([_page([], 0)])
    assert result.is_complete and result.listings == ()


def test_count_mismatch_is_reported(scrape):
    # ページ間で掲載がずれ、同じ物件が2回出て1件取りこぼした場合
    result, _ = scrape([_page([1, 2], 4), _page([2, 3], 4)])
    assert len(result.listings) == 3
    assert result.problems == ("総件数4件に対し取得3件",)


def test_failure_midway_keeps_fetched_listings(scrape):
    result, _ = scrape([_page([1, 2], 4), requests.ConnectionError("down")])
    assert len(result.listings) == 2 and not result.is_complete
    assert "2ページ目の取得に失敗" in result.problems[0]


def test_unreadable_total_follows_next_link_but_is_not_complete(scrape):
    result, calls = scrape([_page([1], has_next=True), _page([2])])
    assert len(calls) == 2 and len(result.listings) == 2
    assert result.problems == ("総件数を読み取れない",)


def test_structure_change_is_reported(scrape):
    result, calls = scrape([_page([], 36)])
    assert len(calls) == 1 and "ページ構造" in result.problems[0]


def test_stops_at_safety_limit(scrape, monkeypatch):
    monkeypatch.setattr(sk, "MAX_PAGES_PER_CITY", 3)
    result, calls = scrape(lambda n: _page([n], 100))
    assert len(calls) == 3
    assert any("安全上限" in p for p in result.problems)
