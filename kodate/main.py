"""
戸建てbotの実行入口。

    python -m kodate.main           # 保存も送信もしない（詳細ページは3件だけ試す）
    python -m kodate.main --send    # kodate.db に保存し、LINEに通知する
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter

from kodate.collect import collect
from kodate.notify_kodate import notify


def run(*, dry_run: bool = True) -> int:
    result = collect(dry_run=dry_run)
    for r in result.city_results:
        print(f"{r.city_name}: 総件数表示{r.total_count} / 取得{len(r.listings)}", flush=True)
        for problem in r.problems:
            # ::warning:: は GitHub Actions の画面に警告として表示される
            print(f"::warning::{r.city_name}: {problem}", flush=True)
    verdicts = Counter(h.evaluation.verdict for h in result.houses)
    print(f"{len(result.houses)}戸を判定: {dict(verdicts)} / 判定保留{len(result.pending)}件", flush=True)

    notify(result.houses, dry_run=dry_run)

    # 取れた市の通知は済ませたうえで、丸ごと取れなかった市があれば失敗として知らせる
    broken = [r.city_name for r in result.city_results if r.problems and not r.listings]
    if broken:
        print(f"::error::一覧を取得できなかった市: {'、'.join(broken)}", flush=True)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="中古戸建を判定してLINEに通知する")
    parser.add_argument("--send", action="store_true", help="DBに保存しLINEに送る（既定は表示だけ）")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    return run(dry_run=not args.send)


if __name__ == "__main__":
    sys.exit(main())
