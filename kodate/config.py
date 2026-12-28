"""戸建てbotの設定。"""

from __future__ import annotations

from pathlib import Path

# 対象エリア。市を増やすときはここに1行足す（立川市はSTEP7完了後に追加する）。
TARGET_CITIES: dict[str, str] = {
    "13206": "府中市",
    "13208": "調布市",
    "13225": "稲城市",
    # "13202": "立川市",
}

# マンションbotの evaluations.db とは分ける。actions/cache は最後に保存した
# 実行の内容しか引き継がないため、共有すると片方の更新が消えうる。
DB_PATH = Path(__file__).resolve().parent.parent / "kodate.db"
