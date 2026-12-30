"""
除外（通知しない）と要確認フラグ（通知して人間に渡す）の判定。

どちらも、拾った記載の原文を必ず添える。
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Callable, Iterable, Optional, Sequence

from kodate.config import FAR_WALK_MIN, OLD_QUAKE_LAST_YM
from kodate.normalize import KodateListing

MIN_FRONTAGE_M = 2.0     # 建築基準法43条: 敷地は道路に2m以上接する必要がある
MIN_ROAD_WIDTH_M = 4.0   # 同42条: 4m未満の道路は建て替え時に後退が必要になりうる

UNKNOWN_RIGHT = "土地権利が不明"


@dataclass(frozen=True)
class Finding:
    label: str
    evidence: str   # 判断の根拠にした記載


@dataclass(frozen=True)
class Findings:
    exclusions: tuple[Finding, ...]
    flags: tuple[Finding, ...]


# 備考・タイトルに語があれば立てるフラグ（表示順）
_KEYWORD_FLAGS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("風致地区", re.compile(r"風致")),
    ("旗竿地", re.compile(r"路地状|路地部|敷地延長|旗竿|旗ざお")),
    ("43条", re.compile(r"43条|但し?書|ただし書")),
    ("市街化調整区域", re.compile(r"市街化調整")),
    ("擁壁・がけ", re.compile(r"擁壁|がけ|崖|土留")),
    ("高圧線・地役権", re.compile(r"高圧線|地役権")),
    ("都市計画施設の区域", re.compile(r"都市計画(?:公園|道路|緑地)|計画道路")),
)
_REBUILD_NG = re.compile(r"再建築(?:は|が)?(?:不可|でき(?:ない|ません))")
_SETBACK = re.compile(r"セットバック|道路後退")
_SETTLED = re.compile(r"済|不要|無|なし")
_PRIVATE_ROAD = re.compile(r"私道|協定通路|協定道路|位置指定")


def _clauses(text: Optional[str], separators: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", text or "")
    return [c.strip() for c in re.split(separators, normalized) if c.strip()]


def _collect(label: str, clauses: Iterable[str], matches: Callable[[str], object]) -> list[Finding]:
    hits = list(dict.fromkeys(c for c in clauses if matches(c)))
    return [Finding(label, "、".join(hits))] if hits else []


def check(listing: KodateListing) -> Findings:
    notes = [
        clause for text in (listing.remarks, listing.name)
        for clause in _clauses(text, r"[、。\n/\s]")
    ]
    # 道路欄は「共有持分3.8m2×(1/3)」があるため '/' では区切らない
    road = _clauses(listing.road_access, "、")
    everywhere = notes + road + _clauses(listing.zoning, "、")

    exclusions = _collect("再建築不可", everywhere, _REBUILD_NG.search)
    flags: list[Finding] = []

    right = unicodedata.normalize("NFKC", listing.land_right or "").strip()
    if re.search(r"借地|賃借|地上権", right):
        exclusions.append(Finding("借地権", right))
    elif not right:
        flags.append(Finding(UNKNOWN_RIGHT, "土地の権利形態の記載なし"))
    elif right != "所有権":
        flags.append(Finding("土地権利", right))

    for label, pattern in _KEYWORD_FLAGS:
        flags += _collect(label, everywhere, pattern.search)
    flags += _setback(notes, road)
    flags += _private_road(notes, road)
    flags += _collect(
        "接道2m未満", road,
        lambda c: any(float(w) < MIN_FRONTAGE_M for w in re.findall(r"接道幅(\d+(?:\.\d+)?)m", c)),
    )
    return Findings(tuple(exclusions), tuple(flags))


def _setback(notes: list[str], road: list[str]) -> list[Finding]:
    """
    「済」「不要」とだけ書かれていれば立てない。「済」でも面積が別に書かれて
    いれば、土地面積に含まれるか確認が要るので立てる。
    """
    clauses = [c for c in notes + road if _SETBACK.search(c)]
    if any(not _SETTLED.search(c) for c in clauses):
        flags = _collect("セットバック", clauses, bool)
    else:
        flags = []
    if not clauses:
        flags += _collect(
            "前面道路4m未満（セットバックの可能性）", road,
            lambda c: any(float(w) < MIN_ROAD_WIDTH_M for w in re.findall(r"(\d+(?:\.\d+)?)m幅", c)),
        )
    return flags


def _private_road(notes: list[str], road: list[str]) -> list[Finding]:
    """道路欄の先頭は私道負担の内容。「無」か、幅員だけなら負担なし。"""
    burden = [c for c in road[:1] if c not in ("無", "なし") and not re.search(r"m幅", c)]
    mentioned = [
        c for c in notes
        if _PRIVATE_ROAD.search(c) and not re.search(r"私道(?:負担)?(?:面積)?:?(?:無|なし)", c)
    ]
    return _collect("私道", burden + mentioned, bool)


def check_all(listings: Sequence[KodateListing]) -> Findings:
    """同じ家の掲載をまとめて調べる。どれか1つにある記載は家全体のものとして扱う。"""
    results = [check(x) for x in listings]
    flags = _merge(f for r in results for f in r.flags)
    if any(x.land_right for x in listings):
        # 権利を書いていない掲載があっても、別の掲載に書かれていれば不明ではない
        flags = tuple(f for f in flags if f.label != UNKNOWN_RIGHT)
    flags += _far_from_station(listings) + _old_quake_standard(listings)
    return Findings(_merge(f for r in results for f in r.exclusions), flags)


def _far_from_station(listings: Sequence[KodateListing]) -> tuple[Finding, ...]:
    """
    どの掲載を見ても、徒歩20分未満で行ける駅がない家に立てる。

    会社によって載せる駅が違うので、他のフラグと違い「1つでも当てはまれば」ではなく
    最も近い駅で判断する。駅の記載がまったくなければ立てない。
    """
    stations = list(dict.fromkeys(x.station for x in listings if x.station))
    if not stations or any(x.walk_min is not None and x.walk_min < FAR_WALK_MIN for x in listings):
        return ()
    return (Finding("駅から遠い", " / ".join(stations)),)


def _old_quake_standard(listings: Sequence[KodateListing]) -> tuple[Finding, ...]:
    """
    1981年以前の築と書いた掲載が1つでもあれば立てる。築年月の記載がなければ立てない。

    掲載の築年月は登記上の日付と違うことがあるので、最終確認は登記簿で行う。
    """
    old = sorted({x.built_ym for x in listings if x.built_ym and x.built_ym <= OLD_QUAKE_LAST_YM})
    if not old:
        return ()
    built = " / ".join(f"{int(ym[:4])}年{int(ym[5:])}月築" for ym in old)
    return (Finding("1981年以前の築", f"{built}。住宅ローン控除には耐震基準の証明が必要（築年は登記で確認）"),)


def _merge(findings: Iterable[Finding]) -> tuple[Finding, ...]:
    evidence: dict[str, dict[str, None]] = {}
    for f in findings:
        evidence.setdefault(f.label, {})[f.evidence] = None
    return tuple(Finding(label, " / ".join(texts)) for label, texts in evidence.items())
