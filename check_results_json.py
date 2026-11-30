import json
from pathlib import Path
import sys
import pandas as pd


def verify_results_json(target_date: str = None, is_test: bool = False):
    """
    保存済みJSONのデータ構造・着順の数値化可能性・必須キーの存在をチェックするスクリプト
    """
    base_dir = Path("data_test/results") if is_test else Path("data/results")
    if not base_dir.exists():
        print(f"❌ ディレクトリが存在しません: {base_dir}")
        return

    pattern = f"*{target_date}*-result-*.json" if target_date else "*.json"
    json_files = list(base_dir.rglob(pattern))

    if not json_files:
        print(f"⚠️ 対象のJSONファイルが見つかりません (検索パターン: {pattern})")
        return

    print(f"🔍 全 {len(json_files)} 件の JSON ファイルを検査中...\n")

    corrupted_files = []
    empty_result_files = []
    all_rank_na_files = []
    missing_id_files = []

    for file_path in json_files:
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                payload = json.load(f)

            results = payload.get("results", [])
            if not results:
                empty_result_files.append(str(file_path))
                print(f"[警告: レース結果空] {file_path}")
                continue

            df = pd.DataFrame(results)

            # 着順カラムの確認
            rank_col = "rank" if "rank" in df.columns else ("着順" if "着順" in df.columns else None)
            if not rank_col:
                all_rank_na_files.append(str(file_path))
                print(f"[エラー: 着順キーなし] {file_path}")
                continue

            # 数値変換テスト
            non_numeric_tokens = ["取", "除", "中", "失", "取消", "除外", "中止", "失格", "データなし", ""]
            ranks_replaced = df[rank_col].replace(non_numeric_tokens, pd.NA)
            numeric_ranks = pd.to_numeric(ranks_replaced, errors="coerce")

            if numeric_ranks.isna().all():
                all_rank_na_files.append(str(file_path))
                print(f"[重大: 着順全件NA] {file_path}")

            # 騎手ID / 厩舎ID の有無
            has_jockey = "jockey_id" in df.columns or "jockey" in df.columns
            has_stable = "stable_id" in df.columns or "stable" in df.columns
            if not (has_jockey and has_stable):
                missing_id_files.append(str(file_path))
                print(f"[警告: 人事ID欠落] {file_path}")

        except Exception as e:
            corrupted_files.append((str(file_path), str(e)))
            print(f"[エラー: 読み込み失敗] {file_path} - {e}")

    print("\n" + "=" * 50)
    print("📊 データ構造診断レポート結果")
    print("=" * 50)
    print(f"・総検査ファイル数      : {len(json_files)}")
    print(f"・破損ファイル数        : {len(corrupted_files)}")
    print(f"・結果リスト空ファイル数: {len(empty_result_files)}")
    print(f"・着順全件NAファイル数  : {len(all_rank_na_files)}")
    print(f"・騎手/厩舎ID欠落ファイル: {len(missing_id_files)}")
    print("=" * 50)

    if all_rank_na_files:
        print("\n⚠️ 以下のファイルで着順がすべて NA となっています（スクレイピング結果の要確認）:")
        for fpath in all_rank_na_files:
            print(f"  - {fpath}")


if __name__ == "__main__":
    date_arg = sys.argv[1] if len(sys.argv) > 1 else None
    verify_results_json(target_date=date_arg)
