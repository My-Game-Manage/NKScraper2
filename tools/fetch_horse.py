"""馬IDを指定して馬データだけをピンポイント取得し、既存マスターへ差分マージする。

使い方:
  python tools/fetch_horse.py 2024106264
  python tools/fetch_horse.py 2024106264,2024105444
  python tools/fetch_horse.py 2024106264 --dry-run   # 取得せず現状だけ表示

保存は writer.save_horse_to_json 経由なので、既存データとの差分マージ
（プロフィールは非空の新値で更新、戦績は新しい取得分を採用、
欠損項目の再判定、updated_at管理）がそのまま効く。
403/400を検知したら即座に全体を停止する。
"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def current_status(horse_id):
    path = f"data/horses/{horse_id}.json"
    if not os.path.exists(path):
        return "未取得", None
    try:
        data = json.load(open(path, encoding="utf-8"))
    except Exception:
        return "破損", None
    history = data.get("horse_history") or []
    prof = data.get("horse_prof") or {}
    missing = data.get("missing_fields") or []
    return (f"既存あり（戦績{len(history)}走 / プロフィール{len(prof)}項目"
            f" / 欠損{missing if missing else 'なし'} / updated_at={data.get('updated_at', '?')}）"), data


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("horse_ids", help="馬ID（カンマ区切りで複数可）")
    ap.add_argument("--dry-run", action="store_true", help="取得せず現状だけ表示")
    args = ap.parse_args()

    horse_ids = [h.strip() for h in args.horse_ids.split(",") if h.strip()]
    if not horse_ids:
        print("馬IDを指定してください")
        return 1

    for hid in horse_ids:
        status, _ = current_status(hid)
        print(f"{hid}: {status}")
    if args.dry_run:
        print("dry-runのため取得しません")
        return 0

    from src.client.scraper import NkScraper

    scraper = NkScraper()
    ok = ng = 0
    try:
        for hid in horse_ids:
            if scraper.block_detected:
                print("アクセス制限を検知したため停止します")
                break
            _, existing = current_status(hid)
            horse = {
                "horse_id": hid,
                "horse_name": (existing or {}).get("horse_name", ""),
                "horse_url": f"https://db.netkeiba.com/horse/{hid}/",
            }
            data = scraper._fetch_single_horse(horse)
            if scraper.block_detected:
                print(f"アクセス制限を検知したため停止します（{hid}）")
                ng += 1
                break
            if not data or (not data.get("horse_history") and not data.get("horse_prof")):
                print(f"取得失敗: {hid}（既存データは変更していません）")
                ng += 1
                continue
            if not data.get("horse_name"):
                data["horse_name"] = horse["horse_name"]
            scraper.horse_index.update_from_fetch(hid, data)
            scraper.writer.save_horse_to_json(horse_data=data, horse_id=hid)
            status, _ = current_status(hid)
            print(f"取得・マージOK: {hid} {data.get('horse_name', '')} → {status}")
            ok += 1
    finally:
        scraper.close()
    print(f"成功 {ok} / 失敗 {ng}")
    return 0 if ng == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
