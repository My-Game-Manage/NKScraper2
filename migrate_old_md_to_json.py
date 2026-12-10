"""
scripts/migrate_old_md_to_json.py
旧形式の個別予想Markdown (_prediction.md) を一括読み込みし、
新形式の構造化JSON (data/predictions/{YYYYMMDD}/{会場}_predictions.json) へ移行変換するスクリプト
"""

import os
import re
import json
import logging
from pathlib import Path
from typing import Dict, List, Any

# 既存モジュールのインポート
from src.core.verification.prediction_verifier import NkPredictionVerifier
from src.core.reporting.writer import NkWriter

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def migrate_old_predictions(base_dir_path: str = "data", backup_old_md: bool = False):
    """
    旧形式の個別予想Markdownを読み込んで日付・会場ごとのJSONファイルに変換統合する
    """
    base_dir = Path(base_dir_path)
    pred_root = base_dir / "predictions"

    if not pred_root.exists():
        logger.warning(f"⚠️ 対象ディレクトリが見つかりません: {pred_root}")
        return

    verifier = NkPredictionVerifier(base_dir=base_dir)
    writer = NkWriter(base_dir=base_dir)

    # 1. すべての旧形式Markdownファイルを探索
    md_files = list(pred_root.glob("**/*_prediction.md"))
    if not md_files:
        logger.info("🎉 移行対象となる旧形式の *_prediction.md ファイルは存在しません（移行完了済み）。")
        return

    logger.info(f"📂 合計 {len(md_files)} 件の旧形式予想Markdownファイルを検出しました。変換を開始します...")

    # (YYYYMMDD, 会場) ごとに予想データをグループ化
    # 構造: grouped_data[(date_str, track_name)][race_num] = pred_dict
    grouped_data: Dict[tuple, Dict[int, Dict[str, Any]]] = {}

    converted_count = 0

    for md_path in md_files:
        try:
            filename = md_path.name
            # ファイル名から日付・会場・レース番号を抽出
            # 例: 20261209-名古屋01R_prediction.md や 20261209-名古屋01R_sim_prediction.md
            match = re.search(r"(\d{8})-(.+?)(\d+)R", filename)
            if not match:
                # フォルダパスから補填 (data/predictions/20261209/名古屋/...)
                date_str = md_path.parent.parent.name if md_path.parent.name != "predictions" else md_path.parent.name
                track_name = md_path.parent.name if md_path.parent.name != "predictions" else "その他"
                r_match = re.search(r"(\d+)R", filename)
                r_num_int = int(r_match.group(1)) if r_match else 1
            else:
                date_str = match.group(1)
                track_name = match.group(2)
                r_num_int = int(match.group(3))

            with open(md_path, "r", encoding="utf-8") as fp:
                content = fp.read()

            # Markdownをパースして辞書化
            parsed_res = verifier.parse_prediction_markdown(content)
            
            # データ構造の調整
            race_info = {
                "target_date": date_str,
                "race_track": track_name,
                "race_num": str(r_num_int),
                "race_name": parsed_res.get("race_title", "")
            }
            
            pred_item = {
                "race_info": race_info,
                "predictions": parsed_res.get("predictions", []),
                "recommended_bets": parsed_res.get("recommended_bets", {}),
                "race_diagnosis": {
                    "short_summary": "旧データから自動移行された予想データです。"
                }
            }

            key = (date_str, track_name)
            if key not in grouped_data:
                grouped_data[key] = {}
            
            grouped_data[key][r_num_int] = pred_item
            converted_count += 1

        except Exception as e:
            logger.error(f"❌ ファイル変換失敗 ({md_path}): {e}")

    # 2. グループごとに data/predictions/{target_date}/{会場}_predictions.json へ保存
    saved_json_files = []
    for (d_str, t_name), race_map in grouped_data.items():
        # レース番号順に並び替え
        sorted_races = [race_map[r_num] for r_num in sorted(race_map.keys())]
        
        track_data = {
            "target_date": d_str,
            "track_name": t_name,
            "race_count": len(sorted_races),
            "predictions": sorted_races
        }

        # JSON保存
        saved_path = writer.save_prediction_json(
            target_date=d_str,
            track_name=t_name,
            predictions_data=track_data,
            is_test=(base_dir_path == "data_test")
        )
        saved_json_files.append(saved_path)

    logger.info(f"✨ 成功: {converted_count} 件のMarkdownから {len(saved_json_files)} 件の統合JSONを作成しました！")

    # 3. オプション: 旧Markdownファイルのバックアップ移動・削除
    if backup_old_md:
        backup_dir = base_dir / "predictions_md_backup"
        logger.info(f"📦 旧Markdownファイルをバックアップフォルダ ({backup_dir}) へ移動しています...")
        for md_path in md_files:
            rel = md_path.relative_to(pred_root)
            dest = backup_dir / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            os.rename(md_path, dest)
        logger.info("✅ 旧Markdownファイルの移動が完了しました。")


if __name__ == "__main__":
    logger.info("🚀 過去の予想Markdownから構造化JSONへの移行スクリプトを開始します...")
    # data ディレクトリ内の移行を実行（バックアップ移動を行う場合は backup_old_md=True）
    migrate_old_predictions(base_dir_path="data", backup_old_md=False)