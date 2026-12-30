"""kodate/notify_kodate.py のテスト。LINEへの送信は差し替える。"""

from dataclasses import replace

import pytest
import requests

from kodate import notify_kodate as nk
from kodate import store
from kodate.evaluator_kodate import evaluate
from kodate.house import House, house_key
from kodate.land_price import CityLandPrices, LandPoint
from kodate.normalize import KodateListing


def _point(oaza, price):
    return LandPoint("稲城", "", oaza, price, None, None, None, 0, 0)


INAGI = CityLandPrices("13225", "稲城市", 2026, (
    _point("矢野口", 290000), _point("矢野口", 298000), _point("矢野口", 300000),
    _point("矢野口", 313000), _point("平尾", 210000),
))
YANOKUCHI = KodateListing(
    url="https://suumo.jp/nc_22381420/", name=None, price_man=4790, land_area=115.21,
    building_area=93.21, built_ym="2023-08", address="東京都稲城市矢野口", city="稲城市",
    oaza="矢野口", station="京王相模原線「京王よみうりランド」徒歩10分", walk_min=10,
    structure="木造2階建", land_right="所有権", road_access="無",
    remarks="その他制限事項: 建築基準法第22条区域、風致地区",
)
CLEAN = replace(YANOKUCHI, remarks=None)


def _house(*ads):
    return House(house_key(ads[0]), tuple(ads), evaluate(ads, INAGI))


def test_yanokuchi_text():
    assert nk.build_house_text(_house(YANOKUCHI)) == """⚠️ 要確認つき合格
稲城市矢野口 4,790万円
土地115.21㎡ / 建物93.21㎡
2023年8月築（木造2階建）
京王相模原線「京王よみうりランド」徒歩10分

土地値 3,341万〜3,606万円
（最低単価で価格の70%）
矢野口の公示地価 29.0〜31.3万円/㎡（2026年・4地点）
20年後の概算 +868万〜+1,124万円

要確認:
・風致地区: 「風致地区」

https://suumo.jp/nc_22381420/"""


def test_clean_house_has_no_check_section():
    text = nk.build_house_text(_house(CLEAN))
    assert text.startswith("🏡 合格\n") and "要確認" not in text


def test_fallback_is_stated():
    text = nk.build_house_text(_house(replace(CLEAN, oaza="長峰", land_area=150.0)))
    assert "※長峰に公示地点がないため、稲城市全体の公示地価 21.0〜31.3万円/㎡（2026年・5地点）で計算" in text


def test_different_prices_and_duplicate_count_are_shown():
    text = nk.build_house_text(_house(CLEAN, CLEAN, replace(CLEAN, price_man=4990)))
    assert "掲載価格が会社で異なる: 4,790万円×2件 / 4,990万円×1件（安いほうで計算）" in text
    assert "同じ家の掲載がほかに2件" in text


def test_subtracted_road_area_is_explained():
    text = nk.build_house_text(_house(replace(CLEAN, road_access="協定部分10m2含")))
    assert "道路部分を差し引き、105.21㎡で計算（記載「協定部分10m2含」）" in text


def test_header_states_assumptions():
    header = nk.build_header([_house(YANOKUCHI), _house(CLEAN)])
    assert "2戸（合格1 / 要確認1）" in header
    for text in ("金利1.50%", "35年元利均等", "手数料3.3%", "全額を借入", "地価は横ばい", "国土数値情報"):
        assert text in header


# ---- 送信 ----

def _many(n):
    return [_house(replace(CLEAN, building_area=90.0 + i)) for i in range(n)]


@pytest.fixture
def line(monkeypatch):
    class Line:
        posts: list = []
        status = [200] * 99

    s = Line()
    s.posts, s.status = [], [200] * 99
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "t")
    monkeypatch.setenv("LINE_USER_ID", "u")

    def post(url, **kw):
        s.posts.append(kw["json"]["messages"])
        response = requests.Response()
        response.status_code = s.status[len(s.posts) - 1]
        return response

    monkeypatch.setattr(nk.requests, "post", post)
    return s


def test_dry_run_is_default_and_sends_nothing(line, tmp_path, capsys):
    assert nk.notify([_house(YANOKUCHI)], db_path=tmp_path / "k.db") == 0
    assert line.posts == [] and not (tmp_path / "k.db").exists()
    assert "矢野口" in capsys.readouterr().out


def test_notified_once_until_price_or_verdict_changes(line, tmp_path):
    db = tmp_path / "k.db"
    assert nk.notify([_house(CLEAN)], dry_run=False, db_path=db) == 1
    assert nk.notify([_house(CLEAN)], dry_run=False, db_path=db) == 0
    assert nk.notify([_house(replace(CLEAN, price_man=4690))], dry_run=False, db_path=db) == 1
    assert nk.notify([_house(YANOKUCHI)], dry_run=False, db_path=db) == 1
    assert len(line.posts) == 3


def test_failed_house_is_never_sent(line, tmp_path):
    house = _house(replace(CLEAN, land_right="借地権"))
    assert nk.notify([house], dry_run=False, db_path=tmp_path / "k.db") == 0
    assert line.posts == []


def test_batches_respect_line_limits_and_cover_all(line, tmp_path):
    houses = _many(120)
    assert nk.notify(houses, dry_run=False, db_path=tmp_path / "k.db") == 120
    assert len(line.posts) > 1
    assert all(len(p) <= 5 for p in line.posts)
    texts = [m["text"] for p in line.posts for m in p]
    assert all(nk._units(t) <= 5000 for t in texts)
    assert sum(t.count("🏡 合格") for t in texts) == 120


def test_only_delivered_houses_are_marked(line, tmp_path):
    db, houses = tmp_path / "k.db", _many(120)
    line.status = [200, 500]
    with pytest.raises(requests.HTTPError):
        nk.notify(houses, dry_run=False, db_path=db)
    delivered = len(store.load_notified_keys(db))
    assert 0 < delivered < 120
    line.status = [200] * 99
    assert nk.notify(houses, dry_run=False, db_path=db) == 120 - delivered


def test_missing_credentials_raise(line, tmp_path, monkeypatch):
    monkeypatch.delenv("LINE_USER_ID")
    with pytest.raises(RuntimeError, match="LINE_USER_ID"):
        nk.notify([_house(CLEAN)], dry_run=False, db_path=tmp_path / "k.db")


def test_order_is_pass_first_then_ratio(tmp_path):
    cheap = replace(CLEAN, price_man=4100, building_area=80.0)
    order = nk.select_new([_house(YANOKUCHI), _house(CLEAN), _house(cheap)], tmp_path / "k.db")
    assert [h.evaluation.price_man for h in order] == [4100, 4790, 4790]
    assert order[-1].evaluation.verdict == "needs_check"
