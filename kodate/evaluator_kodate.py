"""土地値の算定と判定。"""

from __future__ import annotations

from typing import Optional

from kodate.config import MIN_LAND_AREA_SQM, MIN_LAND_RATIO, PRICE_MAX_MAN, PRICE_MIN_MAN
from kodate.land_price import CityLandPrices
from kodate.normalize import KodateListing


def land_ratio(listing: KodateListing, prices: CityLandPrices) -> Optional[float]:
    """大字内の最低単価で計算した土地値 ÷ 売出価格。価格か土地面積が不明なら None。"""
    if not listing.price_man or not listing.land_area:
        return None
    land_value_yen = listing.land_area * prices.lookup(listing.oaza).min_per_sqm
    return land_value_yen / (listing.price_man * 10_000)


def passes_numeric_criteria(listing: KodateListing, prices: CityLandPrices) -> bool:
    """
    一覧の情報だけで決まる条件（価格帯・土地面積・土地値比率）を満たすか。
    満たさない物件は合格しえないので、詳細ページを開かずに済む。
    """
    ratio = land_ratio(listing, prices)
    return (
        ratio is not None
        and PRICE_MIN_MAN <= listing.price_man <= PRICE_MAX_MAN
        and listing.land_area >= MIN_LAND_AREA_SQM
        and ratio >= MIN_LAND_RATIO
    )
