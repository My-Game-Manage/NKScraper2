"""
fix_corrupted_results.py
既存の壊れた結果JSON (*.md.json や List構造) を正常な *.json および Dict構造へ一括修復する
"""

import json
import logging
from pathlib import Path

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def repair_results_dir(base_dir_str: str = "data"):
    results_dir = Path(base_dir_str) / "results"
    if not results_dir.exists():
        logger.info(f"ディレクトリが存在しません: {results_dir}")
        return

    json_files = list(results_dir.glob("**/*.json")) + list(results_dir.glob("**/*.md.json"))
    repaired_count = 0

    for jf in json_files:
        try:
            # 1. リネーム処理 (*.md.json -> *.json)
            new_path = jf
            if jf.name.endswith(".md.json"):
                new_name = jf.name.replace(".md.json", ".json")
                new_path = jf.parent / new_name
                jf.rename(new_path)
                logger.info(f"🔄 ファイル名をリネームしました: {jf.name} -> {new_name}")

            # 2. データ構造の修復 (List -> Dict)
            with open(new_path, "r", encoding="utf-8") as fp:
                data = json.load(fp)

            if isinstance(data, list):
                r_info = data[0] if len(data) > 0 and isinstance(data[0], dict) else {}
                p_info = data[1] if len(data) > 1 and isinstance(data[1], dict) else {}
                h_results = data[2:] if len(data) > 2 else []

                d_str = str(r_info.get("target_date", "")).replace("-", "")
                r_id = str(r_info.get("race_id", ""))
                r_track = str(r_info.get("race_track", ""))
                r_num = str(r_info.get("race_num", ""))

                repaired_dict = {
                    "race_id": r_id,
                    "target_date": d_str,
                    "race_track": r_track,
                    "race_num": r_num,
                    "race_name": r_info.get("race_name", ""),
                    "race_type": r_info.get("race_type", ""),
                    "race_distance": r_info.get("race_distance", ""),
                    "condition": r_info.get("condition", ""),
                    "payouts": p_info,
                    "results": h_results,
                }
                for k, v in r_info.items():
                    if k not in repaired_dict:
                        repaired_dict[k] = v

                with open(new_path, "w", encoding="utf-8") as fp:
                    json.dump(repaired_dict, fp, ensure_ascii=False, indent=2)

                logger.info(f"🛠️ データ構造を Dict へ修復しました: {new_path}")
                repaired_count += 1

        except Exception as e:
            logger.error(f"❌ 修復エラー ({jf}): {e}")

    logger.info(f"✨ 完了: 合計 {repaired_count} 件の結果ファイルを修復しました。")


if __name__ == "__main__":
    repair_results_dir("data")
    repair_results_dir("data_test")