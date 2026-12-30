"""LINE通知の文面生成と送信。"""

from __future__ import annotations

import os
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

import requests

from kodate import store
from kodate.config import HOLD_YEARS, LOAN_RATE, LOAN_YEARS, SELLING_COST_RATE
from kodate.evaluator_kodate import FAIL, NEEDS_CHECK, PASS, exit_balance_man
from kodate.house import House
from scraper import LINE_API_URL

MAX_TEXTS_PER_PUSH = 5      # LINE Messaging API: 1回のpushで送れる吹き出しの数
MAX_TEXT_UNITS = 4_500      # 同: 1つのテキストは5000文字まで（UTF-16単位）。余裕を見る
_DIVIDER = "\n\n────────\n\n"

_TITLES = {PASS: "🏡 合格", NEEDS_CHECK: "⚠️ 要確認つき合格"}


def notify_key(house: House) -> str:
    """同じ家・同じ判定・同じ価格なら1回だけ通知する。"""
    return f"{house.key}|{house.evaluation.verdict}|{house.evaluation.price_man}"


def _range(low: float, high: float, fmt) -> str:
    return fmt(low) if fmt(low) == fmt(high) else f"{fmt(low)}〜{fmt(high)}"


def _man(value: float) -> str:
    return f"{value:,.0f}万"


def _signed_man(value: float) -> str:
    return f"{'+' if value >= 0 else '−'}{abs(value):,.0f}万"


def _built(built_ym: Optional[str]) -> str:
    if not built_ym:
        return "築年月不明"
    year, month = built_ym.split("-")
    return f"{year}年{int(month)}月築"


def _price_line(house: House) -> Optional[str]:
    """会社によって価格が違う場合だけ、内訳を返す。"""
    counts = Counter(x.price_man for x in house.ads if x.price_man)
    if len(counts) < 2:
        return None
    detail = " / ".join(f"{price:,}万円×{n}件" for price, n in sorted(counts.items()))
    return f"掲載価格が会社で異なる: {detail}（安いほうで計算）"


def build_house_text(house: House) -> str:
    e = house.evaluation
    ad = house.ads[0]
    structure = next((x.structure for x in house.ads if x.structure), None)
    unit = _range(e.price_min_per_sqm, e.price_max_per_sqm, lambda v: f"{v / 10_000:.1f}")
    if e.price_is_fallback:
        source = (f"※{ad.oaza or '所在地'}に公示地点がないため、{ad.city}全体の公示地価 "
                  f"{unit}万円/㎡（{e.price_year}年・{e.price_points}地点）で計算")
    else:
        source = f"{ad.oaza}の公示地価 {unit}万円/㎡（{e.price_year}年・{e.price_points}地点）"
    outlook = _range(
        exit_balance_man(e.land_value_min, e.price_man),
        exit_balance_man(e.land_value_max, e.price_man), _signed_man,
    )

    lines = [
        _TITLES[e.verdict],
        f"{ad.city}{ad.oaza or ''} {e.price_man:,}万円",
        _price_line(house),
        f"土地{ad.land_area:g}㎡ / 建物{ad.building_area:g}㎡" if ad.building_area
        else f"土地{ad.land_area:g}㎡",
        f"{_built(ad.built_ym)}{f'（{structure}）' if structure else ''}",
        ad.station,
        "",
        f"土地値 {_range(e.land_value_min, e.land_value_max, _man)}円",
        f"（最低単価で価格の{round(e.land_ratio * 100)}%）",
        source,
        f"道路部分を差し引き、{e.land_area_used:g}㎡で計算（記載「{e.area_note}」）" if e.area_note else None,
        f"{HOLD_YEARS}年後の概算 {outlook}円",
    ]
    if e.flags:
        lines += ["", "要確認:"] + [f"・{f.label}: 「{f.evidence}」" for f in e.flags]
    lines += ["", ad.url]
    if len(house.ads) > 1:
        lines.append(f"（同じ家の掲載がほかに{len(house.ads) - 1}件）")
    return "\n".join(line for line in lines if line is not None)


def build_header(houses: Iterable[House]) -> str:
    counts = Counter(h.evaluation.verdict for h in houses)
    return (
        f"🏠 中古戸建の候補 {counts[PASS] + counts[NEEDS_CHECK]}戸"
        f"（合格{counts[PASS]} / 要確認{counts[NEEDS_CHECK]}）\n\n"
        f"{HOLD_YEARS}年後の概算 = 土地値 − 手数料{SELLING_COST_RATE:.1%} − ローン残債\n"
        f"前提: 価格の全額を借入、{LOAN_YEARS}年元利均等、金利{LOAN_RATE:.2%}、"
        f"地価は横ばい、建物は0円\n"
        f"地価の出典: 国土数値情報（地価公示データ）を加工"
    )


def _units(text: str) -> int:
    return len(text.encode("utf-16-le")) // 2


def _pack(houses: list[House]) -> list[tuple[str, list[House]]]:
    """1つの吹き出しに入るだけの家をまとめる。"""
    packed: list[tuple[str, list[House]]] = []
    for house in houses:
        text = build_house_text(house)
        if packed and _units(packed[-1][0] + _DIVIDER + text) <= MAX_TEXT_UNITS:
            packed[-1] = (packed[-1][0] + _DIVIDER + text, packed[-1][1] + [house])
        else:
            packed.append((text, [house]))
    return packed


def select_new(houses: Iterable[House], db_path: Optional[Path] = None) -> list[House]:
    """通知すべき家を、合格 → 要確認、土地値比率の高い順に返す。"""
    notified = store.load_notified_keys(db_path)
    targets = [
        h for h in houses if h.evaluation.verdict != FAIL and notify_key(h) not in notified
    ]
    return sorted(targets, key=lambda h: (h.evaluation.verdict != PASS, -h.evaluation.land_ratio))


def notify(
    houses: Iterable[House], *, dry_run: bool = True, db_path: Optional[Path] = None,
) -> int:
    """
    未通知の家をLINEに送り、送れた戸数を返す。dry_run=True（既定）では表示だけ行う。

    送信に成功した分だけを通知済みにする。失敗したら例外を投げるので、残りは
    次回の実行で送られる。
    """
    targets = select_new(houses, db_path)
    if not targets:
        print("新しく通知する戸建てはありません", flush=True)
        return 0

    bubbles: list[tuple[str, list[House]]] = [(build_header(targets), []), *_pack(targets)]
    if dry_run:
        for text, _ in bubbles:
            print(f"\n[dry_run] ----- LINEの吹き出し -----\n{text}", flush=True)
        return 0

    token, user_id = os.environ.get("LINE_CHANNEL_ACCESS_TOKEN"), os.environ.get("LINE_USER_ID")
    if not token or not user_id:
        raise RuntimeError("LINE_CHANNEL_ACCESS_TOKEN と LINE_USER_ID を設定してください")
    sent = 0
    for i in range(0, len(bubbles), MAX_TEXTS_PER_PUSH):
        batch = bubbles[i:i + MAX_TEXTS_PER_PUSH]
        response = requests.post(
            LINE_API_URL,
            headers={"Authorization": f"Bearer {token}"},
            json={"to": user_id, "messages": [{"type": "text", "text": t} for t, _ in batch]},
            timeout=10,
        )
        response.raise_for_status()
        delivered = [h for _, group in batch for h in group]
        store.mark_notified((notify_key(h) for h in delivered), datetime.now(), db_path)
        sent += len(delivered)
    print(f"LINEに{sent}戸を通知しました", flush=True)
    return sent
