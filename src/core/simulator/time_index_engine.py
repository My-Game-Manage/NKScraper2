"""
src/core/simulator/time_index_engine.py
タイム指数・基準タイム計算エンジンモジュール
"""

import re
from typing import Any, Dict, List, Optional, Tuple

from .utils import normalize_track_type, seconds_to_time, time_to_seconds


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

    def __init__(self, empirical_races: Optional[List[Dict[str, Any]]] = None):
        self.empirical_races = empirical_races or []

    def get_base_time(self, track: str, track_type: str, distance: int, race_class: str, cond: str) -> float:
        tt = normalize_track_type(track_type)
        dist_key = str(distance)
        type_dict = self.BASE_TIMES.get(tt, self.BASE_TIMES["ダート"])
        base = type_dict.get(dist_key, 98.0)

        offset = 0.0
        for c_kw, off in self.CLASS_OFFSETS.items():
            if c_kw in str(race_class):
                offset = off
                break

        cond_str = str(cond)
        if "重" in cond_str or "不良" in cond_str:
            cond_offset = -0.5 if tt == "ダート" else 0.8
        elif "稍" in cond_str:
            cond_offset = -0.2 if tt == "ダート" else 0.3
        else:
            cond_offset = 0.0

        return base + offset + cond_offset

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
