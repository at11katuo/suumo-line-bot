"""kodate/land_price.py のテスト。通信はすべて差し替える。"""

import io
import json
import sqlite3
import zipfile
from datetime import datetime

import pytest
import requests

from kodate import land_price as lp

CITIES = {"13225": "稲城市"}
NOW = datetime(2026, 12, 28)


def _feature(address, price, *, code="13225", use="000", seq="001", year=2026):
    return {
        "geometry": {"type": "Point", "coordinates": [139.5, 35.6]},
        "properties": {
            "L01_001": code, "L01_002": use, "L01_003": seq, "L01_007": year,
            "L01_008": price, "L01_024": "稲城", "L01_025": address,
            "L01_048": "矢野口", "L01_050": 500, "L01_051": "_",
        },
    }


def _zip(*features):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("L01-26_13_GML/L01-26_13.geojson", json.dumps({"features": features}))
    return buf.getvalue()


YANOKUCHI = _zip(
    _feature("東京都\u3000稲城市大字矢野口字根方２６５３番１", 290000),
    _feature("東京都\u3000稲城市大字矢野口字塚戸５４２番１３", 313000),
    _feature("東京都\u3000稲城市大字坂浜字八号５３９番７", 159000),
    _feature("東京都\u3000稲城市大字矢野口字宿６９１番６外", 100, use="005"),
    _feature("東京都\u3000府中市白糸台１丁目１番", 100, code="13206"),
)


@pytest.fixture
def server(monkeypatch):
    """年 → 応答（bytes / None=404 / 例外）を設定でき、呼ばれた年を記録する。"""
    class Server:
        responses = {2026: YANOKUCHI}
        calls = []

    s = Server()
    s.responses, s.calls = dict(Server.responses), []

    def fake(year, pref):
        s.calls.append(year)
        r = s.responses.get(year)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(lp, "_download", fake)
    return s


def _get(tmp_path, **kw):
    kw.setdefault("now", NOW)
    return lp.get_land_prices(CITIES, db_path=tmp_path / "k.db", **kw)


@pytest.mark.parametrize("address, city, expected", [
    ("東京都\u3000稲城市大字矢野口字根方２６５３番１", "稲城市", "矢野口"),
    ("東京都\u3000稲城市大字東長沼字七号２１３２番２", "稲城市", "東長沼"),
    ("東京都稲城市矢野口", "稲城市", "矢野口"),
    ("東京都府中市白糸台２", "府中市", "白糸台"),
    ("東京都\u3000府中市南町三丁目１０番", "府中市", "南町"),
    ("東京都調布市八雲台１", "調布市", "八雲台"),
    ("東京都稲城市", "稲城市", None),
    ("東京都世田谷区砧", "稲城市", None),
    ("", "稲城市", None),
])
def test_extract_oaza(address, city, expected):
    assert lp.extract_oaza(address, city) == expected


def test_aggregates_residential_points_of_target_city_only(server, tmp_path):
    city = _get(tmp_path)["13225"]
    r = city.lookup("矢野口")
    assert (r.min_per_sqm, r.max_per_sqm, r.count) == (290000, 313000, 2)
    assert r.source == "oaza:矢野口(n=2)" and not r.is_fallback
    assert len(city.points) == 3
    assert city.points[0].zoning is None


def test_falls_back_to_city_minimum(server, tmp_path):
    for oaza in ("長峰", None):
        r = _get(tmp_path)["13225"].lookup(oaza)
        assert r.min_per_sqm == 159000 and r.is_fallback
        assert r.source == "city_fallback:稲城市(n=3)"


def test_oaza_spelling_variants_match(server, tmp_path):
    server.responses[2026] = _zip(_feature("東京都\u3000稲城市緑ケ丘１丁目１番", 445000))
    city = _get(tmp_path)["13225"]
    assert not city.lookup("緑ヶ丘").is_fallback
    assert not city.lookup("緑が丘").is_fallback


def test_dry_run_is_default_and_writes_nothing(server, tmp_path):
    _get(tmp_path)
    assert not (tmp_path / "k.db").exists()


def test_cache_used_within_ttl_and_refetched_after(server, tmp_path):
    first = _get(tmp_path, dry_run=False)
    assert _get(tmp_path, now=datetime(2027, 2, 1)) == first
    assert server.calls == [2026]
    _get(tmp_path, dry_run=False, refresh=True)
    assert server.calls == [2026, 2026]
    with sqlite3.connect(tmp_path / "k.db") as conn:
        conn.execute("UPDATE land_price_cache SET fetched_at = '2026-01-01T00:00:00'")
    _get(tmp_path)
    assert server.calls == [2026, 2026, 2026]


def test_new_year_is_fetched_even_if_old_cache_is_fresh(server, tmp_path):
    _get(tmp_path, dry_run=False, now=datetime(2027, 2, 20))
    march = datetime(2027, 3, 25)
    # 未公開（404）の間は、前年のキャッシュを使う
    assert _get(tmp_path, now=march)["13225"].year == 2026
    server.responses[2027] = _zip(
        _feature("東京都\u3000稲城市大字矢野口字根方２６５３番１", 300000, year=2027))
    assert _get(tmp_path, now=march)["13225"].year == 2027


def test_adding_a_city_triggers_refetch(server, tmp_path):
    _get(tmp_path, dry_run=False)
    both = lp.get_land_prices(
        {**CITIES, "13206": "府中市"}, db_path=tmp_path / "k.db", now=NOW)
    assert set(both) == {"13225", "13206"} and server.calls == [2026, 2026]


def test_network_failure_uses_expired_cache_or_raises(server, tmp_path):
    server.responses[2026] = requests.ConnectionError("down")
    with pytest.raises(lp.LandPriceError):
        _get(tmp_path)
    server.responses[2026] = YANOKUCHI
    _get(tmp_path, dry_run=False)
    server.responses[2026] = requests.ConnectionError("down")
    assert _get(tmp_path, refresh=True)["13225"].lookup("矢野口").min_per_sqm == 290000


def test_rejects_unexpected_year_and_empty_city(server, tmp_path):
    server.responses[2026] = _zip(_feature("東京都\u3000稲城市大字矢野口字宿１番", 1, year=2025))
    with pytest.raises(lp.LandPriceError, match="年が想定と違います"):
        _get(tmp_path)
    server.responses[2026] = _zip()
    with pytest.raises(lp.LandPriceError, match="0件"):
        _get(tmp_path)
