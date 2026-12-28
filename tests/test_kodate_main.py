"""STEP7: 結線・早期保存・診断ツールのテスト。"""

import csv
import sqlite3
from dataclasses import replace
from datetime import datetime

import pytest

from kodate import collect as cl
from kodate import inspect_kodate, main, store
from kodate.land_price import LandPriceError
from kodate.suumo_kodate import CityResult, RawListing

RAW = RawListing(
    url="https://suumo.jp/nc_1/", city_code="13225", title="築3年", price="4790万円",
    address="東京都稲城市矢野口", station="徒歩10分", land_area="115.21m2", building_area="93.21m2",
    floor_plan="2LDK", built="2023年8月",
)


def _result(*raws, problems=()):
    return CityResult("13225", "稲城市", len(raws), tuple(raws), tuple(problems))


def _collect(tmp_path, **kw):
    return cl.collect(db_path=tmp_path / "k.db", csv_path=tmp_path / "k.csv", detail_interval_sec=0, **kw)


@pytest.mark.parametrize("broken", ["get_land_prices", "evaluate", "fetch_page"])
def test_list_is_saved_even_if_later_steps_crash(monkeypatch, tmp_path, broken):
    """回帰テスト: 判定が落ちても、取得した一覧を失わない（マンションbotのデータ全損事故）。"""
    def crash(*a, **kw):
        raise LandPriceError("crash")

    monkeypatch.setattr(cl, "scrape_all", lambda: [_result(RAW)])
    if broken != "get_land_prices":
        from tests.test_kodate_notify import INAGI
        monkeypatch.setattr(cl, "get_land_prices", lambda **kw: {"13225": INAGI})
    monkeypatch.setattr(cl, broken, crash)
    with pytest.raises(LandPriceError):
        _collect(tmp_path, dry_run=False)
    with (tmp_path / "k.csv").open(encoding="utf-8") as f:
        assert [r["price"] for r in csv.DictReader(f)] == ["4790万円"]
    with sqlite3.connect(tmp_path / "k.db") as conn:
        assert conn.execute("SELECT COUNT(*) FROM kodate_listings").fetchone() == (1,)


def test_empty_scrape_does_not_overwrite_previous_data(monkeypatch, tmp_path):
    store.save_csv([_result(RAW)], tmp_path / "k.csv")
    before = (tmp_path / "k.csv").read_bytes()
    monkeypatch.setattr(cl, "scrape_all", lambda: [_result(problems=["取得に失敗"])])
    with pytest.raises(RuntimeError, match="1件も"):
        _collect(tmp_path, dry_run=False)
    assert (tmp_path / "k.csv").read_bytes() == before


@pytest.mark.parametrize("dry_run", [True, False])
def test_run_passes_dry_run_and_fails_when_a_city_is_missing(monkeypatch, dry_run):
    seen = []
    ok, broken = _result(RAW), replace(_result(problems=["取得に失敗"]), city_name="府中市")

    def fake_collect(**kw):
        seen.append(kw["dry_run"])
        return cl.Collected(results, [], [], [])

    monkeypatch.setattr(main, "collect", fake_collect)
    monkeypatch.setattr(main, "notify", lambda houses, dry_run: seen.append(dry_run))
    results = [ok]
    assert main.run(dry_run=dry_run) == 0
    results = [ok, broken]
    assert main.run(dry_run=dry_run) == 1
    assert seen == [dry_run] * 4


def test_dry_run_is_default(monkeypatch):
    seen = []
    monkeypatch.setattr(main, "run", lambda dry_run: seen.append(dry_run) or 0)
    monkeypatch.setattr("sys.argv", ["main"])
    main.main()
    monkeypatch.setattr("sys.argv", ["main", "--send"])
    main.main()
    assert seen == [True, False]


def test_inspect_is_read_only(tmp_path):
    from tests.test_kodate_notify import YANOKUCHI, _house
    db = tmp_path / "k.db"
    assert "ありません" in inspect_kodate.run(None, db)[0] and not db.exists()
    now = datetime(2026, 12, 28)
    store.save_list_items([YANOKUCHI], now, db)
    store.save_evaluations([_house(YANOKUCHI)], now, db)
    before = db.read_bytes()
    assert any("[needs_check] 稲城市|矢野口" in x for x in inspect_kodate.run(None, db))
    assert any("風致地区" in x for x in inspect_kodate.run("矢野口", db))
    assert "一致する掲載はありません" in inspect_kodate.run("羽衣町", db)[0]
    assert db.read_bytes() == before
