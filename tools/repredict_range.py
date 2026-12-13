"""期間指定で予想を再生成するツール。

出馬表データのある日付について
    python main.py --predict --date YYYYMMDD
を順に実行する。ネット取得は行わない (出馬表JSONを読むだけ)。

使い方:
    python tools/repredict_range.py --from 20261101 --to 20261212
    python tools/repredict_range.py --from 20261101 --to 20261212 --dry-run

- data/shutuba/ にその日付のファイルが無い日はスキップする
- 1日分が失敗しても止まらず、最後に成功/失敗/スキップを集計する
- ログは repredict_YYYYMMDD-HHMMSS.log に残す
"""

import argparse
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path


def daterange(start: str, end: str):
    d = datetime.strptime(start, "%Y%m%d")
    last = datetime.strptime(end, "%Y%m%d")
    while d <= last:
        yield d.strftime("%Y%m%d")
        d += timedelta(days=1)


def has_shutuba(date: str, shutuba_dir: Path) -> bool:
    return shutuba_dir.exists() and any(shutuba_dir.glob(f"**/*{date}*.json"))


def main() -> int:
    ap = argparse.ArgumentParser(description="期間指定で予想を再生成")
    ap.add_argument("--from", dest="date_from", required=True, help="開始日 YYYYMMDD")
    ap.add_argument("--to", dest="date_to", required=True, help="終了日 YYYYMMDD")
    ap.add_argument("--python", default=sys.executable, help="使うPython (既定: 現在のPython)")
    ap.add_argument("--dry-run", action="store_true", help="実行せず対象日だけ表示")
    args = ap.parse_args()

    root = Path(__file__).resolve().parent.parent
    shutuba_dir = root / "data" / "shutuba"
    log_path = root / f"repredict_{datetime.now():%Y%m%d-%H%M%S}.log"

    ok, failed, skipped = [], [], []
    with open(log_path, "w", encoding="utf-8") as log:
        for date in daterange(args.date_from, args.date_to):
            if not has_shutuba(date, shutuba_dir):
                print(f"{date}: 出馬表なし -> スキップ")
                skipped.append(date)
                continue
            cmd = [args.python, "main.py", "--predict", "--date", date]
            print(f"{date}: {' '.join(cmd)}")
            if args.dry_run:
                ok.append(date)
                continue
            log.write(f"\n===== {date} =====\n")
            proc = subprocess.run(
                cmd, cwd=root, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True,
            )
            log.write(proc.stdout or "")
            log.flush()
            if proc.returncode == 0:
                ok.append(date)
            else:
                print(f"{date}: 失敗 (終了コード {proc.returncode}) ログ参照")
                failed.append(date)

    print(f"\n完了: 成功 {len(ok)}日 / 失敗 {len(failed)}日 / スキップ {len(skipped)}日")
    if failed:
        print("失敗した日:", ", ".join(failed))
    print(f"ログ: {log_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
