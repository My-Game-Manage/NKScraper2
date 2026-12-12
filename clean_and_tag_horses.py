"""
scripts/clean_and_tag_horses.py
既存の data/horses/*.json を軽量化し、updated_at と missing_fields を付与・クリーンアップする
"""

import json
import logging
from pathlib import Path
from datetime import datetime, timezone, timedelta

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def get_now_jst_iso() -> str:
    return datetime.now(timezone(timedelta(hours=9), 'JST')).isoformat(timespec='seconds')


def detect_missing_fields(horse_prof: dict) -> list:
    target_fields = ["sire", "dam", "bms", "birth_date", "trainer", "owner", "breeder"]
    missing = []
    for field in target_fields:
        val = str(horse_prof.get(field, "")).strip()
        if not val or val in ["-", "データなし", "不明", "None", "NoneNone"]:
            missing.append(field)
    return missing


def clean_and_tag_dir(dir_path_str: str = "data/horses"):
    target_dir = Path(dir_path_str)
    if not target_dir.exists():
        logger.info(f"ディレクトリが見つかりません: {target_dir}")
        return

    json_files = list(target_dir.glob("*.json"))
    logger.info(f"📂 {len(json_files)} 件の馬データJSONの軽量化＆タグ付けを開始します...")
    cleaned_count = 0

    now_iso = get_now_jst_iso()

    for jf in json_files:
        try:
            with open(jf, "r", encoding="utf-8") as fp:
                data = json.load(fp)

            if not isinstance(data, dict):
                continue

            # 不要テキストフィールドの削除
            data.pop("analyzed_data", None)
            data.pop("refine_history", None)

            prof = data.get("horse_prof", {}) if isinstance(data.get("horse_prof"), dict) else {}
            missing = detect_missing_fields(prof)

            data["updated_at"] = data.get("updated_at", now_iso)
            data["missing_fields"] = missing

            with open(jf, "w", encoding="utf-8") as fp:
                json.dump(data, fp, ensure_ascii=False, indent=2)

            cleaned_count += 1
        except Exception as e:
            logger.error(f"❌ エラー ({jf}): {e}")

    logger.info(f"✨ 完了: {cleaned_count} 件の馬データJSONを整理・更新しました。")


if __name__ == "__main__":
    clean_and_tag_dir("data/horses")
    clean_and_tag_dir("data_test/horses")