"""
地価公示（国土数値情報 L01）の取得・大字ごとの集計・キャッシュ。

使い方:
    python -m kodate.land_price              # 取得して表示するだけ（DBに書かない）
    python -m kodate.land_price --write      # kodate.db にキャッシュする
    python -m kodate.land_price --refresh    # キャッシュを無視して取り直す

レート制限: 国土数値情報に数値の記載は見つかっていない。都道府県単位の
ファイルなので、市の数によらず1回の取得は通常1リクエスト、多くても2リクエスト。

出典: 国土交通省 国土数値情報（地価公示データ）CC BY 4.0
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import re
import sqlite3
import unicodedata
import zipfile
from dataclasses import asdict, dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Iterable, Optional

import requests

from kodate.config import DB_PATH, TARGET_CITIES

logger = logging.getLogger(__name__)

KSJ_URL = "https://nlftp.mlit.go.jp/ksj/gml/data/L01/L01-{yy:02d}/L01-{yy:02d}_{pref}_GML.zip"
REQUEST_TIMEOUT_SEC = 60
CACHE_TTL_DAYS = 90
PUBLISH_MONTH = 3            # 公示地価は毎年3月に公表される
RESIDENTIAL_USE_CODE = "000"  # L01_002（用途区分）の住宅地


class LandPriceError(RuntimeError):
    """地価データを取得できず、使えるキャッシュもない。"""


@dataclass(frozen=True)
class LandPoint:
    """地価公示の1地点（住宅地）。"""
    lot: str                    # 標準地番号（例: 稲城-3）
    address: str
    oaza: str
    price_per_sqm: int          # 円/㎡
    station: Optional[str]
    station_distance_m: Optional[int]
    zoning: Optional[str]
    lat: float
    lon: float


@dataclass(frozen=True)
class PriceRange:
    """土地単価の範囲と、その出どころ。"""
    min_per_sqm: int
    max_per_sqm: int
    count: int
    source: str                 # 'oaza:矢野口(n=4)' / 'city_fallback:稲城市(n=26)'
    is_fallback: bool


@dataclass(frozen=True)
class CityLandPrices:
    city_code: str
    city_name: str
    year: int
    points: tuple[LandPoint, ...]

    def by_oaza(self) -> dict[str, PriceRange]:
        groups: dict[str, list[LandPoint]] = {}
        for p in self.points:
            groups.setdefault(_oaza_key(p.oaza), []).append(p)
        return {
            key: _price_range(pts, f"oaza:{pts[0].oaza}(n={len(pts)})", False)
            for key, pts in groups.items()
        }

    def lookup(self, oaza: Optional[str]) -> PriceRange:
        """大字の単価範囲を返す。大字に地点がなければ市全体の範囲を返す。"""
        found = self.by_oaza().get(_oaza_key(oaza)) if oaza else None
        if found:
            return found
        return _price_range(
            self.points, f"city_fallback:{self.city_name}(n={len(self.points)})", True,
        )


def _price_range(points: Iterable[LandPoint], source: str, is_fallback: bool) -> PriceRange:
    prices = [p.price_per_sqm for p in points]
    return PriceRange(min(prices), max(prices), len(prices), source, is_fallback)


# ---------------------------------------------------------------------------
# 大字
# ---------------------------------------------------------------------------

def extract_oaza(address: str, city_name: str) -> Optional[str]:
    """
    住所から大字（町名）を取り出す。地価データとSUUMOの両方の表記に使う。

        東京都　稲城市大字矢野口字根方２６５３番１ → 矢野口
        東京都府中市白糸台２                       → 白糸台
        東京都　府中市南町三丁目１０番             → 南町

    市名がない、または市名の後に町名がなければ None。
    """
    text = re.sub(r"\s", "", unicodedata.normalize("NFKC", address or ""))
    _, found, rest = text.partition(city_name)
    if not found:
        return None
    rest = rest.removeprefix("大字")
    # 小字・算用数字・漢数字の丁目より前が大字。「八雲台」のような町名を
    # 壊さないよう、漢数字は「丁目」が続くときだけ区切りとみなす。
    oaza = re.split(r"(?<=.)字|\d|[一二三四五六七八九十]+丁目", rest, maxsplit=1)[0]
    return oaza or None


def _oaza_key(oaza: str) -> str:
    """照合用のキー。「ヶ丘」「ケ丘」「が丘」などの表記揺れを揃える。"""
    return re.sub(r"[ヶケがガ](?=[丘谷崎関原台])", "ケ", oaza)


# ---------------------------------------------------------------------------
# 取得とパース
# ---------------------------------------------------------------------------

def _download(year: int, pref: str) -> Optional[bytes]:
    """都道府県のZIPを取得する。その年が未公開（404）なら None。"""
    url = KSJ_URL.format(yy=year % 100, pref=pref)
    logger.info("地価公示を取得中: %s", url)
    resp = requests.get(url, timeout=REQUEST_TIMEOUT_SEC)
    if resp.status_code == 404:
        return None
    resp.raise_for_status()
    return resp.content


def parse_points(zip_bytes: bytes, year: int, cities: dict[str, str]) -> dict[str, list[LandPoint]]:
    """ZIP内のGeoJSONから、対象市の住宅地の地点だけを取り出す。"""
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        names = [n for n in zf.namelist() if n.lower().endswith(".geojson")]
        if len(names) != 1:
            raise LandPriceError(f"ZIP内のGeoJSONが1つではありません: {names}")
        features = json.loads(zf.read(names[0]).decode("utf-8-sig"))["features"]

    result: dict[str, list[LandPoint]] = {code: [] for code in cities}
    for feature in features:
        p = feature["properties"]
        code = p["L01_001"]
        if code not in cities or p["L01_002"] != RESIDENTIAL_USE_CODE:
            continue
        # 列の意味が変わったのに気づかず誤った単価で判定するのを防ぐ
        if int(p["L01_007"]) != year:
            raise LandPriceError(f"データの年が想定と違います: {p['L01_007']}（想定 {year}）")
        address = unicodedata.normalize("NFKC", p["L01_025"])
        oaza = extract_oaza(address, cities[code])
        price = int(p["L01_008"])
        if not oaza or price <= 0:
            logger.warning("大字または価格を読めない地点を除外: %s（%s円/㎡）", address, price)
            continue
        lon, lat = feature["geometry"]["coordinates"][:2]
        result[code].append(LandPoint(
            lot=f"{p['L01_024']}-{int(p['L01_003'])}",
            address=address,
            oaza=oaza,
            price_per_sqm=price,
            station=_text(p["L01_048"]),
            station_distance_m=p["L01_050"],
            zoning=_text(p["L01_051"]),
            lat=lat,
            lon=lon,
        ))
    return result


def _text(value: Optional[str]) -> Optional[str]:
    """国土数値情報は「該当なし」を '_' で表す。"""
    return None if value in (None, "", "_") else value


# ---------------------------------------------------------------------------
# キャッシュ
# ---------------------------------------------------------------------------

def _load_cache(db_path: Path, code: str, year: int) -> Optional[tuple[list[LandPoint], datetime]]:
    if not db_path.exists():
        return None
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT payload, fetched_at FROM land_price_cache WHERE city_code = ? AND year = ?",
            (code, year),
        ).fetchone()
    except sqlite3.OperationalError as e:
        if "no such table" not in str(e):
            raise
        return None
    finally:
        conn.close()
    if row is None:
        return None
    return [LandPoint(**d) for d in json.loads(row[0])], datetime.fromisoformat(row[1])


def _save_cache(
    db_path: Path, year: int, points: dict[str, list[LandPoint]], now: datetime,
) -> None:
    conn = sqlite3.connect(db_path)
    try:
        with conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS land_price_cache (
                    city_code   TEXT,
                    year        INTEGER,
                    payload     TEXT,     -- JSON（住宅地の地点の配列）
                    fetched_at  TEXT,
                    PRIMARY KEY (city_code, year)
                )
            """)
            conn.executemany(
                "INSERT OR REPLACE INTO land_price_cache VALUES (?, ?, ?, ?)",
                [
                    (code, year, json.dumps([asdict(p) for p in pts], ensure_ascii=False),
                     now.isoformat(timespec="seconds"))
                    for code, pts in points.items()
                ],
            )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 公開関数
