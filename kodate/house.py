"""同じ家の複数の掲載を1戸にまとめる。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from kodate.evaluator_kodate import Evaluation
from kodate.normalize import KodateListing


@dataclass(frozen=True)
class House:
    key: str
    ads: tuple[KodateListing, ...]   # 掲載中のもの。安い順
    evaluation: Evaluation


def house_key(x: KodateListing) -> str:
    """
    市・大字・土地面積・建物面積が同じなら同じ家とみなす。

    価格と築年月は会社によって違うことがあるので使わない。面積が不明な掲載は
    他とまとめず、URLで区別する。
    """
    if not (x.oaza and x.land_area and x.building_area):
        return x.url
    return f"{x.city}|{x.oaza}|{x.land_area:g}|{x.building_area:g}"


def group_by_house(listings: Iterable[KodateListing]) -> dict[str, list[KodateListing]]:
    groups: dict[str, list[KodateListing]] = {}
    for x in listings:
        groups.setdefault(house_key(x), []).append(x)
    return groups
