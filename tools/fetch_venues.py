#!/usr/bin/env python3
"""会場ごとに間隔を空けて出馬表（馬DB含む）を順次フェッチする。

使い方:
  python tools/fetch_venues.py --date 20261214 --courses 水沢,川崎,金沢
  python tools/fetch_venues.py --date 20261214 --courses 水沢,川崎,金沢 --interval 600
  python tools/fetch_venues.py --date 20261213 --courses 中山,阪神,中京 --result

- 1会場分の main.py 実行が終わるたびに --interval 秒（既定600=10分）待ってから次会場へ進む。
- 最後の会場の後は待たない。
- main.py が異常終了した会場があれば、そこで全体を停止する（IP制限の疑いがあるため）。
  続行したい場合は --continue-on-error を付ける。
- --dry-run で実行コマンドと待ち時間だけ確認できる。
"""
import argparse
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def main():
    ap = argparse.ArgumentParser(description="会場ごとに間隔を空けてフェッチ")
    ap.add_argument("--date", required=True, help="対象日 YYYYMMDD")
    ap.add_argument("--courses", required=True, help="会場名またはコード（カンマ区切り）例: 水沢,川崎,金沢")
    ap.add_argument("--interval", type=int, default=600, help="会場間の待ち秒数（既定600=10分）")
    ap.add_argument("--result", action="store_true", help="出馬表ではなく結果取得（main.py --result）")
    ap.add_argument("--shutuba-only", action="store_true", help="馬DB取得なしで出馬表のみ")
    ap.add_argument("--continue-on-error", action="store_true", help="会場で失敗しても次へ進む")
    ap.add_argument("--dry-run", action="store_true", help="実行せずコマンドだけ表示")
    args = ap.parse_args()

    courses = [c.strip() for c in args.courses.split(",") if c.strip()]
    if not courses:
        print("会場が指定されていません")
        return 1

    print(f"対象日 {args.date} / 会場 {courses} / 間隔 {args.interval}秒"
          f" / {'結果取得' if args.result else '出馬表取得'}")
    start = datetime.now()
    for i, course in enumerate(courses):
        cmd = [sys.executable, "main.py", "--date", args.date, "--course", course]
        if args.result:
            cmd.append("--result")
        if args.shutuba_only:
            cmd.append("--shutuba_only")
        print(f"\n[{datetime.now():%H:%M:%S}] ({i + 1}/{len(courses)}) {course} 開始: {' '.join(cmd)}")
        if args.dry_run:
            rc = 0
        else:
            rc = subprocess.run(cmd, cwd=ROOT).returncode
        print(f"[{datetime.now():%H:%M:%S}] {course} 終了 (returncode={rc})")
        if rc != 0 and not args.continue_on_error:
            print("異常終了のため全体を停止します。IP制限（403/400）の可能性があります。"
                  "時間を置いて、残りの会場から再開してください。")
            return rc
        if i < len(courses) - 1:
            wake = datetime.now() + timedelta(seconds=args.interval)
            print(f"次の会場まで {args.interval}秒 待機します（再開予定 {wake:%H:%M:%S}）。"
                  "Ctrl+Cで中断できます。")
            if not args.dry_run:
                try:
                    time.sleep(args.interval)
                except KeyboardInterrupt:
                    print("\n中断しました。残りの会場は --courses で指定し直して再開してください。")
                    return 130
    print(f"\n全会場完了（所要 {datetime.now() - start}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
