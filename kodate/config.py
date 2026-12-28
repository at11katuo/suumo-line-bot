"""戸建てbotの設定。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class City:
    name: str
    suumo_slug: str   # SUUMOの市別ページのURLに入る名前（sc_fuchu の fuchu）


# 対象エリア。市を増やすときはここに1行足す（立川市はSTEP7完了後に追加する）。
CITIES: dict[str, City] = {
    "13206": City("府中市", "fuchu"),
    "13208": City("調布市", "chofu"),
    "13225": City("稲城市", "inagi"),
    # "13202": City("立川市", "tachikawa"),
}
TARGET_CITIES: dict[str, str] = {code: city.name for code, city in CITIES.items()}

# マンションbotの evaluations.db とは分ける。actions/cache は最後に保存した
# 実行の内容しか引き継がないため、共有すると片方の更新が消えうる。
DB_PATH = Path(__file__).resolve().parent.parent / "kodate.db"

# 合格条件（仕様書 第2章・第9章）
PRICE_MIN_MAN = 4_000
PRICE_MAX_MAN = 5_300
MIN_LAND_AREA_SQM = 100.0
MIN_LAND_RATIO = 0.60
