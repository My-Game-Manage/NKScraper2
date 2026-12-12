"""data/results の過去結果から、既存の馬マスターへ戦績を追記する一回限りツール。

- 馬データ (data/horses/{horse_id}.json) が存在する馬だけが対象。
  存在しない馬は新規作成しない (骨組み馬を増やさないため)。
- 既に戦績にあるレース (race_id 一致、または 日付+開催+R 一致) は追記しない。
- horse_history の形式 (ヘッダ付きリスト / 辞書リスト) は元の形式を維持する。
- updated_at は変更しない。
- data/horse_index.json があれば、追記分に合わせて更新する。

使い方:
  python tools/backfill_history_from_results.py            # ドライラン
  python tools/backfill_history_from_results.py --apply --backup
"""
import argparse
import json
import re
import shutil
from pathlib import Path


def normalize_date(value):
    digits = re.sub(r"\D", "", str(value or ""))
    return digits[:8] if len(digits) >= 8 else ""


def iter_races(data):
    """結果JSON (辞書形式 / リスト形式) から (レース情報, 馬結果リスト) を返す。"""
    if isinstance(data, dict):
        rows = data.get("results") or data.get("horse_results") or []
        yield data, [r for r in rows if isinstance(r, dict)]
    elif isinstance(data, list) and len(data) >= 3 and isinstance(data[0], dict):
        yield data[0], [r for r in data[2:] if isinstance(r, dict)]


def build_history_row(race, h_res):
    """append_race_results_to_horse_masters と同じ形式の戦績1行を作る。"""
    d_str = normalize_date(race.get("target_date") or race.get("date"))
    race_track = str(race.get("race_track", ""))
    race_num = str(race.get("race_num", ""))
    w_str = ""
    if h_res.get("horse_weight"):
        diff = str(h_res.get("weight_diff", "0"))
        diff_str = f"({diff})" if not diff.startswith("(") else diff
        w_str = f"{h_res.get('horse_weight')}{diff_str}"
    return {
        "日付": d_str,
        "開催": race_track,
        "天気": str(race.get("weather", "")),
        "R": race_num,
        "レース名": str(race.get("race_name", "")),
        "頭数": str(race.get("_num_horses", "")),
        "枠番": str(h_res.get("bracket_num", "")),
        "馬番": str(h_res.get("horse_num", "")),
        "オッズ": str(h_res.get("odds", "")),
        "人気": str(h_res.get("popularity", "")),
        "着順": str(h_res.get("rank", "")),
        "騎手": str(h_res.get("jockey", "")),
        "斤量": str(h_res.get("weight_carried", "")),
        "距離": f"{race.get('race_type', '')}{race.get('race_distance', '')}",
        "馬場": str(race.get("condition", "")),
        "タイム": str(h_res.get("time", "")),
        "着差": str(h_res.get("margin", "")),
        "通過": str(h_res.get("passing_order", "")),
        "上り": str(h_res.get("last3f", "")),
        "馬体重": w_str,
        "race_id": str(race.get("race_id", "")),
        "target_date": d_str,
        "race_track": race_track,
        "race_num": race_num,
    }


def history_rows_as_dicts(history):
    """戦績を辞書リストとして読む (ヘッダ付きリスト形式にも対応)。"""
    if not history:
        return [], None
    if isinstance(history[0], (list, tuple)):
        header = [str(c).strip() for c in history[0]]
        rows = []
        for row in history[1:]:
            if isinstance(row, (list, tuple)):
                rows.append({k: str(v).strip() if v is not None else ""
                             for k, v in zip(header, row)})
        return rows, header
    return [r for r in history if isinstance(r, dict)], None


def row_key(row):
    race_id = str(row.get("race_id", "")).strip()
    if race_id:
        return ("id", race_id)
    return ("dtr", normalize_date(row.get("日付") or row.get("target_date")),
            str(row.get("開催") or row.get("race_track", "")),
            str(row.get("R") or row.get("race_num", "")))


