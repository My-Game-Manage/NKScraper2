"""
writer.py - データ保存ユーティリティモジュール

スクレイピング結果（JSONデータ、note投稿用Markdown）のファイル保存と
ディレクトリ自動生成を管理します。
"""

import os
import json
import logging
from pathlib import Path
from typing import List, Dict, Any, Optional, Union

# date_utils から年月抽出ヘルパーをインポート
try:
    from src.utils.date_utils import extract_year_month
except ImportError:
    def extract_year_month(date_val: str) -> tuple[str, str]:
        digits = "".join(filter(str.isdigit, str(date_val)))
        if len(digits) >= 6:
            return digits[:4], digits[4:6]
        return "unknown", "unknown"

logger = logging.getLogger(__name__)


class NkWriter:
    """レースデータおよび分析レポートのローカル保存を担当するクラス"""

    def __init__(self, base_dir: Union[str, Path] = "data", test_base_dir: Union[str, Path] = "data_test"):
        self.base_dir = Path(base_dir)
        self.test_base_dir = Path(test_base_dir)
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.test_base_dir.mkdir(parents=True, exist_ok=True)

    def save_as_markdown(
        self,
        target_date: str,
        track_name: str,
        filename: str,
        contents: str,
        is_test: bool = False,
    ) -> Path:
        """
        内容をMarkdownファイルとして指定のディレクトリ構造に保存する (note投稿用成果物等)

        Args:
            target_date (str): 対象日付 (例: "20261011")
            track_name (str): 会場名/ディレクトリ構造 (例: "protocols/浦和" または "reports")
            filename (str): 保存ファイル名 (例: "logic-浦和-latest.md")
            contents (str): 保存するMarkdown文字列
            is_test (bool): テスト保存用フラグ (Trueの場合 data_test 配下に保存)

        Returns:
            Path: 保存されたファイルのパス
        """
        base_dir = self.test_base_dir if is_test else self.base_dir
        save_dir = base_dir / target_date / track_name
        save_dir.mkdir(parents=True, exist_ok=True)

        file_path = save_dir / filename

        if file_path.exists():
            logger.info(f"既存ファイルを上書きします: {file_path}")

        with open(file_path, "w", encoding="utf-8") as f:
            f.write(contents)

        logger.info(f"Markdown保存完了: {file_path}")
        return file_path

    def save_shutuba_to_json(
        self,
        race_info_dict: Dict[str, Any],
        race_id: str,
        race_track: str,
        race_num: str,
        target_date: str = "",
        is_test: bool = False,
    ) -> Optional[Path]:
        """
        出馬表データを data/shutuba/YYYY/MM/ 階層に構造化JSONとして保存する

        Args:
            race_info_dict (Dict[str, Any]): fetch_race_info_by_id の戻り値辞書
            race_id (str): レースID
            race_track (str): 競馬場名
            race_num (str): レース番号
            target_date (str): 対象日付
            is_test (bool): テスト環境フラグ

        Returns:
            Optional[Path]: 保存されたJSONファイルのパス (空データ・不完全データの場合は None)
        """
        info = race_info_dict.get("race_info", {}) if isinstance(race_info_dict, dict) else {}
        shutuba_horses = race_info_dict.get("shutuba_horses", []) if isinstance(race_info_dict, dict) else []

        # タイムアウト等で出走馬データがない・または空データの場合はファイルを生成しない
        if not shutuba_horses:
            logger.warning(f"⚠️ 出走馬データ(shutuba_horses)が空のため、出馬表JSONの保存をスキップします: race_id={race_id}")
            return None

        base_dir = Path("data_test/shutuba") if is_test else Path("data/shutuba")

        if target_date:
            year, month = extract_year_month(target_date)
            save_dir = base_dir / year / month if year and month else base_dir
        else:
            save_dir = base_dir

        save_dir.mkdir(parents=True, exist_ok=True)

        formatted_rnum = str(race_num).zfill(2)
        json_filename = f"{target_date}-{race_track}{formatted_rnum}R.json" if target_date and race_track else f"{race_id}.json"
        file_path = save_dir / json_filename

        payload = {
            "race_id": race_id,
            "race_track": race_track,
            "race_num": race_num,
            "target_date": target_date,
            "race_name": info.get("race_name", ""),
            "race_grade": info.get("race_grade", ""),
            "race_type": info.get("race_type", ""),
            "race_distance": info.get("race_distance", ""),
            "weather": info.get("weather", ""),
            "condition": info.get("condition", ""),
            "race_class": info.get("race_class", ""),
            "shutuba_horses": shutuba_horses,
            "results": shutuba_horses,  # 予想モジュールとの後方互換性キー
        }

        try:
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            logger.info(f"出馬表JSONの保存に成功しました: {file_path}")
        except Exception as e:
            logger.error(f"出馬表JSONの保存に失敗しました ({file_path}): {e}")
            raise e

        return file_path

    def save_race_result_to_json(
        self,
        data_list: List[Dict[str, Any]],
        race_id: str,
        race_track: str,
        race_num: str,
        target_date: str = "",
        filename: str = "",
        is_test: bool = False,
    ) -> Optional[Path]:
        """
        レース結果データを data/results/YYYY/MM/ 階層に構造化JSONとして保存する
        """
        results_list = data_list[2:] if len(data_list) > 2 else []
        if not results_list:
            logger.warning(f"⚠️ レース結果データが空のため、JSONの保存をスキップします: race_id={race_id}")
            return None

        base_dir = Path("data_test/results") if is_test else Path("data/results")

        if target_date:
            year, month = extract_year_month(target_date)
            save_dir = base_dir / year / month if year and month else base_dir
        else:
            save_dir = base_dir

        save_dir.mkdir(parents=True, exist_ok=True)

        md_path = Path(filename) if filename else Path(f"{race_id}.md")
        json_filename = md_path.with_suffix(".json").name
        file_path = save_dir / json_filename

        race_info = data_list[0] if len(data_list) > 0 and isinstance(data_list[0], dict) else {}
        payouts_info = data_list[1] if len(data_list) > 1 and isinstance(data_list[1], dict) else {}

        payload = {
            "race_id": race_id,
            "race_track": race_track,
            "race_num": race_num,
            "target_date": target_date,
            "race_name": race_info.get("race_name", ""),
            "race_grade": race_info.get("race_grade", ""),
            "race_type": race_info.get("race_type", ""),
            "race_distance": race_info.get("race_distance", ""),
            "weather": race_info.get("weather", ""),
            "condition": race_info.get("condition", ""),
            "race_class": race_info.get("race_class", ""),
            "results": results_list,
            "payouts": payouts_info,
        }

        try:
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            logger.info(f"レース結果のJSON保存に成功しました: {file_path}")
        except Exception as e:
            logger.error(f"レース結果のJSON保存に失敗しました ({file_path}): {e}")
            raise e

        return file_path

    def save_horse_to_json(
        self,
        horse_data: Dict[str, Any],
        horse_id: str,
        target_date: str = "",
        is_test: bool = False,
    ) -> Path:
        """
        個別の馬データを日付によらない汎用フォルダ data/horses/ 配下に {horse_id}.json として直接保存（上書き更新）する
        """
        base_dir = Path("data_test/horses") if is_test else Path("data/horses")
        base_dir.mkdir(parents=True, exist_ok=True)

        file_path = base_dir / f"{horse_id}.json"

        payload = {
            "horse_id": horse_id,
            "horse_name": horse_data.get("horse_name", ""),
            "updated_at": target_date,
            "horse_prof": horse_data.get("horse_prof", {}),
            "horse_history": horse_data.get("horse_history", []),
            "analyzed_data": horse_data.get("analyzed_data", ""),
            "refine_history": horse_data.get("refine_history", ""),
        }

        try:
            with open(file_path, "w", encoding="utf-8") as f:
                json.dump(payload, f, ensure_ascii=False, indent=2)
            logger.info(f"馬データのJSON保存に成功しました: {file_path}")
        except Exception as e:
            logger.error(f"馬データのJSON保存に失敗しました ({file_path}): {e}")
            raise e

        return file_path

    def save_shutuba_summary_markdown(
        self,
        target_date: str,
        race_track: str,
        contents: str,
        is_test: bool = False,
    ) -> Path:
        """
        同会場の全レース出馬表まとめMarkdownを data/predictions/YYYYMMDD/会場/ および data/shutuba_summary/YYYYMMDD/ に保存する
        """
        base_dir = Path("data_test/predictions") if is_test else Path("data/predictions")
        save_dir = base_dir / target_date / race_track
        save_dir.mkdir(parents=True, exist_ok=True)

        filename = f"{target_date}-{race_track}_全レース出馬表.md"
        file_path = save_dir / filename

        with open(file_path, "w", encoding="utf-8") as f:
            f.write(contents)

        summary_dir = Path("data_test/shutuba_summary") if is_test else Path("data/shutuba_summary")
        sum_save_dir = summary_dir / target_date
        sum_save_dir.mkdir(parents=True, exist_ok=True)
        sum_file_path = sum_save_dir / f"{target_date}_{race_track}_全レース出馬表.md"

        with open(sum_file_path, "w", encoding="utf-8") as f:
            f.write(contents)

        logger.info(f"出馬表まとめMarkdownを保存しました: {file_path}")
        return file_path