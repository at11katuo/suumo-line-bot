"""STEP3: 正規化・保存・詳細取得のテスト。"""

import sqlite3
from datetime import datetime

import pytest
import requests
from bs4 import BeautifulSoup

from kodate import collect as cl
from kodate import normalize as n
from kodate import store
from kodate.land_price import CityLandPrices, LandPoint
from kodate.suumo_kodate import CityResult, RawListing

URL = "https://suumo.jp/chukoikkodate/tokyo/sc_inagi/nc_22381420/"
NOW = datetime(2026, 12, 28)

# 稲城市矢野口 4,790万円（実ページの表記）
YANOKUCHI = RawListing(
    url=URL, city_code="13225", title="築3年", price="4790万円", address="東京都稲城市矢野口",
    station="京王相模原線「京王よみうりランド」徒歩10分", land_area="115.21m2（34.85坪）（登記）",
    building_area="93.21m2（28.19坪）（登記）", floor_plan="2LDK+S（納戸）", built="2023年8月",
)
YANOKUCHI_LABELS = {
    "建ぺい率・容積率ヒント": "40％・80％", "用途地域ヒント": "１種低層、２種中高",
    "土地の権利形態ヒント": "所有権", "構造・工法ヒント": "木造2階建", "私道負担・道路ヒント": "無",
    "土地面積ヒント": "115.21m2（34.85坪）（登記）",
    "その他制限事項": "建築基準法第22条区域、風致地区",
    "その他概要・特記事項": "担当者：山田　太郎、設備：公営水道、本下水、都市ガス",
}


def _prices(price=290000, oaza="矢野口"):
    point = LandPoint("稲城-3", "", oaza, price, None, None, None, 0, 0)
    return CityLandPrices("13225", "稲城市", 2026, (point,))


def test_yanokuchi_completion_condition():
    x = n.add_detail(n.normalize_list_item(YANOKUCHI), YANOKUCHI_LABELS)
    assert (x.price_man, x.land_area, x.building_area, x.built_ym) == (4790, 115.21, 93.21, "2023-08")
    assert (x.city, x.oaza, x.walk_min) == ("稲城市", "矢野口", 10)
    assert (x.bcr, x.far, x.land_right, x.road_access) == (40, 80, "所有権", "無")
    assert x.zoning == "１種低層、２種中高" and x.structure == "木造2階建"
    assert "その他制限事項: 建築基準法第22条区域、風致地区" in x.remarks


def test_agent_name_is_not_stored():
    remarks = n.add_detail(n.normalize_list_item(YANOKUCHI), YANOKUCHI_LABELS).remarks
    assert "山田" not in remarks and "設備：公営水道" in remarks


@pytest.mark.parametrize("text, expected", [
    ("4790万円", 4790), ("1億円", 10000), ("1億2000万円", 12000), ("５１８０万円", 5180),
    ("3990万円～4990万円", None), ("未定", None), ("円", None), ("", None), (None, None),
])
def test_parse_price(text, expected):
    assert n.parse_price_man(text) == expected


@pytest.mark.parametrize("text, expected", [
    ("115.21m2（34.85坪）（登記）", 115.21), ("178.31㎡（53.93坪）、路地状部分：32㎡...", 178.31),
    ("100m2（登記）", 100), ("1,234.5m2", 1234.5),
    ("100m2～120m2", None), ("-", None), (None, None),
])
def test_parse_area(text, expected):
    assert n.parse_area(text) == expected


def test_parse_walk_and_built():
    assert n.parse_walk_min("ＪＲ中央線「武蔵小金井」バス10分停歩6分") is None
    assert n.parse_built_ym("1995年8月") == "1995-08"
    assert n.parse_built_ym("2020年") is None


@pytest.mark.parametrize("text, expected", [
    ("40％・80％", (40, 80)), ("40％　80％", (40, 80)), ("60％・200％、40％・80％", (None, None)),
    ("60％", (None, None)), (None, (None, None)),
])
def test_parse_bcr_far(text, expected):
    assert n.parse_bcr_far(text) == expected


def test_missing_detail_values_stay_none():
    x = n.add_detail(n.normalize_list_item(YANOKUCHI), {"土地の権利形態ヒント": "-", "その他制限事項": "－"})
    assert (x.land_right, x.bcr, x.zoning, x.remarks) == (None, None, None, None)


# ---- 保存 ----

def test_store_keeps_first_seen_and_detail_when_list_is_updated(tmp_path):
    db = tmp_path / "k.db"
    x = n.normalize_list_item(YANOKUCHI)
    store.save_list_items([x], NOW, db)
    assert store.load_detailed(db) == {}
    store.save_detail(n.add_detail(x, YANOKUCHI_LABELS), NOW, db)
    store.save_list_items([n.replace(x, price_man=4690)], datetime(2026, 12, 29), db)
    saved = store.load_detailed(db)[URL]
    assert saved.price_man == 4690 and saved.land_right == "所有権"
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT first_seen, last_seen FROM kodate_listings").fetchone() == (
            "2026-12-28T00:00:00", "2026-12-29T00:00:00")


# ---- 通し ----

