"""
src/core/generate_personnel_report.py
全場横断の騎手・厩舎データ分析レポートおよびIDベース動的マスタ (personnel_master.json) 自動生成モジュール
"""

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from src.utils.date_utils import extract_year_month, normalize_date_format
except ImportError:
    try:
        from utils.date_utils import extract_year_month, normalize_date_format
    except ImportError:
        def normalize_date_format(d: Any) -> str:
            return str(d).replace("-", "").replace("/", "").strip()

        def extract_year_month(d: Any) -> tuple[str, str]:
            norm = normalize_date_format(d)
            return norm[:4] if len(norm) >= 4 else "2026", norm[4:6] if len(norm) >= 6 else "05"

try:
    from src.core.verification.report_analyzer import NkReportAnalyzer
except ImportError:
    try:
        from core.verification.report_analyzer import NkReportAnalyzer
    except ImportError:
        NkReportAnalyzer = None

try:
    from generate_time_master import export_time_master_json
except ImportError:
    try:
        from src.core.reporting.generate_time_master import export_time_master_json
    except ImportError:
        export_time_master_json = None

logger = logging.getLogger(__name__)


def export_personnel_master_json(base_dir: Path, output_dir: Path) -> Optional[Path]:
    """
    過去すべての結果データから jockey_id / stable_id をキーとした動的マスタ (personnel_master.json) を集計・出力する
    """
    if not base_dir.exists():
        logger.warning(f"⚠️ マスタ生成対象のディレクトリが存在しません: {base_dir}")
        return None

    json_files = list(base_dir.glob("**/*.json"))
    if not json_files:
        logger.warning(f"⚠️ マスタ生成対象のJSONファイルが見つかりません: {base_dir}")
        return None

    jockey_map: Dict[str, Dict[str, Any]] = {}
    stable_map: Dict[str, Dict[str, Any]] = {}

    for f_path in json_files:
        try:
            with open(f_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
                results = payload.get("results", []) or payload.get("horses", [])
                if not isinstance(results, list):
                    continue
                for h in results:
                    if not isinstance(h, dict):
                        continue
                    jid = str(h.get("jockey_id", "") or h.get("jockey", "")).strip()
                    jname = str(h.get("jockey", "")).strip()
                    sid = str(h.get("stable_id", "") or h.get("stable", "")).strip()
                    sname = str(h.get("stable", "")).strip()

                    rank_str = str(h.get("rank", ""))
                    try:
                        rank = int(rank_str)
                    except ValueError:
                        continue

                    if jid and jid != "unknown":
                        if jid not in jockey_map:
                            jockey_map[jid] = {"name": jname, "rides": 0, "top3": 0}
                        jockey_map[jid]["rides"] += 1
                        if jname and not jockey_map[jid]["name"]:
                            jockey_map[jid]["name"] = jname
                        if rank <= 3:
                            jockey_map[jid]["top3"] += 1

                    if sid and sid != "unknown":
                        if sid not in stable_map:
                            stable_map[sid] = {"name": sname, "runs": 0, "top3": 0}
                        stable_map[sid]["runs"] += 1
                        if sname and not stable_map[sid]["name"]:
                            stable_map[sid]["name"] = sname
                        if rank <= 3:
                            stable_map[sid]["top3"] += 1
        except Exception as e:
            logger.debug(f"JSON読み込みスキップ ({f_path}): {e}")

    master_data: Dict[str, Dict[str, Any]] = {"jockeys": {}, "stables": {}}

    for jid, stats in jockey_map.items():
        rides = stats["rides"]
        top3 = stats["top3"]
        rate = (top3 / rides * 100.0) if rides > 0 else 0.0
        rank_level = "B"
        if rides >= 3:
            if rate >= 35.0 or (rides >= 10 and rate >= 30.0):
                rank_level = "S"
            elif rate >= 22.0 or (rides >= 10 and rate >= 20.0):
                rank_level = "A"

        master_data["jockeys"][jid] = {
            "jockey_id": jid,
            "name": stats["name"],
            "rides": rides,
            "top3": top3,
            "fukusho_rate": round(rate, 2),
            "rank_level": rank_level
        }

    for sid, stats in stable_map.items():
        runs = stats["runs"]
        top3 = stats["top3"]
        rate = (top3 / runs * 100.0) if runs > 0 else 0.0
        is_top = False
        if runs >= 3 and (rate >= 28.0 or (runs >= 10 and rate >= 25.0)):
            is_top = True

        master_data["stables"][sid] = {
            "stable_id": sid,
            "name": stats["name"],
            "runs": runs,
            "top3": top3,
            "fukusho_rate": round(rate, 2),
            "is_top_stable": is_top
        }

    output_dir.mkdir(parents=True, exist_ok=True)
    master_path = output_dir / "personnel_master.json"
    with open(master_path, "w", encoding="utf-8") as f:
        json.dump(master_data, f, ensure_ascii=False, indent=2)

    logger.info(
        f"✅ 動的陣営マスタ (IDベース) を出力しました: {master_path} "
        f"(騎手: {len(master_data['jockeys'])}件, 厩舎: {len(master_data['stables'])}件)"
    )
    return master_path


def generate_daily_personnel_reports(target_date: str, is_test: bool = False) -> None:
    """
    指定した日付（YYYYMMDD形式）の保存済みJSONファイルをすべて読み込み、
    全場横断の「騎手データ」と「厩舎データ」（グレード別・道悪適性含む）のMarkdownファイル、
    およびIDベースの動的マスタ (personnel_master.json) & 動的基準タイムマスタ (time_master.json) を生成・出力する。
    """
    norm_date = normalize_date_format(target_date)
    if not norm_date:
        logger.error(f"無効な日付形式です: {target_date}")
        return

    base_dir = Path("data_test/results") if is_test else Path("data/results")
    output_dir = Path("data_test/analysis") if is_test else Path("data/analysis")

    # 1. 動的陣営マスタ (personnel_master.json) の自動生成・更新
    export_personnel_master_json(base_dir, output_dir)

    # 2. 動的基準タイムマスタ (time_master.json) の自動生成・更新
    if export_time_master_json is not None:
        try:
            export_time_master_json(base_dir, output_dir)
        except Exception as e:
            logger.warning(f"time_master.json 生成エラー: {e}")

    # 3. 対象日付の各種レポートMarkdownの生成
    year, month = extract_year_month(norm_date)
    search_dir = base_dir / year / month

    if not search_dir.exists():
        search_dir = base_dir

    if not search_dir.exists():
        logger.error(f"指定された日付のディレクトリが存在しません: {search_dir}")
        return

    pattern = f"{norm_date}*-result-*.json"
    json_files = list(search_dir.glob(pattern))

    if not json_files:
        json_files = list(search_dir.glob("*.json"))

    if not json_files:
        logger.error(f"該当する日付のJSONファイルが見つかりません (検索パターン: {pattern}, ディレクトリ: {search_dir})")
        return

    all_races_flat_data: List[Dict[str, Any]] = []
    for file_path in json_files:
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                payload = json.load(f)

                payload_date = normalize_date_format(payload.get("target_date", ""))
                if payload_date and payload_date != norm_date:
                    continue

                race_track = payload.get("race_track", "不明")
                race_type = payload.get("race_type", payload.get("タイプ", ""))
                race_distance = payload.get("race_distance", payload.get("距離", ""))
                race_name = payload.get("race_name", payload.get("レース名", ""))
                race_grade = payload.get("race_grade", payload.get("グレード", ""))
                race_class = payload.get("race_class", payload.get("クラス", ""))
                condition = payload.get("condition", payload.get("馬場状態", ""))
                weather = payload.get("weather", payload.get("天候", ""))

                results = payload.get("results", [])
                if isinstance(results, list):
                    for horse_result in results:
                        if isinstance(horse_result, dict):
                            horse_result["開催"] = race_track
                            if "タイプ" not in horse_result and race_type:
                                horse_result["タイプ"] = race_type
                            if "距離" not in horse_result and race_distance:
                                horse_result["距離"] = race_distance
                            if "レース名" not in horse_result and race_name:
                                horse_result["レース名"] = race_name
                            if "グレード" not in horse_result and race_grade:
                                horse_result["グレード"] = race_grade
                            if "クラス" not in horse_result and race_class:
                                horse_result["クラス"] = race_class
                            if "馬場状態" not in horse_result and condition:
                                horse_result["馬場状態"] = condition
                            if "天候" not in horse_result and weather:
                                horse_result["天候"] = weather

                            if "jockey_id" not in horse_result:
                                horse_result["jockey_id"] = horse_result.get("jockey", "unknown")
                            if "stable_id" not in horse_result:
                                horse_result["stable_id"] = horse_result.get("stable", "unknown")

                            all_races_flat_data.append(horse_result)
        except Exception as e:
            logger.error(f"ファイル読み込みエラー ({file_path}): {e}")

    if not all_races_flat_data:
        logger.error(f"【{norm_date}】統合できる有効なレース結果データがありません。")
        return

    if NkReportAnalyzer is not None:
        analyzer = NkReportAnalyzer()
        jockey_md = analyzer.generate_jockey_style_aptitude_markdown(all_races_flat_data)
        trainer_md = analyzer.generate_trainer_venue_aptitude_markdown(all_races_flat_data)

        output_dir.mkdir(parents=True, exist_ok=True)

        jockey_file = output_dir / f"{norm_date}_jockey_trend.md"
        trainer_file = output_dir / f"{norm_date}_trainer_trend.md"

        with open(jockey_file, "w", encoding="utf-8") as f:
            f.write(jockey_md)

        with open(trainer_file, "w", encoding="utf-8") as f:
            f.write(trainer_md)

        logger.info(f"✅ 騎手拡張データを出力しました: {jockey_file}")
        logger.info(f"✅ 厩舎拡張データを出力しました: {trainer_file}")


if __name__ == "__main__":
    generate_daily_personnel_reports("20260504")
