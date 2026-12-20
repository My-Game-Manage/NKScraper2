#!/usr/bin/env python3
"""missed_favorites_analysis を期間指定で一括生成する (2026-12-20)

使い方:
  python tools/generate_missed_range.py --from 20261101 --to 20261218
  python tools/generate_missed_range.py --from 20261101 --to 20261218 --category NAR
  python tools/generate_missed_range.py --from 20261101 --to 20261218 --out data/missed_range

日付ごとに JRA / NAR のレポートを生成し、件数サマリーを表示する。
照合データが無い日・カテゴリはスキップする。
"""
import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.core.verification.prediction_verifier import NkPredictionVerifier


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from", dest="date_from", required=True, help="開始日 YYYYMMDD")
    ap.add_argument("--to", dest="date_to", required=True, help="終了日 YYYYMMDD")
    ap.add_argument("--category", default="ALL", choices=["ALL", "JRA", "NAR"],
                    help="ALL=JRAとNAR両方 (既定)")
    ap.add_argument("--out", default="data/note_articles",
                    help="出力先フォルダ (既定 data/note_articles、日付フォルダを作る)")
    ap.add_argument("--test", action="store_true", help="テストデータを使う")
    args = ap.parse_args()

    start = datetime.strptime(args.date_from, "%Y%m%d")
    end = datetime.strptime(args.date_to, "%Y%m%d")
    categories = ["JRA", "NAR"] if args.category == "ALL" else [args.category]
    verifier = NkPredictionVerifier()
    out_root = Path(args.out)

    made, skipped = 0, 0
    day = start
    while day <= end:
        date_str = day.strftime("%Y%m%d")
        for cat in categories:
            report = verifier.generate_missed_favorites_report(
                date_str, category=cat, is_test=args.test)
            if "照合可能な予想・結果ペアが見つかりませんでした" in report:
                skipped += 1
                continue
            out_dir = out_root / date_str
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = out_dir / f"missed_favorites_analysis_{cat}_{date_str}.md"
            out_path.write_text(report, encoding="utf-8")
            made += 1
            # 件数サマリーを拾って表示
            counts = [ln.strip() for ln in report.splitlines() if "該当" in ln and "件" in ln]
            print(f"{date_str} {cat}: {out_path}  {' / '.join(counts)}")
        day += timedelta(days=1)
    print(f"完了: 生成{made}件 / スキップ{skipped}件")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
