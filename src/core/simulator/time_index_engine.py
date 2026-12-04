"""
src/core/simulator/time_index_engine.py
タイム指数・基準タイム＆基準上がり3Fタイム計算エンジンモジュール (動的time_master.json連携＆会場間タイムギャップ補正対応)
"""

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

try:
    from src.utils.utils import normalize_track_type, seconds_to_time, time_to_seconds
except ImportError:
    try:
        from src.core.simulator.sim_utils import normalize_track_type, seconds_to_time, time_to_seconds
    except ImportError:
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


def normalize_race_class(race_class: str, race_grade: str = "", race_name: str = "") -> Optional[str]:
    """
    レース情報から統一クラスカテゴリを抽出する。
    不明・取得不可のものは None を返す。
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

    return None


class TimeIndexEngine:
    """過去走パフォーマンスから基準タイム差・予測タイム・スピード指数を算出するクラス"""

    BASE_TIMES = {
        "芝": {"1200": 69.5, "1400": 81.5, "1600": 93.5, "1800": 106.0, "2000": 119.0, "2400": 144.5},
        "ダート": {"1200": 72.0, "1400": 85.0, "1600": 98.0, "1800": 111.5, "2000": 125.0}
    }
    CLASS_OFFSETS = {
        "G1": -1.5, "G2": -1.0, "G3": -0.8, "重賞": -0.8,
        "オープン": -0.5, "OP": -0.5, "3勝": -0.3, "2勝": -0.1,
        "1勝": 0.2, "未勝利": 0.8, "新馬": 1.2
    }

    def __init__(
        self,
        empirical_races: Optional[List[Dict[str, Any]]] = None,
        results_dir: Optional[Path] = None
    ):
        self.empirical_races = empirical_races or []
        self.results_dir = Path(results_dir) if results_dir else Path("data/results")
        self.time_master: Dict[str, Any] = {}
        self._load_time_master()

    def _load_time_master(self) -> None:
        """動的タイムマスタ (time_master.json) の自動読み込み"""
        master_paths = [
            self.results_dir.parent / "analysis" / "time_master.json",
            Path("data/analysis/time_master.json"),
            Path("data_test/analysis/time_master.json")
        ]
        for m_path in master_paths:
            if m_path.exists():
                try:
                    with open(m_path, "r", encoding="utf-8") as f:
                        self.time_master = json.load(f)
                    logger.debug(f"✅ time_master.json 読込成功: {m_path}")
                    break
                except Exception as e:
                    logger.warning(f"time_master.json 読込エラー ({m_path}): {e}")

    def get_base_time(
        self,
        track: str,
        track_type: str,
        distance: int,
        race_class: str,
        cond: str,
        race_grade: str = "",
        race_name: str = ""
    ) -> float:
        """【会場 × 種別 × 距離 ✕ クラス格】ごとの基準タイムを算出（time_master.json が存在する場合は優先参照）"""
        tt = normalize_track_type(track_type)
        dist_key = str(distance)
        cond_str = str(cond)

        dynamic_base = None
        if self.time_master and track in self.time_master:
            t_data = self.time_master[track].get(tt, {})
            if dist_key in t_data:
                entry = t_data[dist_key]
                by_class = entry.get("by_class", {})

                # 1. クラスカテゴリ指定の基準タイム（最優先）
                cls_cat = normalize_race_class(race_class, race_grade, race_name)
                if cls_cat and cls_cat in by_class and by_class[cls_cat].get("base_time"):
                    dynamic_base = by_class[cls_cat]["base_time"]

                # 2. クラス指定が無ければ馬場状態別タイム
                if dynamic_base is None:
                    by_cond = entry.get("by_condition", {})
                    for c_k in [cond_str, "良", "稍重", "重", "不良"]:
                        if c_k in by_cond and by_cond[c_k].get("base_time"):
                            dynamic_base = by_cond[c_k]["base_time"]
                            break

                # 3. コース全体ベースタイム
                if dynamic_base is None and entry.get("base_time"):
                    dynamic_base = entry["base_time"]

        if dynamic_base is not None:
            base = dynamic_base
        else:
            type_dict = self.BASE_TIMES.get(tt, self.BASE_TIMES["ダート"])
            base = type_dict.get(dist_key, 98.0)

        offset = 0.0
        if dynamic_base is None:
            for c_kw, off in self.CLASS_OFFSETS.items():
                if c_kw in str(race_class):
                    offset = off
                    break

        cond_offset = 0.0
        if dynamic_base is None:
            if "重" in cond_str or "不良" in cond_str:
                cond_offset = -0.5 if tt == "ダート" else 0.8
            elif "稍" in cond_str:
                cond_offset = -0.2 if tt == "ダート" else 0.3

        return base + offset + cond_offset

    def get_base_last3f(
        self,
        track: str,
        track_type: str,
        distance: int,
        race_class: str,
        cond: str,
        race_grade: str = "",
        race_name: str = ""
    ) -> float:
        """【会場 × 種別 × 距離 ✕ クラス格】ごとの基準上がり3Fタイムを算出"""
        tt = normalize_track_type(track_type)
        dist_key = str(distance)
        cond_str = str(cond)

        if self.time_master and track in self.time_master:
            t_data = self.time_master[track].get(tt, {})
            if dist_key in t_data:
                entry = t_data[dist_key]
                by_class = entry.get("by_class", {})

                # 1. クラスカテゴリ指定の基準上がり3Fタイム（最優先）
                cls_cat = normalize_race_class(race_class, race_grade, race_name)
                if cls_cat and cls_cat in by_class and by_class[cls_cat].get("base_last3f"):
                    return by_class[cls_cat]["base_last3f"]

                # 2. 馬場状態別
                by_cond = entry.get("by_condition", {})
                for c_k in [cond_str, "良", "稍重", "重", "不良"]:
                    if c_k in by_cond and by_cond[c_k].get("base_last3f"):
                        return by_cond[c_k]["base_last3f"]

                # 3. 全体平均
                if entry.get("base_last3f"):
                    return entry["base_last3f"]

        return 37.5 if tt == "芝" else 38.5

    def get_venue_time_gap(
        self,
        source_track: str,
        source_type: str,
        distance: int,
        source_class: str,
        target_track: str,
        target_type: str,
        target_class: str,
        cond: str = "良"
    ) -> float:
        """
        過去走の会場 (source_track) と 今回出走会場 (target_track) の間における【同距離タイムギャップ】を算出する。
        ギャップ (秒) = 今回出走会場基準タイム - 過去走会場基準タイム
        例: 過去走(船橋1400m: 87.5秒) ➔ 今回(大井1400m: 85.5秒) の場合、タイムギャップは -2.0秒 (大井の方が2秒速い)
        """
        source_base = self.get_base_time(source_track, source_type, distance, source_class, cond)
        target_base = self.get_base_time(target_track, target_type, distance, target_class, cond)
        return round(target_base - source_base, 2)

    def convert_time_to_target_venue(
        self,
        past_time_sec: float,
        source_track: str,
        source_type: str,
        distance: int,
        source_class: str,
        target_track: str,
        target_type: str,
        target_class: str,
        cond: str = "良"
    ) -> float:
        """
        過去走の実際の走破タイム (past_time_sec) を、今回出走会場 (target_track) の想定走破タイムへ補正変換する。
        """
        gap = self.get_venue_time_gap(
            source_track, source_type, distance, source_class,
            target_track, target_type, target_class, cond
        )
        return round(past_time_sec + gap, 2)

    def get_class_offset(self, race_class: str, track: str = "") -> float:
        for c_kw, off in self.CLASS_OFFSETS.items():
            if c_kw in str(race_class):
                return off
        return 0.5

    def calculate_predicted_time_and_index(
        self,
        history: List[Dict[str, Any]],
        target_track: str,
        target_type: str,
        target_distance: int,
        target_class: str,
        target_cond: str
    ) -> Tuple[Optional[float], Optional[float], Optional[float], str]:
        if not history:
            return None, None, None, "過去走なし"

        target_base_time = self.get_base_time(target_track, target_type, target_distance, target_class, target_cond)
        target_offset = self.get_class_offset(target_class, target_track)

        valid_runs = []
        for recency_idx, h_row in enumerate(history[:5]):
            rank_str = str(h_row.get("着順", ""))
            rank = int(rank_str) if rank_str.isdigit() else None

            td_val = None
            td_str = str(h_row.get("着差", "") or h_row.get("タイム差", ""))
            try:
                td_val = float(re.sub(r"[^0-9.]", "", td_str))
            except ValueError:
                pass

            if rank == 1:
                td_val = 0.0

            if td_val is None:
                t_str = h_row.get("タイム", "") or h_row.get("time", "")
                time_sec = time_to_seconds(t_str)
                if time_sec and time_sec > 0:
                    track_h = str(h_row.get("開催", "") or h_row.get("場名", ""))
                    type_h = normalize_track_type(h_row.get("タイプ", "") or target_type)
                    dist_str = re.sub(r"\D", "", str(h_row.get("距離", "") or str(target_distance)))
                    dist_h = int(dist_str) if dist_str else target_distance
                    cls_h = str(h_row.get("レース名", "") or h_row.get("条件", ""))
                    cond_h = str(h_row.get("馬場", "") or h_row.get("馬場状態", "良"))
                    
                    # 過去走会場と今回会場の動的基準タイムから直接着差相当タイム(td_val)をアジャスト算出
                    past_base_time = self.get_base_time(track_h, type_h, dist_h, cls_h, cond_h)
                    td_val = max(0.0, time_sec - past_base_time)

            if td_val is None:
                continue

            if (td_val > 2.5 or (rank is not None and rank > 10)) and len(valid_runs) > 0:
                continue

            td_val = min(2.5, td_val)

            cls_h = str(h_row.get("レース名", "") or h_row.get("条件", "") or h_row.get("race_class", ""))
            past_offset = self.get_class_offset(cls_h)
            class_adjustment = past_offset - target_offset

            adjusted_margin = td_val + class_adjustment
            valid_runs.append((recency_idx, adjusted_margin))

        if not valid_runs:
            return None, None, None, "有効タイムデータなし"

        margins_only = [m for _, m in valid_runs]
        best_margin = min(margins_only)

        n = len(valid_runs)
        weights = [1.0] if n == 1 else ([0.65, 0.35] if n == 2 else ([0.50, 0.30, 0.20] if n == 3 else ([0.45, 0.30, 0.15, 0.10] if n == 4 else [0.40, 0.28, 0.18, 0.09, 0.05])))

        recency_weighted_margin = sum(w * m for w, (idx, m) in zip(weights, valid_runs))
        predicted_margin = 0.80 * recency_weighted_margin + 0.20 * best_margin

        predicted_time_sec = target_base_time + predicted_margin
        time_diff_sec = -predicted_margin

        raw_index = 60.0 + (time_diff_sec * 5.0)
        speed_index = round(min(88.0, max(30.0, raw_index)), 1)

        comment = f"予測タイム: {seconds_to_time(predicted_time_sec)} (基準差: {time_diff_sec:+.2f}s)"
        return round(predicted_time_sec, 2), round(time_diff_sec, 2), speed_index, comment
