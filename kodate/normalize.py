"""
SUUMOの画面の文字列を値に変換する。

読めないもの・一意に決まらないもの（価格や面積の幅など）は None を返す。
推測で埋めない。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, replace
from typing import Optional

from kodate.config import CITIES
from kodate.land_price import extract_oaza
from kodate.suumo_kodate import RawListing

# 詳細ページのラベル → 備考に残す項目。STEP5の除外・要確認フラグはこの原文を根拠にする。
_REMARK_LABELS = ("土地面積", "その他制限事項", "その他概要・特記事項")


@dataclass(frozen=True)
class KodateListing:
    """kodate_listings の1行に対応する。"""
    url: str
    name: Optional[str]
    price_man: Optional[int]
    land_area: Optional[float]
    building_area: Optional[float]
    built_ym: Optional[str]           # YYYY-MM
    address: Optional[str]
    city: str
    oaza: Optional[str]
    station: Optional[str]            # 沿線・駅の原文
    walk_min: Optional[int]           # 駅から徒歩だけで行ける場合の分数
    # ここから下は詳細ページの項目
    structure: Optional[str] = None
    bcr: Optional[float] = None
    far: Optional[float] = None
    zoning: Optional[str] = None      # 複数の用途地域にまたがる場合も原文のまま
    land_right: Optional[str] = None
    road_access: Optional[str] = None  # 「私道負担・道路」の原文
    remarks: Optional[str] = None      # 「ラベル: 値」を改行で並べたもの


def _nfkc(text: Optional[str]) -> str:
    return re.sub(r"\s", "", unicodedata.normalize("NFKC", text or ""))


def parse_price_man(text: Optional[str]) -> Optional[int]:
    """'4790万円' → 4790、'1億2000万円' → 12000。幅のある価格などは None。"""
    m = re.fullmatch(r"(?:(\d+)億)?(?:([\d,]+)万)?円", _nfkc(text))
    if not m or not (m[1] or m[2]):
        return None
    return int(m[1] or 0) * 10_000 + int((m[2] or "0").replace(",", ""))


def parse_area(text: Optional[str]) -> Optional[float]:
    """'115.21m2（34.85坪）（登記）' → 115.21。幅のある面積は None。"""
    m = re.match(r"([\d,]+(?:\.\d+)?)m2(?![~〜-])", _nfkc(text))
    return float(m[1].replace(",", "")) if m else None


def parse_built_ym(text: Optional[str]) -> Optional[str]:
    m = re.match(r"(\d{4})年(\d{1,2})月", _nfkc(text))
    return f"{m[1]}-{int(m[2]):02d}" if m and 1 <= int(m[2]) <= 12 else None


def parse_walk_min(text: Optional[str]) -> Optional[int]:
    """'「矢野口」徒歩10分' → 10。バス便（'バス10分停歩3分'）は None。"""
    m = re.search(r"徒歩(\d+)分", _nfkc(text))
    return int(m[1]) if m else None


def parse_bcr_far(text: Optional[str]) -> tuple[Optional[float], Optional[float]]:
    """'40％・80％' → (40.0, 80.0)。複数の組が書かれている場合は (None, None)。"""
    pairs = re.findall(r"(\d+(?:\.\d+)?)%[・/]?(\d+(?:\.\d+)?)%", _nfkc(text))
    if len(set(pairs)) != 1:
        return None, None
    return float(pairs[0][0]), float(pairs[0][1])


def _value(labels: dict[str, str], label: str) -> Optional[str]:
    """ラベルの値。SUUMOのラベルは末尾に「ヒント」が付くことがある。'-' は記載なし。"""
    value = labels.get(label) or labels.get(label + "ヒント")
    return None if value is None or value.strip() in ("", "-", "－", "―") else value.strip()


def _build_remarks(labels: dict[str, str]) -> Optional[str]:
    lines = []
    for label in _REMARK_LABELS:
        value = _value(labels, label)
        if value and label == "その他概要・特記事項":
            # 担当者の個人名は判定に不要なので保存しない
            value = re.sub(r"担当者[：:][^、]*(?:、|$)", "", value).strip()
        if value:
            lines.append(f"{label}: {value}")
    return "\n".join(lines) or None


def normalize_list_item(raw: RawListing) -> KodateListing:
    city = CITIES[raw.city_code].name
    return KodateListing(
        url=raw.url,
        name=raw.title,
        price_man=parse_price_man(raw.price),
        land_area=parse_area(raw.land_area),
        building_area=parse_area(raw.building_area),
        built_ym=parse_built_ym(raw.built),
        address=raw.address,
        city=city,
        oaza=extract_oaza(raw.address or "", city),
        station=raw.station,
        walk_min=parse_walk_min(raw.station),
    )


def add_detail(listing: KodateListing, labels: dict[str, str]) -> KodateListing:
    """詳細ページの「ラベル → 値」を取り込む。"""
    bcr, far = parse_bcr_far(_value(labels, "建ぺい率・容積率"))
    return replace(
        listing,
        structure=_value(labels, "構造・工法"),
        bcr=bcr,
        far=far,
        zoning=_value(labels, "用途地域"),
        land_right=_value(labels, "土地の権利形態"),
        road_access=_value(labels, "私道負担・道路"),
        remarks=_build_remarks(labels),
    )
