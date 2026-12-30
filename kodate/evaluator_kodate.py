"""土地値の算定と合否判定。"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Optional, Sequence

from kodate.config import (
    HOLD_YEARS, LOAN_RATE, LOAN_YEARS, MIN_LAND_AREA_SQM, MIN_LAND_RATIO, PRICE_MAX_MAN,
    PRICE_MIN_MAN, SELLING_COST_RATE,
)
from kodate.exclusions import Finding, check_all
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
    price_man: Optional[int]             # 判定に使った価格（掲載の中で最も安いもの）
    land_area_used: Optional[float]      # 判定に使った土地面積（道路部分を差引後）
    area_note: Optional[str]             # 差し引いた根拠の原文。差し引きなしなら None
    land_value_min: Optional[int]        # 万円
    land_value_max: Optional[int]        # 万円
    land_ratio: Optional[float]          # 最低単価での土地値 ÷ 売出価格
    price_min_per_sqm: int               # 円/㎡
    price_max_per_sqm: int
    price_source: str
    price_points: int                    # 単価の根拠になった公示地点の数
    price_year: int
    price_is_fallback: bool              # 大字に地点がなく、市全体の単価を使った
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


def evaluate(
    ads: Sequence[KodateListing], prices: CityLandPrices,
    notes: Optional[Sequence[KodateListing]] = None,
) -> Evaluation:
    """
    同じ家の掲載をまとめて判定する。

    ads は掲載中のもので、価格は最も安いものを使う。notes は制限・権利・道路部分の
    記載を読む掲載（詳細ページを取得済みのもの。掲載終了分も含めてよい）。どれか1つに
    ある記載は家全体に適用する。省略時は ads をそのまま使う。

    詳細ページを読む前の物件にも使える。詳細ページの記載は面積の差し引きか除外に
    しか働かないので、その時点で不合格なら読んでも合格しない。
    """
    notes = notes or ads
    land_area = ads[0].land_area
    price = min((x.price_man for x in ads if x.price_man), default=None)
    unit = prices.lookup(ads[0].oaza)
    # 同じ道路部分を会社ごとに書くので、合計せず最大の記載を使う
    road_area, note = max((included_road_area(x) for x in notes), key=lambda r: r[0])
    area = value_min = value_max = ratio = None
    reasons = []

    if land_area is None:
        reasons.append("土地面積が不明")
    else:
        area = round(max(land_area - road_area, 0.0), 2)
        value_min = area * unit.min_per_sqm / 10_000
        value_max = area * unit.max_per_sqm / 10_000
        if area < MIN_LAND_AREA_SQM:
            reasons.append(f"土地{area:g}㎡ < {MIN_LAND_AREA_SQM:g}㎡")

    if price is None:
        reasons.append("価格が不明")
    else:
        if not PRICE_MIN_MAN <= price <= PRICE_MAX_MAN:
            reasons.append(f"価格{price}万円が{PRICE_MIN_MAN}〜{PRICE_MAX_MAN}万円の範囲外")
        if value_min is not None:
            ratio = value_min / price
            if ratio < MIN_LAND_RATIO:
                reasons.append(f"土地値比率{ratio:.3f} < {MIN_LAND_RATIO:.2f}")

    findings = check_all(notes)
    reasons += [f"{x.label}（{x.evidence}）" for x in findings.exclusions]
    verdict = FAIL if reasons else NEEDS_CHECK if findings.flags else PASS

    return Evaluation(
        price_man=price,
        land_area_used=area,
        area_note=note,
        land_value_min=None if value_min is None else round(value_min),
        land_value_max=None if value_max is None else round(value_max),
        land_ratio=ratio,
        price_min_per_sqm=unit.min_per_sqm,
        price_max_per_sqm=unit.max_per_sqm,
        price_source=unit.source,
        price_points=unit.count,
        price_year=prices.year,
        price_is_fallback=unit.is_fallback,
        verdict=verdict,
        fail_reasons=tuple(reasons),
        flags=findings.flags,
    )


def remaining_loan_ratio(
    rate: float = LOAN_RATE, years: int = LOAN_YEARS, after: int = HOLD_YEARS,
) -> float:
    """元利均等返済で after 年後に残る元本の割合。"""
    if rate == 0:
        return 1 - after / years
    growth = 1 + rate / 12
    return (growth ** (years * 12) - growth ** (after * 12)) / (growth ** (years * 12) - 1)


def exit_balance_man(land_value_man: float, price_man: int) -> int:
    """20年後の概算（万円）: 土地値 − 売却手数料 − ローン残債。地価は横ばい、建物は0円とみなす。"""
    return round(land_value_man * (1 - SELLING_COST_RATE) - price_man * remaining_loan_ratio())