def row_date(row):
    return normalize_date(row.get("日付") or row.get("target_date"))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--results-dir", default="data/results")
    parser.add_argument("--horses-dir", default="data/horses")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--backup", action="store_true")
    args = parser.parse_args()

    results_dir = Path(args.results_dir)
    horses_dir = Path(args.horses_dir)

    # 結果を馬ごとに集める
    by_horse = {}
    race_count = 0
    for path in sorted(results_dir.rglob("*.json")):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        for race, rows in iter_races(data):
            race_count += 1
            race = dict(race)
            race["_num_horses"] = len(rows)
            for h_res in rows:
                horse_id = str(h_res.get("horse_id", "")).strip()
                if horse_id:
                    by_horse.setdefault(horse_id, []).append(build_history_row(race, h_res))

    matched = unmatched = added_rows = already = updated_horses = 0
    index_updates = {}

    for horse_id, new_rows in by_horse.items():
        horse_path = horses_dir / f"{horse_id}.json"
        if not horse_path.exists():
            unmatched += 1
            continue
        matched += 1
        try:
            horse = json.loads(horse_path.read_text(encoding="utf-8"))
        except Exception:
            continue

        existing, header = history_rows_as_dicts(horse.get("horse_history") or [])
        existing_keys = {row_key(r) for r in existing}
        # 日付+開催+R のキーでも重複判定する (race_id が無い旧戦績対策)
        existing_dtr = {("dtr", row_date(r),
                         str(r.get("開催") or r.get("race_track", "")),
                         str(r.get("R") or r.get("race_num", ""))) for r in existing}

        to_add = []
        for row in new_rows:
            dtr = ("dtr", row_date(row), row["race_track"], row["race_num"])
            if row_key(row) in existing_keys or dtr in existing_dtr:
                already += 1
                continue
            existing_keys.add(row_key(row))
            existing_dtr.add(dtr)
            to_add.append(row)

        if not to_add:
            continue
        added_rows += len(to_add)
        updated_horses += 1
        merged = sorted(existing + to_add, key=row_date, reverse=True)
        index_updates[horse_id] = max(row_date(r) for r in merged if row_date(r))

        if args.apply:
            if header is not None:
                # 元のヘッダ付きリスト形式を維持する。
                # ヘッダに無い項目 (race_id等) は落ちるが、重複判定は日付+開催+Rで可能。
                horse["horse_history"] = [header] + [
                    [str(r.get(col, "")) for col in header] for r in merged
                ]
            else:
                horse["horse_history"] = merged
            if args.backup:
                shutil.copy2(horse_path, horse_path.with_suffix(".json.bak"))
            horse_path.write_text(
                json.dumps(horse, ensure_ascii=False, indent=2), encoding="utf-8")

    # 馬インデックスがあれば追記分を反映
    index_path = horses_dir.parent / "horse_index.json"
    if args.apply and index_updates and index_path.exists():
        try:
            index = json.loads(index_path.read_text(encoding="utf-8"))
            horses = index.get("horses", {})
            for horse_id, latest in index_updates.items():
                entry = horses.setdefault(horse_id, {})
                for key in ("history_latest_date", "last_known_race_date"):
                    if latest > entry.get(key, ""):
                        entry[key] = latest
            index_path.write_text(
                json.dumps(index, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"馬インデックス更新: {len(index_updates)}頭")
        except Exception as e:
            print(f"馬インデックス更新失敗 (build_horse_index.py の再実行で代替可): {e}")

    mode = "適用" if args.apply else "ドライラン"
    print(f"[{mode}] 結果レース {race_count}件 / 結果中の馬 {len(by_horse)}頭")
    print(f"  馬データあり {matched}頭 / なし (対象外) {unmatched}頭")
    print(f"  追記対象 {added_rows}走 ({updated_horses}頭) / 既存のためスキップ {already}走")
    if not args.apply and added_rows:
        print("実際に書き換えるには --apply を付けて再実行してください")


if __name__ == "__main__":
    main()
