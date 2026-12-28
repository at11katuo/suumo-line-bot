"""土地値の算定と合否判定。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

from kodate.config import MIN_LAND_AREA_SQM, MIN_LAND_RATIO, PRICE_MAX_MAN, PRICE_MIN_MAN
from kodate.exclusions import Finding, check
from kodate.land_price import CityLandPrices
from kodate.normalize import KodateListing

PASS = "pass"
NEEDS_CHECK = "needs_check"   # 条件は満たすが、人間の確認が要る
FAIL = "fail"

# 「道路提供部分31.77平米が含まれます」「協定部分40.59m2含」のように、表示面積に
# 含まれると明記された道路部分。「含まない」は対象外。
_ROAD_PART = re.compile(
    r"(?:道路|私道|協定|セットバック)[^、。\n]*?(\d+(?:\.\d+)?)(?:m2|平米|平方メートル)"
    r"[^、。\n\d]{0,6}含(?!まない|まず|まれない|まれず|まれません|みません|んでい?ない|んで[いお]り?ません)"
)
# 旗竿地の通路は自分の土地なので差し引かない（STEP5で要確認フラグにする）
_FLAGPOLE = re.compile(r"路地|敷地延長|旗竿")


@dataclass(frozen=True)
class Evaluation:
    url: str
    land_area_used: Optional[float]      # 判定に使った土地面積（道路部分を差引後）
    area_note: Optional[str]             # 差し引いた根拠の原文。差し引きなしなら None
    land_value_min: Optional[int]        # 万円
    land_value_max: Optional[int]        # 万円
    land_ratio: Optional[float]          # 最低単価での土地値 ÷ 売出価格
    price_min_per_sqm: int               # 円/㎡
    price_max_per_sqm: int
    price_source: str
    verdict: str
    fail_reasons: tuple[str, ...]
    flags: tuple[Finding, ...]           # 要確認の理由と根拠の原文


def included_road_area(listing: KodateListing) -> tuple[float, Optional[str]]:
    """土地面積に含まれると明記された道路部分の合計（㎡）と、根拠の原文を返す。"""
    text = unicodedata.normalize("NFKC", "\n".join(
        t for t in (listing.road_access, listing.remarks) if t))
    found: dict[float, str] = {}
    for clause in re.split(r"[、。\n]", text):
        m = _ROAD_PART.search(clause)
        if m and not _FLAGPOLE.search(clause):
            # 同じ面積が道路欄と備考の両方に書かれていても1回だけ数える
            found.setdefault(float(m[1]), clause.strip())
    return sum(found), "、".join(found.values()) or None


def evaluate(listing: KodateListing, prices: CityLandPrices) -> Evaluation:
    """
    土地値を計算し、価格帯・土地面積・土地値比率の3条件と除外条件を判定する。

    詳細ページを読む前の物件にも使える。詳細ページの記載は面積の差し引きか除外に
    しか働かないので、その時点で不合格なら読んでも合格しない。
    """
    unit = prices.lookup(listing.oaza)
    road_area, note = included_road_area(listing)
    area = value_min = value_max = ratio = None
    reasons = []

    if listing.land_area is None:
        reasons.append("土地面積が不明")
    else:
        area = round(max(listing.land_area - road_area, 0.0), 2)
        value_min = area * unit.min_per_sqm / 10_000
        value_max = area * unit.max_per_sqm / 10_000
        if area < MIN_LAND_AREA_SQM:
            reasons.append(f"土地{area:g}㎡ < {MIN_LAND_AREA_SQM:g}㎡")

    if not listing.price_man:
        reasons.append("価格が不明")
    else:
        if not PRICE_MIN_MAN <= listing.price_man <= PRICE_MAX_MAN:
            reasons.append(f"価格{listing.price_man}万円が{PRICE_MIN_MAN}〜{PRICE_MAX_MAN}万円の範囲外")
        if value_min is not None:
            ratio = value_min / listing.price_man
            if ratio < MIN_LAND_RATIO:
                reasons.append(f"土地値比率{ratio:.3f} < {MIN_LAND_RATIO:.2f}")

    findings = check(listing)
    reasons += [f"{x.label}（{x.evidence}）" for x in findings.exclusions]
    verdict = FAIL if reasons else NEEDS_CHECK if findings.flags else PASS

    return Evaluation(
        url=listing.url,
        land_area_used=area,
        area_note=note,
        land_value_min=None if value_min is None else round(value_min),
        land_value_max=None if value_max is None else round(value_max),
        land_ratio=ratio,
        price_min_per_sqm=unit.min_per_sqm,
        price_max_per_sqm=unit.max_per_sqm,
        price_source=unit.source,
        verdict=verdict,
        fail_reasons=tuple(reasons),
        flags=findings.flags,
    )
