"""kodate/exclusions.py のテスト。"""

from dataclasses import replace

import pytest

from kodate.evaluator_kodate import evaluate
from kodate.exclusions import check, check_all
from kodate.land_price import CityLandPrices, LandPoint
from kodate.normalize import KodateListing

BASE = KodateListing(
    url="u", name="築3年", price_man=4790, land_area=115.21, building_area=93.21,
    built_ym="2023-08", address="東京都稲城市矢野口", city="稲城市", oaza="矢野口",
    station=None, walk_min=10, structure="木造2階建", bcr=40, far=80, zoning="１種低層、２種中高",
    land_right="所有権", road_access="無", remarks="その他制限事項: 高度地区、日影制限有",
)
PRICES = CityLandPrices("13225", "稲城市", 2026, (
    LandPoint("稲城-3", "", "矢野口", 290000, None, None, None, 0, 0),))


def _flags(**kw):
    return {f.label: f.evidence for f in check(replace(BASE, **kw)).flags}


def _excluded(**kw):
    return {f.label: f.evidence for f in check(replace(BASE, **kw)).exclusions}


def test_clean_listing_has_no_findings():
    assert _flags() == {} and _excluded() == {}
    assert evaluate([BASE], PRICES).verdict == "pass"


def test_yanokuchi_flags_scenic_district_with_evidence():
    x = replace(BASE, remarks="土地面積: 115.21m2（34.85坪）（登記）\n"
                              "その他制限事項: 建築基準法第22条区域、風致地区")
    e = evaluate([x], PRICES)
    assert e.verdict == "needs_check"
    assert [(f.label, f.evidence) for f in e.flags] == [("風致地区", "風致地区")]


@pytest.mark.parametrize("right", ["借地権", "定期借地権", "賃借権", "所有権、一部借地権", "地上権"])
def test_leasehold_is_excluded(right):
    assert _excluded(land_right=right) == {"借地権": right}
    assert evaluate([replace(BASE, land_right=right)], PRICES).verdict == "fail"


def test_unknown_or_unusual_right_is_flagged_not_excluded():
    assert "土地権利が不明" in _flags(land_right=None)
    assert _flags(land_right="所有権の共有") == {"土地権利": "所有権の共有"}
    assert _excluded(land_right=None) == {}


@pytest.mark.parametrize("kw", [
    {"remarks": "その他制限事項: 再建築不可、高度地区"},
    {"name": "【再建築不可】格安戸建"},
    {"road_access": "無、北1.8ｍ幅、再建築はできません"},
])
def test_rebuild_prohibited_is_excluded(kw):
    assert "再建築不可" in _excluded(**kw)
    assert "再建築" in evaluate([replace(BASE, **kw)], PRICES).fail_reasons[0]


def test_rebuildable_is_not_excluded():
    assert _excluded(remarks="その他制限事項: 再建築可能") == {}


@pytest.mark.parametrize("remarks, label, evidence", [
    ("土地面積: 178.31m2（登記）、路地状部分：32m2含", "旗竿地", "路地状部分:32m2含"),
    ("その他制限事項: 土地面積:敷地延長部分59.28平米含む 引渡:現況渡し", "旗竿地",
     "土地面積:敷地延長部分59.28平米含む"),
    ("その他概要・特記事項: 設備：都市ガス、路地部30％含　2面以上バルコニー", "旗竿地", "路地部30%含"),
    ("その他制限事項: 建築基準法43条2項2号の許可", "43条", "建築基準法43条2項2号の許可"),
    ("その他制限事項: 市街化調整区域", "市街化調整区域", "市街化調整区域"),
    ("その他制限事項: 擁壁有", "擁壁・がけ", "擁壁有"),
    ("その他制限事項: 地役権、都市計画公園の区域内", "高圧線・地役権", "地役権"),
    ("その他制限事項: 地役権、都市計画公園の区域内", "都市計画施設の区域", "都市計画公園の区域内"),
])
def test_keyword_flags(remarks, label, evidence):
    assert _flags(remarks=remarks)[label] == evidence


@pytest.mark.parametrize("remarks, expected", [
    ("その他制限事項: セットバック：済", None),
    ("その他制限事項: セットバック不要", None),
    ("その他制限事項: セットバック：要31.77m2", "セットバック:要31.77m2"),
    ("その他制限事項: セットバック：済、地勢：平坦／セットバック面積５．２７m2",
     "セットバック:済、セットバック面積5.27m2"),
])
def test_setback(remarks, expected):
    assert _flags(remarks=remarks).get("セットバック") == expected


@pytest.mark.parametrize("road, expected", [
    ("無", {}),
    ("無、西4ｍ幅（接道幅4.6ｍ）", {}),
    ("北5ｍ幅", {}),
    ("共有持分3.8m2×（1／3）、北5ｍ幅（接道幅6.9ｍ）", {"私道": "共有持分3.8m2×(1/3)"}),
    ("56m2、南4ｍ幅", {"私道": "56m2"}),
    ("無、北4ｍ幅（接道幅1.9ｍ）", {"接道2m未満": "北4m幅(接道幅1.9m)"}),
    ("無、北3.6ｍ幅（接道幅6ｍ）", {"前面道路4m未満（セットバックの可能性）": "北3.6m幅(接道幅6m)"}),
])
def test_road(road, expected):
    assert _flags(road_access=road) == expected


def test_private_road_in_remarks():
    assert _flags(remarks="その他制限事項: 一部協定通路") == {"私道": "一部協定通路"}
    assert _flags(remarks="その他制限事項: 私道負担無") == {}


WALK_16 = ("西武多摩川線「多磨」徒歩16分", 16)
WALK_19 = ("京王線「東府中」徒歩19分", 19)
WALK_20 = ("京王線「東府中」徒歩20分", 20)
BUS = ("ＪＲ中央線「武蔵小金井」バス13分停歩3分", None)


@pytest.mark.parametrize("ads, expected", [
    ([WALK_19], None),
    ([WALK_20], WALK_20[0]),
    ([BUS], BUS[0]),
    ([BUS, WALK_20, BUS], f"{BUS[0]} / {WALK_20[0]}"),
    ([BUS, WALK_16], None),          # 別の会社の掲載に、歩ける駅が載っている
    ([(None, None)], None),
])
def test_far_from_station(ads, expected):
    listings = [replace(BASE, station=s, walk_min=w) for s, w in ads]
    flags = {f.label: f.evidence for f in check_all(listings).flags}
    assert flags.get("駅から遠い") == expected


def test_far_from_station_makes_pass_needs_check():
    x = replace(BASE, station=WALK_20[0], walk_min=20)
    assert evaluate([x], PRICES).verdict == "needs_check"


@pytest.mark.parametrize("built, expected", [
    (["1981-12"], "1981年12月築"),
    (["1982-01"], None),
    (["2010-04", "1965-01"], "1965年1月築"),   # 掲載で食い違うときは古いほうを確認させる
    ([None], None),
])
def test_old_quake_standard(built, expected):
    flags = {f.label: f.evidence for f in check_all([replace(BASE, built_ym=b) for b in built]).flags}
    evidence = flags.get("1981年以前の築")
    assert evidence is None if expected is None else evidence.startswith(expected + "。")


def test_old_quake_standard_makes_pass_needs_check():
    assert evaluate([BASE], PRICES).verdict == "pass"
    assert evaluate([replace(BASE, built_ym="1981-12")], PRICES).verdict == "needs_check"
