"""
src/core/generate_time_master.py
全場横断の競馬場・距離別 基準タイム＆基準上がり3Fタイム動的マスタ (time_master.json) 自動生成モジュール
"""

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from src.utils.date_utils import extract_year_month, normalize_date_format
    from src.core.simulator.sim_utils import normalize_track_type, time_to_seconds, seconds_to_time
except ImportError:
    try:
        from utils.date_utils import extract_year_month, normalize_date_format
        from core.simulator.sim_utils import normalize_track_type, time_to_seconds, seconds_to_time
    except ImportError:
        def normalize_date_format(d: Any) -> str:
            return str(d).replace("-", "").replace("/", "").strip()

        def extract_year_month(d: Any) -> tuple[str, str]:
            norm = normalize_date_format(d)
            return norm[:4] if len(norm) >= 4 else "2026", norm[4:6] if len(norm) >= 6 else "05"

        def normalize_track_type(t: Any) -> str:
            t_str = str(t)
            if "芝" in t_str:
                return "芝"
            if "ダ" in t_str or "障害" in t_str:
                return "ダート"
            return "ダート"

        def time_to_seconds(time_val: Any) -> Optional[float]:
            if not time_val:
                return None
            val_str = str(time_val).strip()
            if ":" in val_str:
                parts = val_str.split(":")
                try:
                    return float(parts[0]) * 60.0 + float(parts[1])
                except ValueError:
                    return None
            try:
                return float(val_str)
            except ValueError:
                return None

        def seconds_to_time(seconds: Optional[float]) -> str:
            if seconds is None or seconds <= 0:
                return "-"
            m = int(seconds // 60)
            s = seconds % 60.0
            return f"{m}:{s:04.1f}"

logger = logging.getLogger(__name__)


def compute_trimmed_mean(vals: List[float], trim_ratio: float = 0.15) -> Optional[float]:
    """上下 trim_ratio (デフォルト15%) の外れ値をカットしたトリム平均値を算出する"""
    if not vals:
        return None
    sorted_v = sorted(vals)
    n = len(sorted_v)
    if n <= 3:
        return sum(sorted_v) / n

    k = int(n * trim_ratio)
    if k > 0 and (n - 2 * k) > 0:
        trimmed = sorted_v[k : n - k]
    else:
        trimmed = sorted_v

    return sum(trimmed) / len(trimmed)


def normalize_race_class(race_class: str, race_grade: str = "", race_name: str = "") -> Optional[str]:
    """
    レース情報から統一クラスカテゴリを抽出する。
    不明・取得不可のものは None を返し、クラス別集計から除外する。
    """
    combined = f"{race_class} {race_grade} {race_name}".upper().strip()
    if not combined or combined == "不明":
        return None

    if any(g in combined for g in ["G1", "G1", "JPN1", "S1", "JG1"]):
        return "G1"
    if any(g in combined for g in ["G2", "G2", "JPN2", "S2", "JG2"]):
        return "G2"
    if any(g in combined for g in ["G3", "G3", "JPN3", "S3", "JG3", "重賞", "準重賞"]):
        return "G3_重賞"
    if any(u in combined for u in ["オープン", "OP", "リステッド", " (L)", "（L）"]):
        return "OP"
    if any(u in combined for u in ["3勝", "1600万", "A1", "A2", "A3", " A級", "A-", " A "]):
        return "A"
    if any(u in combined for u in ["2勝", "1000万", "B1", "B2", "B3", " B級", "B-", " B "]):
        return "B"

    # 新馬・未勝利（地方の2歳/3歳平場条件と明確に区別）
    if any(u in combined for u in ["新馬", "未勝利"]):
        return "新馬未勝利"

    # 地方の「2歳●●」「3歳●●」および C1, C2, C3, 1勝クラスなど ➔ すべてカテゴリ C
    if any(u in combined for u in ["1勝", "500万", "C1", "C2", "C3", " C級", "C-", " C ", "2歳", "3歳", "２歳", "３歳"]):
        return "C"

    # グレード・クラスが判別できないものは除外
    return None


def export_time_master_json(base_dir: Path, output_dir: Path) -> Optional[Path]:
    """
    過去すべての結果データから【会場 × トラック種別 × 距離】ごとの基準タイム＆基準上がり3Fタイム動的マスタ (time_master.json) を集計・出力する
    """
    if not base_dir.exists():
        logger.warning(f"⚠️ マスタ生成対象のディレクトリが存在しません: {base_dir}")
        return None

    json_files = list(base_dir.glob("**/*.json"))
    if not json_files:
        logger.warning(f"⚠️ マスタ生成対象のJSONファイルが見つかりません: {base_dir}")
        return None

    raw_data: Dict[str, Dict[str, Dict[str, Dict[str, Any]]]] = {}

    for f_path in json_files:
        try:
            with open(f_path, "r", encoding="utf-8") as f:
                payload = json.load(f)
                track = str(payload.get("race_track", "") or payload.get("開催", "")).strip()
                if not track or track == "不明":
                    continue

                raw_tt = str(payload.get("race_type", "") or payload.get("タイプ", ""))
                track_type = normalize_track_type(raw_tt)

                dist_raw = str(payload.get("race_distance", "") or payload.get("距離", ""))
                dist_match = re.search(r"\d+", dist_raw)
                if not dist_match:
                    continue
                dist_str = dist_match.group()

                cond = str(payload.get("condition", "") or payload.get("馬場状態", "良")).strip()
                if not cond:
                    cond = "良"

                race_class = str(payload.get("race_class", "") or payload.get("クラス", ""))
                race_grade = str(payload.get("race_grade", "") or payload.get("グレード", ""))
                race_name = str(payload.get("race_name", "") or payload.get("レース名", ""))

                cls_cat = normalize_race_class(race_class, race_grade, race_name)

                results = payload.get("results", []) or payload.get("horses", [])
                if not isinstance(results, list):
                    continue

                for h in results:
                    if not isinstance(h, dict):
                        continue

                    rank_str = str(h.get("rank", ""))
                    try:
                        rank = int(rank_str)
                    except ValueError:
                        continue

                    # トリム外れ値除去の一環として、上位好走馬(1~5着)に限定
                    if rank > 5:
                        continue

                    t_str = str(h.get("time", "") or h.get("タイム", ""))
                    t_sec = time_to_seconds(t_str)

                    l3f_str = str(h.get("last3f", "") or h.get("上がり", "") or h.get("後3F", ""))
                    l3f_sec = None
                    try:
                        if l3f_str and l3f_str != "-":
                            l3f_sec = float(re.sub(r"[^0-9.]", "", l3f_str))
                    except ValueError:
                        pass

                    if t_sec is None or t_sec <= 30.0:
                        continue

                    if track not in raw_data:
                        raw_data[track] = {}
                    if track_type not in raw_data[track]:
                        raw_data[track][track_type] = {}
                    if dist_str not in raw_data[track][track_type]:
                        raw_data[track][track_type][dist_str] = {
                            "times": [],
                            "last3fs": [],
                            "by_class": {},
                            "by_cond": {}
                        }

                    entry = raw_data[track][track_type][dist_str]
                    entry["times"].append(t_sec)
                    if l3f_sec and 30.0 <= l3f_sec <= 50.0:
                        entry["last3fs"].append(l3f_sec)

                    # 🌟 クラス格別集計（不明・取得不可のものは除外）
                    if cls_cat is not None:
                        if cls_cat not in entry["by_class"]:
                            entry["by_class"][cls_cat] = {"times": [], "last3fs": []}
                        entry["by_class"][cls_cat]["times"].append(t_sec)
                        if l3f_sec and 30.0 <= l3f_sec <= 50.0:
                            entry["by_class"][cls_cat]["last3fs"].append(l3f_sec)

                    # 馬場状態別集計
                    if cond not in entry["by_cond"]:
                        entry["by_cond"][cond] = {"times": [], "last3fs": []}
                    entry["by_cond"][cond]["times"].append(t_sec)
                    if l3f_sec and 30.0 <= l3f_sec <= 50.0:
                        entry["by_cond"][cond]["last3fs"].append(l3f_sec)

        except Exception as e:
            logger.debug(f"JSON読み込みスキップ ({f_path}): {e}")

    master_data: Dict[str, Dict[str, Dict[str, Dict[str, Any]]]] = {}

    for track, tt_dict in raw_data.items():
        master_data[track] = {}
        for tt, dist_dict in tt_dict.items():
            master_data[track][tt] = {}
            for dist_str, stats in dist_dict.items():
                times = stats["times"]
                last3fs = stats["last3fs"]
                if not times:
                    continue

                base_time = compute_trimmed_mean(times, trim_ratio=0.15)
                base_last3f = compute_trimmed_mean(last3fs, trim_ratio=0.15) if last3fs else None

                by_class_master = {}
                for c_cat, c_stats in stats["by_class"].items():
                    c_times = c_stats["times"]
                    c_l3f = c_stats["last3fs"]
                    if c_times:
                        c_bt = compute_trimmed_mean(c_times, trim_ratio=0.10)
                        c_bl3f = compute_trimmed_mean(c_l3f, trim_ratio=0.10) if c_l3f else None
                        by_class_master[c_cat] = {
                            "base_time": round(c_bt, 2) if c_bt else None,
                            "base_last3f": round(c_bl3f, 2) if c_bl3f else None,
                            "sample_count": len(c_times)
                        }

                by_cond_master = {}
                for c_name, c_stats in stats["by_cond"].items():
                    c_times = c_stats["times"]
                    c_l3f = c_stats["last3fs"]
                    if c_times:
                        c_bt = compute_trimmed_mean(c_times, trim_ratio=0.10)
                        c_bl3f = compute_trimmed_mean(c_l3f, trim_ratio=0.10) if c_l3f else None
                        by_cond_master[c_name] = {
                            "base_time": round(c_bt, 2) if c_bt else None,
                            "base_last3f": round(c_bl3f, 2) if c_bl3f else None,
                            "sample_count": len(c_times)
                        }

                master_data[track][tt][dist_str] = {
                    "base_time": round(base_time, 2) if base_time else None,
                    "base_last3f": round(base_last3f, 2) if base_last3f else None,
                    "sample_count": len(times),
                    "by_class": by_class_master,
                    "by_condition": by_cond_master
                }

    output_dir.mkdir(parents=True, exist_ok=True)
    master_path = output_dir / "time_master.json"
    with open(master_path, "w", encoding="utf-8") as f:
        json.dump(master_data, f, ensure_ascii=False, indent=2)

    logger.info(
        f"✅ 動的基準タイムマスタ (会場・クラス・距離別) を出力しました: {master_path} "
        f"(収録会場数: {len(master_data)}件)"
    )
    return master_path


def generate_daily_time_reports(target_date: str, is_test: bool = False) -> None:
    """
    指定日付または全データから基準タイムマスタ (time_master.json) を生成・更新する
    """
    base_dir = Path("data_test/results") if is_test else Path("data/results")
    output_dir = Path("data_test/analysis") if is_test else Path("data/analysis")
    export_time_master_json(base_dir, output_dir)


if __name__ == "__main__":
    generate_daily_time_reports("20261202")
