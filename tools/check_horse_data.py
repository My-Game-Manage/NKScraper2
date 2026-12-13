"""その日の予想に必要な馬データが揃っているかチェックし、欠損分を個別取得する。

使い方:
  python tools/check_horse_data.py --date 20261213
  python tools/check_horse_data.py --date 20261213 --fetch
  python tools/check_horse_data.py --horse-id 2024104575 --fetch

チェック内容:
  - 出馬表の全馬について data/horses/{horse_id}.json の有無
  - ファイルはあるが horse_history が空 (取得失敗の残骸) かどうか
--fetch 指定時は欠損分だけを1頭ずつ取得チャレンジする。
403/400を検知したら即座に全体を停止する (既存のサーキットブレーカー)。
"""
import argparse, glob, json, os, sys
from datetime import datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

def shutuba_horses(date):
    horses = {}
    for f in glob.glob(f"data/shutuba/**/{date}-*.json", recursive=True):
        try:
            d = json.load(open(f, encoding="utf-8"))
        except Exception:
            continue
        for h in d.get("shutuba_horses", []) or []:
            hid = str(h.get("horse_id", "")).strip()
            if hid:
                horses[hid] = {"horse_id": hid, "horse_name": h.get("horse_name", ""),
                               "horse_url": h.get("horse_url") or f"https://db.netkeiba.com/horse/{hid}/"}
    return horses

def status(hid):
    path = f"data/horses/{hid}.json"
    if not os.path.exists(path):
        return "missing"
    try:
        d = json.load(open(path, encoding="utf-8"))
    except Exception:
        return "broken"
    if not d.get("horse_history"):
        return "empty_history"
    return "ok"

def fetch_one(scraper, horse):
    data = scraper._fetch_single_horse(horse)
    if not data or not data.get("horse_history"):
        return False
    data["updated_at"] = datetime.now().strftime("%Y%m%d")
    data.pop("is_freshly_scraped", None)
    os.makedirs("data/horses", exist_ok=True)
    with open(f"data/horses/{horse['horse_id']}.json", "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    return True

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", help="対象日 YYYYMMDD")
    ap.add_argument("--horse-id", action="append", default=[], help="個別指定 (複数可)")
    ap.add_argument("--fetch", action="store_true", help="欠損分を取得チャレンジする")
    args = ap.parse_args()

    horses = shutuba_horses(args.date) if args.date else {}
    for hid in args.horse_id:
        horses[hid] = {"horse_id": hid, "horse_name": "",
                       "horse_url": f"https://db.netkeiba.com/horse/{hid}/"}
    if not horses:
        print("対象馬がありません (--date か --horse-id を指定)")
        return

    groups = {}
    for hid, h in horses.items():
        groups.setdefault(status(hid), []).append(h)
    print(f"対象 {len(horses)}頭: " + " / ".join(f"{k} {len(v)}" for k, v in sorted(groups.items())))
    lacking = groups.get("missing", []) + groups.get("empty_history", []) + groups.get("broken", [])
    for h in lacking:
        print(f"  欠損: {h['horse_id']} {h['horse_name']}")
    if not lacking:
        print("全頭揃っています")
        return
    if not args.fetch:
        print("取得するには --fetch を付けて再実行")
        return

    from src.client.scraper import NkScraper
    scraper = NkScraper()
    ok = ng = 0
    try:
        for h in lacking:
            if scraper.block_detected:
                print("アクセス制限を検知したため停止します")
                break
            if fetch_one(scraper, h):
                ok += 1
                print(f"  取得OK: {h['horse_id']} {h['horse_name']}")
            else:
                ng += 1
                print(f"  取得失敗: {h['horse_id']} {h['horse_name']}")
    finally:
        scraper.close()
    print(f"取得成功 {ok} / 失敗 {ng} / 残り欠損 {len(lacking) - ok}")

if __name__ == "__main__":
    main()
