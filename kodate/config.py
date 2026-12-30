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
_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = _ROOT / "kodate.db"
CSV_PATH = _ROOT / "data_kodate.csv"   # 直近の一覧（画面の文字列のまま）

# 合格条件（仕様書 第2章・第9章）
PRICE_MIN_MAN = 4_000
PRICE_MAX_MAN = 5_300
MIN_LAND_AREA_SQM = 100.0
MIN_LAND_RATIO = 0.60

# 最寄り駅まで徒歩でこの分数以上（またはバス便のみ）なら「駅から遠い」フラグを立てる
# 20分の根拠は成約価格の分析（docs/kodate_plan.md「駅からの距離と成約価格」）
FAR_WALK_MIN = 20

# 建築年月がこれ以前なら「1981年以前の築」フラグを立てる。
# 登記上の建築日が1982年1月1日より前の家は、住宅ローン控除に耐震基準の証明が必要になる。
OLD_QUAKE_LAST_YM = "1981-12"

# 20年後の概算の前提。通知文に必ず併記する。
LOAN_RATE = 0.015          # 年利（2026年12月の変動金利の目安）
LOAN_YEARS = 35            # 元利均等・価格の全額を借入
HOLD_YEARS = 20
SELLING_COST_RATE = 0.033  # 売却時の仲介手数料