@pytest.fixture
def world(monkeypatch):
    """地価・一覧・詳細ページを差し替え、詳細を開いたURLを記録する。"""
    class World:
        raws = [YANOKUCHI]
        detail = YANOKUCHI_LABELS
        opened: list = []

    w = World()
    w.opened = []

    def fetch(url):
        w.opened.append(url)
        if isinstance(w.detail, Exception):
            raise w.detail
        rows = "".join(f"<tr><th>{k}</th><td>{v}</td></tr>" for k, v in w.detail.items())
        return BeautifulSoup(f"<table>{rows}</table>", "html.parser")

    monkeypatch.setattr(cl, "get_land_prices", lambda **kw: {"13225": _prices()})
    monkeypatch.setattr(cl, "scrape_all", lambda: [
        CityResult("13225", "稲城市", len(w.raws), tuple(w.raws), ())])
    monkeypatch.setattr(cl, "fetch_page", fetch)
    return w


def _raw(i, **kw):
    return n.replace(YANOKUCHI, url=f"https://suumo.jp/nc_{i}/", **kw)


def _collect(tmp_path, **kw):
    return cl.collect(db_path=tmp_path / "k.db", csv_path=tmp_path / "k.csv", detail_interval_sec=0, **kw)


def _verdicts(result):
    return [h.evaluation.verdict for h in result.houses]


def test_detail_opened_only_for_matching_and_only_once(world, tmp_path):
    world.raws = [_raw(1), _raw(2, land_area="66.17m2")]
    first = _collect(tmp_path, dry_run=False)
    world.raws = [_raw(1, price="4690万円")]
    second = _collect(tmp_path, dry_run=False)
    assert world.opened == ["https://suumo.jp/nc_1/"]
    assert _verdicts(first) == ["needs_check", "fail"]
    [ad] = second.houses[0].ads
    assert ad.price_man == 4690 and ad.land_right == "所有権"


def test_dry_run_writes_nothing_and_limits_requests(world, tmp_path):
    world.raws = [_raw(i, building_area=f"{90 + i}m2") for i in range(5)]
    result = _collect(tmp_path)
    assert list(tmp_path.iterdir()) == []
    assert len(world.opened) == len(result.houses) == cl.DRY_RUN_DETAILS
    assert len(result.pending) == 2


@pytest.mark.parametrize("failure", [requests.ConnectionError("down"), {"関係ない表": "x"}])
def test_failed_detail_is_pending_then_retried(world, tmp_path, failure):
    world.detail = failure
    first = _collect(tmp_path, dry_run=False)
    assert len(first.pending) == 1 and first.houses == []
    world.detail = YANOKUCHI_LABELS
    assert _verdicts(_collect(tmp_path, dry_run=False)) == ["needs_check"]


def test_road_area_found_in_detail_overrides_list_verdict(world, tmp_path):
    world.detail = {**YANOKUCHI_LABELS, "私道負担・道路ヒント": "協定部分20m2含"}
    assert _verdicts(_collect(tmp_path, dry_run=False)) == ["fail"]
    with sqlite3.connect(tmp_path / "k.db") as conn:
        row = conn.execute("SELECT house_key, verdict, land_area_used, area_note, fail_reasons, "
                           "price_source FROM kodate_evaluations").fetchone()
    assert row == ("稲城市|矢野口|115.21|93.21", "fail", 95.21, "協定部分20m2含",
                   '["土地95.21㎡ < 100㎡", "土地値比率0.576 < 0.60"]', "oaza:矢野口(n=1)")


def test_rejected_listing_is_reevaluated_after_price_drop(world, tmp_path):
    world.raws = [_raw(1, price="5790万円")]
    assert _verdicts(_collect(tmp_path, dry_run=False)) == ["fail"]
    world.raws = [_raw(1, price="4790万円")]
    assert _verdicts(_collect(tmp_path, dry_run=False)) == ["needs_check"]  # 風致地区


def test_same_house_is_grouped_with_cheapest_first(world, tmp_path):
    world.raws = [_raw(1, price="5199万円"), _raw(2, price="4999万円"), _raw(3, price="5400万円"),
                  _raw(4, building_area="100m2")]
    result = _collect(tmp_path, dry_run=False)
    assert [[a.price_man for a in h.ads] for h in result.houses] == [[4999, 5199, 5400], [4790]]


def test_restriction_survives_after_the_ad_is_delisted(world, tmp_path):
    world.raws = [_raw(1)]
    _collect(tmp_path, dry_run=False)          # 風致地区を書いていた掲載
    world.raws = [_raw(2)]
    world.detail = {**YANOKUCHI_LABELS, "その他制限事項": "-"}
    [house] = _collect(tmp_path, dry_run=False).houses
    assert len(house.ads) == 1 and house.evaluation.flags[0].label == "風致地区"


def test_ad_with_evidence_is_linked_when_prices_are_equal(world, tmp_path):
    plain = {**YANOKUCHI_LABELS, "その他制限事項": "-"}
    world.raws = [_raw(1)]
    world.detail = plain
    _collect(tmp_path, dry_run=False)
    world.raws = [_raw(1), _raw(2)]
    world.detail = YANOKUCHI_LABELS
    [house] = _collect(tmp_path, dry_run=False).houses
    assert house.ads[0].url == "https://suumo.jp/nc_2/"
