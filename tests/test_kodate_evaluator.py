"""kodate/evaluator_kodate.py のテスト。"""

from dataclasses import replace

import pytest

from kodate.evaluator_kodate import (
    evaluate, exit_balance_man, included_road_area, remaining_loan_ratio,
)
from kodate.land_price import CityLandPrices, LandPoint
from kodate.normalize import KodateListing


def _point(oaza, price):
    return LandPoint("稲城", "", oaza, price, None, None, None, 0, 0)


# 2026年公示地価の実データ（最低と最高の地点）
INAGI = CityLandPrices("13225", "稲城市", 2026, (
    _point("矢野口", 290000), _point("矢野口", 313000),
    _point("東長沼", 245000), _point("東長沼", 350000), _point("坂浜", 159000),
))
YANOKUCHI = KodateListing(
    url="u", name=None, price_man=4790, land_area=115.21, building_area=93.21,
    built_ym="2023-08", address="東京都稲城市矢野口", city="稲城市", oaza="矢野口",
    station=None, walk_min=10, land_right="所有権",
)
HIGASHINAGANUMA = replace(YANOKUCHI, price_man=4980, land_area=66.17, oaza="東長沼")


def test_yanokuchi_passes():
    e = evaluate([YANOKUCHI], INAGI)
    assert e.verdict == "pass" and e.fail_reasons == ()
    assert round(e.land_ratio, 2) == 0.70
    assert (e.land_value_min, e.land_value_max) == (3341, 3606)
    assert e.price_source == "oaza:矢野口(n=2)"


def test_higashinaganuma_fails():
    e = evaluate([HIGASHINAGANUMA], INAGI)
    assert e.verdict == "fail" and round(e.land_ratio, 2) == 0.33
    assert len(e.fail_reasons) == 2


def test_ratio_alone_rejects():
    e = evaluate([replace(YANOKUCHI, price_man=5300, land_area=100.0)], INAGI)
    assert e.fail_reasons == ("土地値比率0.547 < 0.60",)


def test_ratio_is_not_rounded_up_to_pass():
    # 0.5999 は表示上 0.60 でも不合格
    assert evaluate([replace(YANOKUCHI, price_man=5000, land_area=103.43)], INAGI).verdict == "fail"


def test_city_fallback_uses_city_minimum():
    e = evaluate([replace(YANOKUCHI, oaza="長峰")], INAGI)
    assert e.price_min_per_sqm == 159000 and e.price_source == "city_fallback:稲城市(n=5)"


@pytest.mark.parametrize("change, reason", [
    ({"price_man": None}, "価格が不明"), ({"land_area": None}, "土地面積が不明"),
    ({"price_man": 3999}, "範囲外"), ({"price_man": 5301}, "範囲外"), ({"land_area": 99.99}, "99.99㎡"),
])
def test_missing_or_out_of_range_fails_with_reason(change, reason):
    e = evaluate([replace(YANOKUCHI, **change)], INAGI)
    assert e.verdict == "fail" and any(reason in r for r in e.fail_reasons)


@pytest.mark.parametrize("road, remarks, expected", [
    # 実データの表記
    ("協定部分40.59m2含", "その他制限事項: 一部協定通路、敷地内電柱有", 40.59),
    ("56m2、南4ｍ幅", "その他制限事項: セットバック：要31.77m2、土地面積には道路提供部分31.77平米が含まれます。", 31.77),
    ("共有持分195m2×（1／12）、南4ｍ幅", None, 0),
    ("5.27m2、東4ｍ幅", "その他制限事項: セットバック：済、セットバック面積５．２７m2", 0),
    ("無", "土地面積: 178.31m2（登記）、路地状部分：32m2含", 0),
    ("無", "その他制限事項: 土地面積:敷地延長部分59.28平米含む", 0),
    ("無、東12ｍ幅（接道幅3ｍ）", None, 0),
    # 想定される表記
    ("私道10.5㎡含む", "その他制限事項: 私道面積10.5平米を含む", 10.5),
    ("私道10m2含", "その他制限事項: セットバック部分3m2含む", 13),
    ("私道10m2含まず", None, 0),
    ("私道10m2は含まれません", None, 0),
    (None, None, 0),
])
def test_included_road_area(road, remarks, expected):
    area, note = included_road_area(replace(YANOKUCHI, road_access=road, remarks=remarks))
    assert area == expected and (note is not None) == (expected > 0)


def test_road_part_is_subtracted():
    e = evaluate([replace(YANOKUCHI, road_access="協定部分10m2含")], INAGI)
    assert e.land_area_used == 105.21 and e.land_value_min == 3051
    assert e.area_note == "協定部分10m2含"
    assert e.verdict == "needs_check" and e.flags[0].label == "私道"


# ---- 同じ家の掲載をまとめた判定 ----

def test_any_ad_with_restriction_applies_to_whole_house():
    plain = replace(YANOKUCHI, road_access="無")
    flagged = replace(plain, remarks="その他制限事項: 地役権")
    e = evaluate([plain, flagged, plain], INAGI)
    assert e.verdict == "needs_check" and [f.label for f in e.flags] == ["高圧線・地役権"]
    assert evaluate([plain, replace(plain, land_right="借地権")], INAGI).verdict == "fail"


def test_cheapest_price_is_used():
    ads = [replace(YANOKUCHI, price_man=5199), replace(YANOKUCHI, price_man=None), YANOKUCHI]
    assert evaluate(ads, INAGI).price_man == 4790


def test_road_area_is_not_double_counted_across_ads():
    a = replace(YANOKUCHI, road_access="協定部分10m2含")
    b = replace(YANOKUCHI, road_access="私道10.2m2含")
    assert evaluate([a, b], INAGI).land_area_used == 105.01


def test_right_missing_in_one_ad_is_not_unknown():
    assert evaluate([YANOKUCHI, replace(YANOKUCHI, land_right=None)], INAGI).flags == ()
    assert evaluate([replace(YANOKUCHI, land_right=None)], INAGI).verdict == "needs_check"


def test_delisted_ad_still_provides_notes():
    delisted = replace(YANOKUCHI, price_man=4000, remarks="その他制限事項: 地役権")
    e = evaluate([YANOKUCHI], INAGI, notes=[YANOKUCHI, delisted])
    assert e.price_man == 4790 and e.verdict == "needs_check"


# ---- 20年後の概算 ----

def test_remaining_loan_ratio():
    assert remaining_loan_ratio(0.012) == pytest.approx(0.480, abs=1e-3)
    assert remaining_loan_ratio(0.015) == pytest.approx(0.493, abs=1e-3)
    assert remaining_loan_ratio(0.0) == pytest.approx(15 / 35)


def test_exit_balance():
    assert exit_balance_man(3341, 4790) == 868
    assert exit_balance_man(1621, 4980) == -889
