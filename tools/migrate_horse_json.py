"""馬データJSONの一回限り移行スクリプト。

- horse_prof の日本語キーを英語キーへ変換し、日本語キーを削除する
- missing_fields を再計算して付与する (無いファイルにも追加)
- updated_at は変更しない (キャッシュ鮮度判定に影響させないため)
- horse_history は対象外 (日本語キーを参照するコードが多いため)

使い方:
  python tools/migrate_horse_json.py            # ドライラン (変更内容の集計のみ)
  python tools/migrate_horse_json.py --apply    # 実際に書き換える
  python tools/migrate_horse_json.py --apply --dir data_test/horses
"""
import argparse
import json
import shutil
from pathlib import Path

KEY_MAP = {
    "生年月日": "birth_date",
    "調教師": "trainer",
    "馬主": "owner",
    "生産者": "breeder",
    "産地": "birthplace",
    "セリ取引価格": "auction_price",
    "募集情報": "recruitment_info",
    "獲得賞金 (中央)": "prize_money_central",
    "獲得賞金 (地方)": "prize_money_local",
    "通算成績": "career_record",
    "主な勝鞍": "major_wins",
    "近親馬": "close_relatives",
    "父": "sire",
    "母": "dam",
    "母父": "bms",
    "母の父": "bms",
}
# dam_sire は formatter 等が参照するため残し、bms が無ければ複製する
MISSING_TARGET_FIELDS = ["sire", "dam", "bms", "birth_date", "trainer", "owner", "breeder"]
EMPTY_VALUES = {"", "-", "データなし", "不明", "None", "NoneNone"}


def profile_value(prof, field):
    val = prof.get(field)
    if isinstance(val, dict):
        return str(val.get("name", "")).strip()
    return str(val or "").strip()


def migrate_horse(data):
    """1頭分のdictを移行する。戻り値: (変更後dict, 変更点リスト, 未知の日本語キー)"""
    changes = []
    prof = dict(data.get("horse_prof") or {})

    for jp_key, en_key in KEY_MAP.items():
        if jp_key in prof:
            if en_key not in prof or profile_value(prof, en_key) in EMPTY_VALUES:
                prof[en_key] = prof[jp_key]
            del prof[jp_key]
            changes.append(f"キー変換 {jp_key} -> {en_key}")

    if "bms" not in prof and "dam_sire" in prof:
        prof["bms"] = prof["dam_sire"]
        changes.append("bms を dam_sire から補完")

    unknown_jp = [k for k in prof if any(ord(c) > 127 for c in k)]

    missing = [f for f in MISSING_TARGET_FIELDS
               if profile_value(prof, f) in EMPTY_VALUES]
    if data.get("missing_fields") != missing:
        changes.append(f"missing_fields {data.get('missing_fields')} -> {missing}")

    new_data = dict(data)
    new_data["horse_prof"] = prof
    # キー順を horse_id, horse_name, updated_at, missing_fields, ... に揃える
    ordered = {}
    for key in ("horse_id", "horse_name", "updated_at"):
        if key in new_data:
            ordered[key] = new_data.pop(key)
    ordered["missing_fields"] = missing
    new_data.pop("missing_fields", None)
    ordered.update(new_data)
    return ordered, changes, unknown_jp


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dir", default="data/horses")
    parser.add_argument("--apply", action="store_true", help="実際に書き換える (省略時はドライラン)")
    parser.add_argument("--backup", action="store_true", help="書き換え前に .bak を作る")
    args = parser.parse_args()

    target_dir = Path(args.dir)
    files = sorted(target_dir.glob("*.json"))
    if not files:
        print(f"対象ファイルがありません: {target_dir}")
        return

    changed = 0
    unknown_keys = {}
    errors = []
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            errors.append((path.name, str(e)))
            continue
        new_data, changes, unknown_jp = migrate_horse(data)
        for k in unknown_jp:
            unknown_keys[k] = unknown_keys.get(k, 0) + 1
        if changes:
            changed += 1
            if args.apply:
                if args.backup:
                    shutil.copy2(path, path.with_suffix(".json.bak"))
                path.write_text(
                    json.dumps(new_data, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )

    mode = "適用" if args.apply else "ドライラン"
    print(f"[{mode}] 対象 {len(files)}件 / 変更あり {changed}件 / エラー {len(errors)}件")
    if unknown_keys:
        print("未知の日本語キー (変換表に無いもの):", unknown_keys)
    for name, err in errors[:10]:
        print("  ERROR", name, err)
    if not args.apply and changed:
        print("実際に書き換えるには --apply を付けて再実行してください")


if __name__ == "__main__":
    main()