# ---------------------------------------------------------------------------

def _candidate_years(today: date) -> list[int]:
    """試す年を新しい順に返す。3月以降は当年を先に試し、未公開なら前年に戻る。"""
    if today.month >= PUBLISH_MONTH:
        return [today.year, today.year - 1]
    return [today.year - 1]


def get_land_prices(
    cities: Optional[dict[str, str]] = None,
    *,
    dry_run: bool = True,
    refresh: bool = False,
    db_path: Optional[Path] = None,
    now: Optional[datetime] = None,
) -> dict[str, CityLandPrices]:
    """
    対象市の公示地価（住宅地）を {市区町村コード: CityLandPrices} で返す。

    - 90日以内のキャッシュがあれば通信しない。新しい年の公示は、その年の
      キャッシュが存在しないため自動的に取りに行く。
    - 通信に失敗したら期限切れのキャッシュを警告つきで使う。それもなければ
      LandPriceError を投げる（空のデータで判定を続けない）。
    - dry_run=True（既定）ではDBに書かない。
    """
    cities = TARGET_CITIES if cities is None else cities
    db_path = db_path or DB_PATH
    now = now or datetime.now()

    result: dict[str, CityLandPrices] = {}
    for pref in sorted({code[:2] for code in cities}):
        pref_cities = {c: n for c, n in cities.items() if c[:2] == pref}
        year, points = _get_prefecture(pref, pref_cities, dry_run, refresh, db_path, now)
        for code, name in pref_cities.items():
            if not points[code]:
                raise LandPriceError(f"{name}({code}) の住宅地の地点が0件です（{year}年）")
            result[code] = CityLandPrices(code, name, year, tuple(points[code]))
    return result


def _get_prefecture(
    pref: str, cities: dict[str, str], dry_run: bool, refresh: bool,
    db_path: Path, now: datetime,
) -> tuple[int, dict[str, list[LandPoint]]]:
    last_error: Optional[Exception] = None
    for year in _candidate_years(now.date()):
        cached = {code: _load_cache(db_path, code, year) for code in cities}
        complete = all(cached.values())
        fresh = complete and all(
            (now - fetched_at).days < CACHE_TTL_DAYS for _, fetched_at in cached.values()
        )
        if fresh and not refresh:
            logger.info("地価キャッシュを使用: %d年", year)
            return year, {code: pts for code, (pts, _) in cached.items()}

        try:
            content = _download(year, pref)
        except requests.RequestException as e:
            last_error = e
            content = None
            logger.warning("%d年の地価取得に失敗: %s", year, e)
        if content is not None:
            points = parse_points(content, year, cities)
            if not dry_run:
                _save_cache(db_path, year, points, now)
            return year, points
        if complete:
            logger.warning("取得できないため、期限切れの地価キャッシュを使用: %d年", year)
            return year, {code: pts for code, (pts, _) in cached.items()}

    raise LandPriceError(f"都道府県{pref}の地価公示を取得できません") from last_error


def main() -> None:
    parser = argparse.ArgumentParser(description="公示地価を取得し、大字ごとの単価を表示する")
    parser.add_argument("--write", action="store_true", help="kodate.db に保存する（既定は保存しない）")
    parser.add_argument("--refresh", action="store_true", help="キャッシュを無視して取り直す")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    for city in get_land_prices(dry_run=not args.write, refresh=args.refresh).values():
        whole = city.lookup(None)
        print(f"\n=== {city.city_name} {city.year}年 住宅地{whole.count}地点 "
              f"{whole.min_per_sqm / 1e4:.1f}〜{whole.max_per_sqm / 1e4:.1f}万円/㎡ ===")
        for r in sorted(city.by_oaza().values(), key=lambda r: r.min_per_sqm):
            print(f"  {r.min_per_sqm / 1e4:5.1f}〜{r.max_per_sqm / 1e4:5.1f}万円/㎡  {r.source}")
    print("\nkodate.db に保存しました" if args.write else "\n[dry_run] DBには保存していません")


if __name__ == "__main__":
    main()
