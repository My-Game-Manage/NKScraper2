
try:
    from src.core.pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
except ImportError:
    try:
        from pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
    except ImportError:
        NkPaceSimulator = None
        format_pace_simulation_markdown = None

# simulator.py - Highly Optimized Racing Engine & Predictor
import os
import re
import sys
import json
import random
import logging
import pickle
import numpy as np
import pandas as pd
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple, Union
from datetime import datetime, timedelta
import concurrent.futures

logger = logging.getLogger(__name__)


def extract_date_digits(date_val: Any) -> str:
    if not date_val:
        return ""
    s_val = str(date_val).strip()
    digits = "".join(filter(str.isdigit, s_val))
    return digits[:8] if len(digits) >= 8 else digits

def filter_past_history(
    history: List[Dict[str, Any]],
    target_date_val: str,
    target_race_id: str = ""
) -> List[Dict[str, Any]]:
    if not history:
        return []
    target_date_norm = extract_date_digits(target_date_val)
    target_race_id_norm = str(target_race_id).strip()

    filtered = []
    for h_row in history:
        if not isinstance(h_row, dict):
            continue
        row_race_id = str(
            h_row.get("race_id", "")
            or h_row.get("race_id_str", "")
            or h_row.get("RID", "")
        ).strip()
        if target_race_id_norm and row_race_id and row_race_id == target_race_id_norm:
            continue

        row_date_raw = (
            h_row.get("日付")
            or h_row.get("date")
            or h_row.get("開催日")
            or h_row.get("target_date")
            or h_row.get("race_date")
            or ""
        )
        row_date_norm = extract_date_digits(row_date_raw)

        if len(row_date_norm) == 8 and len(target_date_norm) == 8:
            if row_date_norm >= target_date_norm:
                continue

        filtered.append(h_row)
    return filtered

def normalize_horse_history(raw_history: List[Any]) -> List[Dict[str, Any]]:
    if not raw_history:
        return []
    cleaned = []
    # Case A: List[List] format (where raw_history[0] is header row)
    if isinstance(raw_history, list) and len(raw_history) >= 1 and isinstance(raw_history[0], (list, tuple)):
        header = [str(col).strip() for col in raw_history[0]]
        for row in raw_history[1:]:
            if isinstance(row, (list, tuple)):
                row_dict = {}
                for col_name, val in zip(header, row):
                    row_dict[col_name] = str(val).strip() if val is not None else ""
                cleaned.append(row_dict)
    # Case B: List[Dict] format
    elif isinstance(raw_history, list):
        for h in raw_history:
            if isinstance(h, dict):
                cleaned.append(h)
    return cleaned

def extract_last_corner_pos(passing_order: Any) -> Optional[int]:
    if not passing_order:
        return None
    s_val = str(passing_order).strip()
    if not s_val or s_val in ["-", "データなし", "nan"]:
        return None
    parts = s_val.split("-")
    last_part = parts[-1].strip()
    m = re.search(r"\d+", last_part)
    if m:
        try:
            return int(m.group(0))
        except ValueError:
            return None
    return None

def normalize_track_type(race_type: Any) -> str:
    s = str(race_type or "")
    if "芝" in s:
        return "芝"
    elif "ダ" in s or "ダート" in s:
        return "ダート"
    elif "障" in s or "障害" in s:
        return "障害"
    return "ダート"

def time_to_seconds(time_str: Any) -> Optional[float]:
    if not time_str or str(time_str).strip() in ["-", "データなし", "nan"]:
        return None
    s = str(time_str).strip()
    try:
        if ":" in s:
            parts = s.split(":")
            return float(parts[0]) * 60.0 + float(parts[1])
        return float(s)
    except (ValueError, TypeError):
        return None

def seconds_to_time(sec: Any) -> Optional[str]:
    if sec is None or str(sec).strip() in ["", "-"]:
        return None
    try:
        s_float = float(sec)
        m = int(s_float // 60)
        s = s_float % 60
        if m > 0:
            return f"{m}:{s:04.1f}"
        return f"{s:.1f}"
    except (ValueError, TypeError):
        return None

class SimulationConfig:
    def __init__(
        self,
        bet_type: str = "tansho",
        top_n_selection: int = 1,
        min_score_threshold: float = 40.0,
        bet_unit_amount: float = 100.0,
        default_base_score: float = 60.0,
        newcomer_base_ability_score: float = 60.0,
        ability_place_rate_high_score: float = 2.0,
        ability_place_rate_mid_score: float = 1.0,
        ability_place_rate_low_score: float = 0.5,
        time_diff_excellent_score: float = 1.5,
        time_diff_good_score: float = 1.0,
        time_diff_fair_score: float = 0.5,
        course_distance_aptitude_high: float = 2.0,
        course_distance_aptitude_mid: float = 1.0,
        course_distance_aptitude_low: float = 0.5,
        class_proven_score: float = 1.0,
        prev_1st_score: float = 2.0,
        prev_top3_score: float = 1.0,
        prev_4_5th_score: float = 0.5,
        prev_blowout_penalty: float = -2.0,
        prev_blowout_mitigated_penalty: float = -1.0,
        dirt_outer_bracket_score: float = 1.0,
        dirt_inner_bracket_penalty: float = -1.0,
        dirt_weight_boost: float = 1.0,
        turf_favorable_bracket_score: float = 1.0,
        s_jockey_score: float = 2.0,
        a_jockey_score: float = 1.0,
        young_jockey_score: float = 1.0,
        top_stable_revival_score: float = 1.0,
        bad_condition_jockey_score: float = 1.0,
        bad_condition_stable_score: float = 1.0,
        shinba_jockey_score: float = 1.0,
        shinba_stable_score: float = 1.0,
        graded_jockey_score: float = 1.0,
        graded_stable_score: float = 1.0,
        jra_class_upper_score: float = 3.0,
        jra_top3_score: float = 2.0,
        jra_td_fair_score: float = 1.0,
        jra_base_score: float = 0.5,
        min_odds: float = 1.0,
        max_odds: float = 999.0,
        min_axis_confidence: str = "ALL"
    ):
        self.bet_type = bet_type
        self.top_n_selection = top_n_selection
        self.min_score_threshold = min_score_threshold
        self.bet_unit_amount = bet_unit_amount
        self.default_base_score = default_base_score
        self.newcomer_base_ability_score = newcomer_base_ability_score
        self.ability_place_rate_high_score = ability_place_rate_high_score
        self.ability_place_rate_mid_score = ability_place_rate_mid_score
        self.ability_place_rate_low_score = ability_place_rate_low_score
        self.time_diff_excellent_score = time_diff_excellent_score
        self.time_diff_good_score = time_diff_good_score
        self.time_diff_fair_score = time_diff_fair_score
        self.course_distance_aptitude_high = course_distance_aptitude_high
        self.course_distance_aptitude_mid = course_distance_aptitude_mid
        self.course_distance_aptitude_low = course_distance_aptitude_low
        self.class_proven_score = class_proven_score
        self.prev_1st_score = prev_1st_score
        self.prev_top3_score = prev_top3_score
        self.prev_4_5th_score = prev_4_5th_score
        self.prev_blowout_penalty = prev_blowout_penalty
        self.prev_blowout_mitigated_penalty = prev_blowout_mitigated_penalty
        self.dirt_outer_bracket_score = dirt_outer_bracket_score
        self.dirt_inner_bracket_penalty = dirt_inner_bracket_penalty
        self.dirt_weight_boost = dirt_weight_boost
        self.turf_favorable_bracket_score = turf_favorable_bracket_score
        self.s_jockey_score = s_jockey_score
        self.a_jockey_score = a_jockey_score
        self.young_jockey_score = young_jockey_score
        self.top_stable_revival_score = top_stable_revival_score
        self.bad_condition_jockey_score = bad_condition_jockey_score
        self.bad_condition_stable_score = bad_condition_stable_score
        self.shinba_jockey_score = shinba_jockey_score
        self.shinba_stable_score = shinba_stable_score
        self.graded_jockey_score = graded_jockey_score
        self.graded_stable_score = graded_stable_score
        self.jra_class_upper_score = jra_class_upper_score
        self.jra_top3_score = jra_top3_score
        self.jra_td_fair_score = jra_td_fair_score
        self.jra_base_score = jra_base_score
        self.min_odds = min_odds
        self.max_odds = max_odds
        self.min_axis_confidence = min_axis_confidence


def determine_axis_confidence_rank(top_score: float, second_score: float) -> Tuple[str, str]:
    """
    1位(◎)のスコアおよび2位(○)とのスコア差から軸信頼度ランク ('S', 'A', 'B', 'C') とラベルを判定
    """
    score_gap_2 = top_score - second_score
    if top_score >= 75.0 and score_gap_2 >= 4.0:
        return "S", "【Sランク】鉄板軸 (圧倒的一強)"
    elif top_score >= 65.0 or score_gap_2 >= 2.5:
        return "A", "【Aランク】有力軸 (上位堅実)"
    elif top_score >= 55.0 and score_gap_2 >= 1.0:
        return "B", "【Bランク】標準軸 (展開次第)"
    else:
        return "C", "【Cランク】混戦軸 (軸崩れ警戒)"


class PersonnelTrendAnalyzer:
    @staticmethod
    def extract_profiles_from_races(races: List[Dict[str, Any]]) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        jockey_stats: Dict[str, Dict[str, Any]] = {}
        trainer_stats: Dict[str, Dict[str, Any]] = {}

        for race in races:
            results = race.get("results", []) or race.get("horses", [])
            track = race.get("race_track", "")
            r_name = str(race.get("race_name", ""))
            r_class = str(race.get("race_class", ""))
            r_grade = str(race.get("race_grade", ""))
            cond = str(race.get("condition", ""))

            is_shinba = ("新馬" in r_name or "未勝利" in r_name or "新馬" in r_class or "未勝利" in r_class)
            is_graded = (any(g in r_grade.upper() for g in ["G1", "G2", "G3", "JG1", "JG2", "JG3"]) or "重賞" in r_name or "重賞" in r_class)
            is_bad = (cond in ["重", "不", "不良", "水浮"])

            for horse in results:
                if not isinstance(horse, dict):
                    continue
                jname = str(horse.get("jockey", "")).strip()
                tname = str(horse.get("stable", "")).strip()
                rank_str = str(horse.get("rank", ""))
                try:
                    rank = int(rank_str)
                except ValueError:
                    continue

                if jname:
                    if jname not in jockey_stats:
                        jockey_stats[jname] = {
                            "rides": 0, "top3": 0,
                            "shinba_rides": 0, "shinba_top3": 0,
                            "g_rides": 0, "g_top3": 0,
                            "bad_rides": 0, "bad_top3": 0,
                        }
                    jockey_stats[jname]["rides"] += 1
                    if rank <= 3:
                        jockey_stats[jname]["top3"] += 1
                    if is_shinba:
                        jockey_stats[jname]["shinba_rides"] += 1
                        if rank <= 3:
                            jockey_stats[jname]["shinba_top3"] += 1
                    if is_graded:
                        jockey_stats[jname]["g_rides"] += 1
                        if rank <= 3:
                            jockey_stats[jname]["g_top3"] += 1
                    if is_bad:
                        jockey_stats[jname]["bad_rides"] += 1
                        if rank <= 3:
                            jockey_stats[jname]["bad_top3"] += 1

                if tname:
                    if tname not in trainer_stats:
                        trainer_stats[tname] = {
                            "runs": 0, "top3": 0, "venues": {},
                            "shinba_runs": 0, "shinba_top3": 0,
                            "g_runs": 0, "g_top3": 0,
                            "bad_runs": 0, "bad_top3": 0,
                        }
                    trainer_stats[tname]["runs"] += 1
                    if rank <= 3:
                        trainer_stats[tname]["top3"] += 1
                    if track:
                        trainer_stats[tname]["venues"][track] = trainer_stats[tname]["venues"].get(track, 0) + (1 if rank <= 3 else 0)
                    if is_shinba:
                        trainer_stats[tname]["shinba_runs"] += 1
                        if rank <= 3:
                            trainer_stats[tname]["shinba_top3"] += 1
                    if is_graded:
                        trainer_stats[tname]["g_runs"] += 1
                        if rank <= 3:
                            trainer_stats[tname]["g_top3"] += 1
                    if is_bad:
                        trainer_stats[tname]["bad_runs"] += 1
                        if rank <= 3:
                            trainer_stats[tname]["bad_top3"] += 1

        jockey_profiles = {}
        for jname, st in jockey_stats.items():
            rides = st["rides"]
            top3 = st["top3"]
            fukusho_rate = (top3 / rides * 100.0) if rides > 0 else 0.0
            jockey_profiles[jname] = {
                "rides": rides,
                "fukusho_rate": round(fukusho_rate, 1),
                "shinba_rides": st["shinba_rides"],
                "shinba_fukusho_rate": round((st["shinba_top3"] / st["shinba_rides"] * 100.0) if st["shinba_rides"] > 0 else 0.0, 1),
                "g_rides": st["g_rides"],
                "g_fukusho_rate": round((st["g_top3"] / st["g_rides"] * 100.0) if st["g_rides"] > 0 else 0.0, 1),
                "bad_rides": st["bad_rides"],
                "bad_fukusho_rate": round((st["bad_top3"] / st["bad_rides"] * 100.0) if st["bad_rides"] > 0 else 0.0, 1),
            }

        trainer_profiles = {}
        for tname, st in trainer_stats.items():
            runs = st["runs"]
            top3 = st["top3"]
            fukusho_rate = (top3 / runs * 100.0) if runs > 0 else 0.0
            best_venue = max(st["venues"], key=st["venues"].get) if st["venues"] else ""
            trainer_profiles[tname] = {
                "runs": runs,
                "fukusho_rate": round(fukusho_rate, 1),
                "best_venue": best_venue,
                "shinba_runs": st["shinba_runs"],
                "shinba_fukusho_rate": round((st["shinba_top3"] / st["shinba_runs"] * 100.0) if st["shinba_runs"] > 0 else 0.0, 1),
                "g_runs": st["g_runs"],
                "g_fukusho_rate": round((st["g_top3"] / st["g_runs"] * 100.0) if st["g_runs"] > 0 else 0.0, 1),
                "bad_runs": st["bad_runs"],
                "bad_fukusho_rate": round((st["bad_top3"] / st["bad_runs"] * 100.0) if st["bad_runs"] > 0 else 0.0, 1),
            }

        return jockey_profiles, trainer_profiles

class TimeIndexEngine:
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

class DailyBiasAnalyzer:
    _bias_cache = {}

    @classmethod
    def clear_cache(cls):
        cls._bias_cache.clear()

    @classmethod
    def extract_prior_bias(
        cls,
        results_dir: Path,
        target_date: str,
        race_track: str,
        all_races: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        if not target_date or not race_track:
            return {}

        cache_key = (str(results_dir), str(target_date), str(race_track))
        if cache_key in cls._bias_cache:
            return cls._bias_cache[cache_key]

        date_races_map = {}

        if all_races is not None and len(all_races) > 0:
            for data in all_races:
                d = str(data.get("target_date", ""))
                t = str(data.get("race_track", ""))
                if d and d < target_date and (t == race_track or not race_track):
                    if d not in date_races_map:
                        date_races_map[d] = []
                    date_races_map[d].append(data)
        else:
            if not results_dir or not Path(results_dir).exists():
                return {}
            all_json_files = list(Path(results_dir).glob("**/*.json"))
            for f in all_json_files:
                try:
                    with open(f, "r", encoding="utf-8") as fp:
                        data = json.load(fp)
                    d = str(data.get("target_date", ""))
                    t = str(data.get("race_track", ""))
                    if d and d < target_date and (t == race_track or not race_track):
                        if d not in date_races_map:
                            date_races_map[d] = []
                        date_races_map[d].append(data)
                except Exception:
                    continue

        if not date_races_map:
            cls._bias_cache[cache_key] = {}
            return {}

        prior_date = max(date_races_map.keys())
        prior_races = date_races_map[prior_date]

        bias_by_type = {"芝": {"horses": [], "races": 0}, "ダート": {"horses": [], "races": 0}}
        hot_jockeys = set()
        hot_stables = set()
        jockey_counts = {}
        stable_counts = {}

        for race in prior_races:
            r_type = str(race.get("race_type", ""))
            norm_type = "芝" if "芝" in r_type else ("ダート" if "ダ" in r_type or "ダート" in r_type else "")
            if not norm_type:
                continue

            bias_by_type[norm_type]["races"] += 1
            results = race.get("results", []) or race.get("horses", [])

            for h in results:
                if not isinstance(h, dict):
                    continue
                rank_str = str(h.get("rank", ""))
                if not rank_str.isdigit():
                    continue
                rank = int(rank_str)

                b_num_str = str(h.get("bracket_num", ""))
                b_num = int(b_num_str) if b_num_str.isdigit() else 0
                passing = str(h.get("passing_order", "") or h.get("通過", ""))
                jname = str(h.get("jockey", "")).strip()
                tname = str(h.get("stable", "")).strip()

                if rank <= 3:
                    if jname:
                        jockey_counts[jname] = jockey_counts.get(jname, 0) + 1
                    if tname:
                        stable_counts[tname] = stable_counts.get(tname, 0) + 1

                c_pos = extract_last_corner_pos(passing)
                bias_by_type[norm_type]["horses"].append({
                    "rank": rank,
                    "bracket_num": b_num,
                    "corner_pos": c_pos
                })

        for j, cnt in jockey_counts.items():
            if cnt >= 2:
                hot_jockeys.add(j)
        for t, cnt in stable_counts.items():
            if cnt >= 2:
                hot_stables.add(t)

        type_analysis = {}
        for t_name, t_data in bias_by_type.items():
            tot_h = len(t_data["horses"])
            if tot_h == 0:
                type_analysis[t_name] = {}
                continue

            top3_horses = [h for h in t_data["horses"] if h["rank"] <= 3]
            tot_top3 = len(top3_horses)
            if tot_top3 == 0:
                type_analysis[t_name] = {}
                continue

            inner_cnt = sum(1 for h in top3_horses if 1 <= h["bracket_num"] <= 3)
            outer_cnt = sum(1 for h in top3_horses if 6 <= h["bracket_num"] <= 8)
            front_cnt = sum(1 for h in top3_horses if h["corner_pos"] is not None and h["corner_pos"] <= 3)
            back_cnt = sum(1 for h in top3_horses if h["corner_pos"] is not None and h["corner_pos"] >= 6)

            inner_rate = round(inner_cnt / tot_top3 * 100.0, 1)
            outer_rate = round(outer_cnt / tot_top3 * 100.0, 1)
            front_rate = round(front_cnt / tot_top3 * 100.0, 1)
            back_rate = round(back_cnt / tot_top3 * 100.0, 1)

            type_analysis[t_name] = {
                "inner_rate": inner_rate,
                "outer_rate": outer_rate,
                "front_rate": front_rate,
                "back_rate": back_rate,
                "inner_bias": inner_rate >= 40.0,
                "outer_bias": outer_rate >= 40.0,
                "front_runner_bias": front_rate >= 40.0,
                "closer_bias": back_rate >= 30.0,
            }

        result_payload = {
            "prior_date": prior_date,
            "hot_jockeys": hot_jockeys,
            "hot_stables": hot_stables,
            "type_analysis": type_analysis
        }
        cls._bias_cache[cache_key] = result_payload
        return result_payload

class RaceEvaluator:
    DEFAULT_S_JOCKEYS = ["ルメール", "C.デムーロ", "モレイラ", "川田", "川田将雅", "笹川", "笹川翼", "岡部誠", "吉原寛人", "吉村智洋"]
    DEFAULT_A_JOCKEYS = ["坂井瑠星", "坂井", "松山弘平", "松山", "武豊", "バルザローナ", "矢野", "矢野貴之", "本田", "本田正重", "今井貴大", "下原理", "藤原幹生"]
    DEFAULT_TOP_STABLES = ["友道", "須貝", "中内田", "矢作", "池江", "杉山晴", "木村", "手塚", "国枝", "藤田", "小野", "新子", "角川"]

    DEFAULT_SHINBA_JOCKEYS = ["ルメール", "川田", "川田将雅", "モレイラ", "坂井瑠星", "坂井", "戸崎", "戸崎圭太", "横山武"]
    DEFAULT_SHINBA_STABLES = ["木村", "中内田", "手塚", "須貝", "堀", "矢作"]
    DEFAULT_GRADED_JOCKEYS = ["ルメール", "モレイラ", "川田", "川田将雅", "武豊", "C.デムーロ", "坂井瑠星", "坂井", "松山"]
    DEFAULT_GRADED_STABLES = ["矢作", "木村", "中内田", "友道", "堀", "池江", "須貝"]
    DEFAULT_BAD_CONDITION_JOCKEYS = ["戸崎", "戸崎圭太", "ルメール", "モレイラ", "川田", "川田将雅", "横山武", "丹内"]
    DEFAULT_BAD_CONDITION_STABLES = ["矢作", "木村", "堀", "手塚", "須貝"]

    VENUE_PROFILES = {
        "FRONT_RUNNER_SHORT": ["浦和", "川崎", "園田", "高知", "姫路", "笠松", "水沢"],
        "SPEED_LONG_STRAIGHT": ["大井", "門別", "盛岡", "東京", "阪神", "京都", "新潟"],
        "STANDARD": ["水沢", "金沢", "名古屋", "船橋", "佐賀", "小倉", "福島", "中京", "札幌", "函館"]
    }

    def __init__(
        self,
        config: SimulationConfig,
        jockey_profiles: Optional[Dict[str, Dict[str, Any]]] = None,
        trainer_profiles: Optional[Dict[str, Dict[str, Any]]] = None,
        empirical_races: Optional[List[Dict[str, Any]]] = None,
        results_dir: Optional[Path] = None
    ):
        self.config = config
        self.jockey_profiles = jockey_profiles or {}
        self.trainer_profiles = trainer_profiles or {}
        self.empirical_races = empirical_races or []
        self.results_dir = Path(results_dir) if results_dir else Path("data/results")
        self.time_index_engine = TimeIndexEngine(empirical_races)

        self.s_jockeys = set(self.DEFAULT_S_JOCKEYS)
        self.a_jockeys = set(self.DEFAULT_A_JOCKEYS)
        self.top_stables = set(self.DEFAULT_TOP_STABLES)

        self.shinba_jockeys = set(self.DEFAULT_SHINBA_JOCKEYS)
        self.shinba_stables = set(self.DEFAULT_SHINBA_STABLES)
        self.graded_jockeys = set(self.DEFAULT_GRADED_JOCKEYS)
        self.graded_stables = set(self.DEFAULT_GRADED_STABLES)
        self.bad_condition_jockeys = set(self.DEFAULT_BAD_CONDITION_JOCKEYS)
        self.bad_condition_stables = set(self.DEFAULT_BAD_CONDITION_STABLES)

        if self.jockey_profiles:
            for j_name, prof in self.jockey_profiles.items():
                rides = prof.get("rides", 0)
                rate = prof.get("fukusho_rate", 0.0)
                if rides >= 3:
                    if rate >= 35.0:
                        self.s_jockeys.add(j_name)
                    elif rate >= 22.0:
                        self.a_jockeys.add(j_name)

        if self.trainer_profiles:
            for t_name, prof in self.trainer_profiles.items():
                runs = prof.get("runs", 0)
                rate = prof.get("fukusho_rate", 0.0)
                if runs >= 3 and rate >= 28.0:
                    self.top_stables.add(t_name)

    def get_venue_profile_type(self, venue_name: str) -> str:
        for ptype, venues in self.VENUE_PROFILES.items():
            if any(v in venue_name for v in venues):
                return ptype
        return "STANDARD"

    def evaluate_race(
        self,
        race_json: Dict[str, Any],
        horse_master_dict: Dict[str, Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        results = race_json.get("shutuba_horses", []) or race_json.get("results", []) or race_json.get("horses", [])
        race_track = str(race_json.get("race_track", ""))
        race_type = str(race_json.get("race_type", ""))
        race_class = str(race_json.get("race_class", ""))
        race_name = str(race_json.get("race_name", ""))
        race_grade = str(race_json.get("race_grade", ""))
        condition = str(race_json.get("condition", ""))

        is_shinba_maiden = ("新馬" in race_name or "未勝利" in race_name or "新馬" in race_class or "未勝利" in race_class)
        is_graded_race = (any(g in race_grade.upper() for g in ["G1", "G2", "G3", "JG1", "JG2", "JG3"]) or "重賞" in race_name or "重賞" in race_class)
        is_bad_condition = (condition in ["重", "不", "不良", "水浮"])
        venue_profile_type = self.get_venue_profile_type(race_track)

        is_dirt = ("ダ" in race_type or "ダート" in race_type or any(v in race_track for v in ["大井", "浦和", "園田", "名古屋", "金沢", "船橋", "川崎", "門別", "高知", "佐賀", "笠松", "姫路"]))
        is_turf = ("芝" in race_type)

        target_date_val = str(race_json.get("target_date", ""))
        prior_bias = {}
        if self.results_dir and target_date_val and race_track:
            prior_bias = DailyBiasAnalyzer.extract_prior_bias(
                self.results_dir,
                target_date_val,
                race_track,
                all_races=self.empirical_races
            )

        evaluated_horses = []

        for horse in results:
            horse_id = str(horse.get("horse_id", ""))
            horse_num = str(horse.get("horse_num", ""))
            bracket_num = str(horse.get("bracket_num", ""))
            jockey = str(horse.get("jockey", ""))
            rank = str(horse.get("rank", ""))
            odds = str(horse.get("odds", "0"))
            popularity = str(horse.get("popularity", "0"))
            stable = str(horse.get("stable", ""))
            horse_weight_str = str(horse.get("horse_weight", "0"))

            horse_name = str(horse.get("horse_name", "")).strip()
            clean_h_id = re.sub(r"\D", "", horse_id)
            master_data = (
                horse_master_dict.get(horse_id)
                or horse_master_dict.get(clean_h_id)
                or horse_master_dict.get(horse_name)
                or {}
            )
            raw_history = master_data.get("horse_history", [])

            # ✅ 1. 先に normalize_horse_history で 2次元リストを Dict のリストに変換
            history = normalize_horse_history(raw_history)
            # ✅ 2. 辞書化された履歴に対して filter_past_history（当日・未来データ除外）を適用
            target_date_val = str(race_json.get("target_date", ""))
            target_race_id_val = str(race_json.get("race_id", ""))
            history = filter_past_history(history, target_date_val, target_race_id_val)

            dist_str = re.sub(r"[^0-9]", "", str(race_json.get("race_distance", "1600")))
            target_dist_int = int(dist_str) if dist_str else 1600

            pred_time_sec, time_diff_sec, speed_idx, time_comment = self.time_index_engine.calculate_predicted_time_and_index(
                history,
                target_track=race_track,
                target_type=race_type,
                target_distance=target_dist_int,
                target_class=race_class,
                target_cond=condition
            )

            reasons = []
            if history and len(history) > 0:
                if speed_idx is not None:
                    score = float(speed_idx)
                    p_time_str = seconds_to_time(pred_time_sec) if pred_time_sec else "-"
                    reasons.append(f"ベース能力(予測タイム:{p_time_str} / 指数:{speed_idx:.1f}): {speed_idx:.1f}点")
                else:
                    score = self.config.default_base_score
                    reasons.append(f"ベース能力(過去走基本点): {score:.1f}点")
            else:
                score = self.config.newcomer_base_ability_score
                reasons.append(f"ベース能力(新馬・想定点): {score:.1f}点")

            if history and len(history) > 0:
                valid_ranks = []
                top3_cnt = 0
                same_course_top3 = 0
                same_course_cnt = 0
                min_time_diff = 99.0

                for h_row in history[:5]:
                    r_str = str(h_row.get("着順", ""))
                    if r_str.isdigit():
                        r_val = int(r_str)
                        valid_ranks.append(r_val)
                        if r_val <= 3:
                            top3_cnt += 1

                    h_track = str(h_row.get("開催", "") or h_row.get("場名", ""))
                    if race_track and race_track in h_track:
                        same_course_cnt += 1
                        if r_str.isdigit() and int(r_str) <= 3:
                            same_course_top3 += 1

                    td_str = str(h_row.get("着差", "") or h_row.get("タイム差", ""))
                    try:
                        td_val = float(re.sub(r"[^0-9.]", "", td_str))
                        if td_val < min_time_diff:
                            min_time_diff = td_val
                    except ValueError:
                        pass

                n_runs = len(valid_ranks)
                avg_rank = (sum(valid_ranks) / n_runs) if n_runs > 0 else 99.0
                place_rate = (top3_cnt / n_runs * 100.0) if n_runs > 0 else 0.0

                if place_rate >= 60.0 or avg_rank <= 3.0:
                    score += self.config.ability_place_rate_high_score
                    reasons.append(f"近5走好走率極高(複勝率{place_rate:.0f}%/平均{avg_rank:.1f}位) +{self.config.ability_place_rate_high_score:.1f}pt")
                elif place_rate >= 40.0 or avg_rank <= 5.0:
                    score += self.config.ability_place_rate_mid_score
                    reasons.append(f"近5走安定(複勝率{place_rate:.0f}%/平均{avg_rank:.1f}位) +{self.config.ability_place_rate_mid_score:.0f}pt")
                elif place_rate >= 20.0 or avg_rank <= 7.0:
                    score += self.config.ability_place_rate_low_score
                    reasons.append(f"近5走掲示板級(複勝率{place_rate:.0f}%/平均{avg_rank:.1f}位) +{self.config.ability_place_rate_low_score:.0f}pt")

                if min_time_diff <= 0.2:
                    score += self.config.time_diff_excellent_score
                    reasons.append(f"最高スピード(接戦差{min_time_diff:.1f}s) +{self.config.time_diff_excellent_score:.1f}pt")
                elif min_time_diff <= 0.5:
                    score += self.config.time_diff_good_score
                    reasons.append(f"接戦好走歴(着差{min_time_diff:.1f}s) +{self.config.time_diff_good_score:.0f}pt")

                if same_course_cnt >= 2:
                    sc_rate = (same_course_top3 / same_course_cnt * 100.0)
                    if sc_rate >= 50.0:
                        score += self.config.course_distance_aptitude_high
                        reasons.append(f"同コース超得意(複勝率{sc_rate:.0f}%) +{self.config.course_distance_aptitude_high:.1f}pt")
                    elif sc_rate >= 30.0:
                        score += self.config.course_distance_aptitude_mid
                        reasons.append(f"同コース適性高(複勝率{sc_rate:.0f}%) +{self.config.course_distance_aptitude_mid:.0f}pt")

                if any(r <= 3 for r in valid_ranks):
                    score += self.config.class_proven_score
                    reasons.append(f"同クラス1~3着実績あり +{self.config.class_proven_score:.1f}pt")

            try:
                b_num = int(bracket_num)
            except ValueError:
                b_num = 0

            if is_dirt:
                if b_num >= 5:
                    score += self.config.dirt_outer_bracket_score
                    reasons.append(f"ダート外枠優位({b_num}枠) +{self.config.dirt_outer_bracket_score:.1f}pt")
            elif is_turf:
                if b_num in [5, 7]:
                    score += self.config.turf_favorable_bracket_score
                    reasons.append(f"芝好走枠({b_num}枠) +{self.config.turf_favorable_bracket_score:.1f}pt")

            is_s_jockey = any(sj in jockey for sj in self.s_jockeys)
            is_a_jockey = any(aj in jockey for aj in self.a_jockeys)

            if is_s_jockey:
                score += self.config.s_jockey_score
                reasons.append(f"S評価騎手({jockey}) +{self.config.s_jockey_score:.1f}pt")
            elif is_a_jockey:
                score += self.config.a_jockey_score
                reasons.append(f"A評価騎手({jockey}) +{self.config.a_jockey_score:.1f}pt")

            if prior_bias and "type_analysis" in prior_bias:
                p_date = prior_bias.get("prior_date", "")
                norm_track_type = "芝" if is_turf else ("ダート" if is_dirt else "")
                type_ana = prior_bias["type_analysis"].get(norm_track_type, {})

                if type_ana:
                    if type_ana.get("inner_bias") and 1 <= b_num <= 3:
                        score += 1.5
                        reasons.append(f"前日({p_date})【{norm_track_type}】内枠優勢バイアス(複勝率{type_ana['inner_rate']}%) +1.5pt")
                    elif type_ana.get("outer_bias") and 6 <= b_num <= 8:
                        score += 1.5
                        reasons.append(f"前日({p_date})【{norm_track_type}】外枠優勢バイアス(複勝率{type_ana['outer_rate']}%) +1.5pt")

                if jockey in prior_bias.get("hot_jockeys", set()):
                    score += 1.0
                    reasons.append(f"前日({p_date})同会場好調騎手({jockey}) +1.0pt")
                if stable in prior_bias.get("hot_stables", set()):
                    score += 1.0
                    reasons.append(f"前日({p_date})同会場好調厩舎({stable}) +1.0pt")

            final_score = min(100.0, max(0.0, round(score, 1)))

            evaluated_horses.append({
                "horse_id": horse_id,
                "horse_num": horse_num,
                "bracket_num": bracket_num,
                "horse_name": horse.get("horse_name", ""),
                "rank": rank,
                "odds": odds,
                "popularity": popularity,
                "jockey": jockey,
                "stable": stable,
                "score": final_score,
                "predicted_time": seconds_to_time(pred_time_sec) if pred_time_sec else "-",
                "time_diff": time_diff_sec,
                "max_time_index": speed_idx,
                "reasons": reasons,
                "raw_reasons": horse.get("reasons", [])
            })

        # ✅ 3. 出走全頭のスコア算出後、総合スコア順（降順）に明示的に並べ替え
        evaluated_horses.sort(key=lambda x: x["score"], reverse=True)

        # ✅ 4. 展開シナリオ（NkPaceSimulator）による動的展開補正 (±1.5pt)
        if NkPaceSimulator is not None and evaluated_horses:
            try:
                dist_str = str(race_json.get("race_distance", "1400"))
                dist_match = re.search(r'\d+', dist_str)
                dist_m = int(dist_match.group()) if dist_match else 1400

                pace_sim = NkPaceSimulator(venue_name=race_track, distance_m=dist_m)
                pace_res = pace_sim.simulate(evaluated_horses, race_json, horse_master_dict)

                if pace_res:
                    sc_a = pace_res.get("scenario_a", {})
                    sc_b = pace_res.get("scenario_b", {})
                    prob_high = sc_a.get("probability", 0)
                    prob_slow = sc_b.get("probability", 0)

                    if prob_high >= 40:
                        pace_mode = "HIGH"
                    elif prob_slow >= 40:
                        pace_mode = "SLOW"
                    else:
                        pace_mode = "MID"

                    if pace_mode != "MID":
                        for h in evaluated_horses:
                            h_id = str(h.get("horse_id", ""))
                            master = horse_master_dict.get(h_id)
                            tactic, _ = pace_sim._determine_tactic(h, master)

                            adj = 0.0
                            reason_msg = ""

                            if pace_mode == "HIGH":
                                if tactic == "逃げ":
                                    adj = -1.5
                                    reason_msg = "ハイペース想定(逃げ競合・ハナ争い負荷) -1.5pt"
                                elif tactic in ["差し", "追込"]:
                                    adj = 1.5
                                    reason_msg = "ハイペース想定(前崩れ展開好機) +1.5pt"
                            elif pace_mode == "SLOW":
                                if tactic in ["逃げ", "先行"]:
                                    adj = 1.5
                                    reason_msg = "スローペース想定(単騎前残り恵まれ) +1.5pt"
                                elif tactic == "追込":
                                    adj = -1.0
                                    reason_msg = "スローペース想定(後方届かず懸念) -1.0pt"

                            if adj != 0.0:
                                h["score"] = min(100.0, max(0.0, round(h["score"] + adj, 1)))
                                h["reasons"].append(reason_msg)

                        # 展開補正後の再ソート
                        evaluated_horses.sort(key=lambda x: x["score"], reverse=True)
            except Exception as e:
                logger.error(f"Pace score adjustment error: {e}")

        return evaluated_horses

class SimulationEngine:
    def __init__(self, results_dir: str = "data/results", horses_dir: str = "data/horses"):
        self.results_dir = Path(results_dir)
        self.horses_dir = Path(horses_dir)

    def load_horse_master(self, force_reload: bool = False) -> Dict[str, Dict[str, Any]]:
        if not self.horses_dir.exists():
            return {}

        cache_dir = self.horses_dir.parent / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / f"horse_master_{self.horses_dir.name}.pkl"

        json_files = list(self.horses_dir.glob("**/*.json"))
        if not json_files:
            return {}

        latest_mtime = max((f.stat().st_mtime for f in json_files), default=0.0)

        if not force_reload and cache_file.exists() and cache_file.stat().st_mtime >= latest_mtime:
            try:
                with open(cache_file, "rb") as fp:
                    return pickle.load(fp)
            except Exception as e:
                logger.warning(f"馬マスターキャッシュ読み込み失敗: {e}")

        horse_dict = {}
        def _load_single_json(f_path):
            try:
                with open(f_path, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                    h_id = data.get("horse_id") or f_path.stem
                    h_name = data.get("horse_name") or ""
                    return h_id, h_name, f_path.stem, data
            except Exception:
                return None, None, None, None

        max_workers = min(32, (os.cpu_count() or 4) * 4)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            results = executor.map(_load_single_json, json_files)
            for h_id, h_name, stem, data in results:
                if data:
                    if h_id:
                        h_id_str = str(h_id).strip()
                        horse_dict[h_id_str] = data
                        clean_id = re.sub(r"\D", "", h_id_str)
                        if clean_id:
                            horse_dict[clean_id] = data
                    if stem:
                        stem_str = str(stem).strip()
                        horse_dict[stem_str] = data
                        clean_stem = re.sub(r"\D", "", stem_str)
                        if clean_stem:
                            horse_dict[clean_stem] = data
                    if h_name:
                        horse_dict[str(h_name).strip()] = data

        try:
            with open(cache_file, "wb") as fp:
                pickle.dump(horse_dict, fp, protocol=pickle.HIGHEST_PROTOCOL)
        except Exception as e:
            logger.warning(f"馬マスターキャッシュ保存失敗: {e}")

        return horse_dict

    def load_all_races(self, force_reload: bool = False) -> List[Dict[str, Any]]:
        if not self.results_dir.exists():
            return []

        cache_dir = self.results_dir.parent / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / f"all_races_{self.results_dir.name}.pkl"

        json_files = sorted(list(self.results_dir.glob("**/*.json")))
        if not json_files:
            return []

        latest_mtime = max((f.stat().st_mtime for f in json_files), default=0.0)

        if not force_reload and cache_file.exists() and cache_file.stat().st_mtime >= latest_mtime:
            try:
                with open(cache_file, "rb") as fp:
                    return pickle.load(fp)
            except Exception as e:
                logger.warning(f"全レース結果キャッシュ読み込み失敗: {e}")

        races = []
        def _load_race_file(f_path):
            try:
                with open(f_path, "r", encoding="utf-8") as fp:
                    return json.load(fp)
            except Exception:
                return None

        max_workers = min(32, (os.cpu_count() or 4) * 4)
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            results = executor.map(_load_race_file, json_files)
            for r_data in results:
                if r_data:
                    races.append(r_data)

        try:
            with open(cache_file, "wb") as fp:
                pickle.dump(races, fp, protocol=pickle.HIGHEST_PROTOCOL)
        except Exception as e:
            logger.warning(f"全レース結果キャッシュ保存失敗: {e}")

        return races

    def parse_payout_amount(self, payout_str: str) -> float:
        if not payout_str:
            return 0.0
        cleaned = re.sub(r"[^0-9]", "", str(payout_str))
        return float(cleaned) if cleaned else 0.0

    def run_simulation(
        self,
        config: SimulationConfig,
        races_list: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        horse_master = self.load_horse_master()
        all_races = races_list if races_list is not None else self.load_all_races()
        j_prof, t_prof = PersonnelTrendAnalyzer.extract_profiles_from_races(all_races)
        evaluator = RaceEvaluator(config, jockey_profiles=j_prof, trainer_profiles=t_prof, empirical_races=all_races, results_dir=self.results_dir)

        total_races_evaluated = 0
        skipped_races_by_confidence = 0
        skipped_horses_by_odds = 0
        total_races = 0
        total_bets = 0.0
        total_return = 0.0
        hits = 0

        rank_levels = {"S": 4, "A": 3, "B": 2, "C": 1, "ALL": 0}
        target_conf_level = rank_levels.get(config.min_axis_confidence, 0)

        for race_json in all_races:
            evaluated = evaluator.evaluate_race(race_json, horse_master)
            if not evaluated:
                continue

            total_races_evaluated += 1

            # 1. 軸信頼度（勝負度サマリー）フィルター判定
            top_score = evaluated[0]["score"] if len(evaluated) > 0 else 0.0
            second_score = evaluated[1]["score"] if len(evaluated) > 1 else (top_score - 5.0)
            conf_rank, conf_label = determine_axis_confidence_rank(top_score, second_score)
            current_conf_level = rank_levels.get(conf_rank, 0)

            if current_conf_level < target_conf_level:
                skipped_races_by_confidence += 1
                continue

            # スコア閾値による選出
            target_horses = [h for h in evaluated if h["score"] >= config.min_score_threshold][:config.top_n_selection]
            if not target_horses:
                continue

            # 2. オッズフィルター判定
            filtered_target_horses = []
            for h in target_horses:
                try:
                    h_odds = float(h.get("odds", 0.0))
                except (ValueError, TypeError):
                    h_odds = 0.0

                if config.min_odds <= h_odds <= config.max_odds:
                    filtered_target_horses.append(h)
                else:
                    skipped_horses_by_odds += 1

            if not filtered_target_horses:
                continue

            total_races += 1
            race_id = str(race_json.get("race_id", ""))
            payouts_info = race_json.get("payouts", {})

            race_bet = 0.0
            race_payout = 0.0
            hit_flag = False

            if config.bet_type == "tansho":
                top_horse = filtered_target_horses[0]
                race_bet = config.bet_unit_amount
                if str(top_horse["rank"]) == "1":
                    hit_flag = True
                    tan_info = payouts_info.get("単勝", {})
                    payout_list = tan_info.get("payouts", [])
                    if payout_list:
                        race_payout = self.parse_payout_amount(payout_list[0])
                    else:
                        try:
                            race_payout = config.bet_unit_amount * float(top_horse["odds"])
                        except ValueError:
                            race_payout = 0.0

            elif config.bet_type == "fukusho":
                top_horse = filtered_target_horses[0]
                race_bet = config.bet_unit_amount
                if str(top_horse["rank"]) in ["1", "2", "3"]:
                    hit_flag = True
                    fuku_info = payouts_info.get("複勝", {})
                    res_list = fuku_info.get("results", [])
                    pay_list = fuku_info.get("payouts", [])
                    h_num = str(top_horse["horse_num"])
                    if h_num in res_list and len(pay_list) > res_list.index(h_num):
                        race_payout = self.parse_payout_amount(pay_list[res_list.index(h_num)])
                    else:
                        try:
                            race_payout = config.bet_unit_amount * (float(top_horse.get("odds", 1.5)) if float(top_horse.get("odds", 1.5)) > 0 else 1.5)
                        except ValueError:
                            race_payout = config.bet_unit_amount * 1.5

            elif config.bet_type == "umaren":
                if len(filtered_target_horses) >= 2:
                    comb_count = (len(filtered_target_horses) * (len(filtered_target_horses) - 1)) // 2
                    race_bet = config.bet_unit_amount * comb_count
                    top_ranks = [h["horse_num"] for h in evaluated if str(h["rank"]) in ["1", "2"]]
                    if len(top_ranks) == 2:
                        selected_nums = [h["horse_num"] for h in filtered_target_horses]
                        if top_ranks[0] in selected_nums and top_ranks[1] in selected_nums:
                            hit_flag = True
                            uma_info = payouts_info.get("馬連", {})
                            pay_list = uma_info.get("payouts", [])
                            if pay_list:
                                race_payout = self.parse_payout_amount(pay_list[0])

            elif config.bet_type == "wide":
                if len(filtered_target_horses) >= 2:
                    comb_count = (len(filtered_target_horses) * (len(filtered_target_horses) - 1)) // 2
                    race_bet = config.bet_unit_amount * comb_count
                    top_ranks = [h["horse_num"] for h in evaluated if str(h["rank"]) in ["1", "2", "3"]]
                    selected_nums = [h["horse_num"] for h in filtered_target_horses]
                    hit_pairs = 0
                    for i in range(len(top_ranks)):
                        for j in range(i + 1, len(top_ranks)):
                            if top_ranks[i] in selected_nums and top_ranks[j] in selected_nums:
                                hit_pairs += 1
                    if hit_pairs > 0:
                        hit_flag = True
                        wide_info = payouts_info.get("ワイド", {})
                        pay_list = wide_info.get("payouts", [])
                        for pay_val in pay_list[:hit_pairs]:
                            race_payout += self.parse_payout_amount(pay_val)

            total_bets += race_bet
            total_return += race_payout
            if hit_flag:
                hits += 1

        recovery_rate = (total_return / total_bets * 100.0) if total_bets > 0 else 0.0
        hit_rate = (hits / total_races * 100.0) if total_races > 0 else 0.0

        return {
            "total_races_evaluated": total_races_evaluated,
            "total_races": total_races,
            "skipped_races_by_confidence": skipped_races_by_confidence,
            "skipped_horses_by_odds": skipped_horses_by_odds,
            "total_bets": total_bets,
            "total_return": total_return,
            "recovery_rate": round(recovery_rate, 1),
            "hit_rate": round(hit_rate, 1),
            "hits": hits,
            "config": config
        }

    def run_filtered_comparison_backtest(
        self,
        base_config: Optional[SimulationConfig] = None,
        races_list: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        """
        オッズフィルター・勝負度サマリー（軸信頼度ランク）ごとの
        レース絞り込みバックテストを一括実行し、回収率・的中率の改善効果を比較分析する
        """
        if base_config is None:
            base_config = SimulationConfig(bet_type="tansho", top_n_selection=1, min_score_threshold=30.0)

        all_races = races_list if races_list is not None else self.load_all_races()

        # 比較用グリッド条件
        filter_scenarios = [
            ("① 【ベースライン】絞り込みなし (全レース対象)", SimulationConfig(
                bet_type=base_config.bet_type, top_n_selection=base_config.top_n_selection,
                min_score_threshold=base_config.min_score_threshold, min_odds=1.0, max_odds=999.0, min_axis_confidence="ALL"
            )),
            ("② 【勝負度サマリー】軸信頼度 Aランク以上 (有力軸・鉄板軸厳選)", SimulationConfig(
                bet_type=base_config.bet_type, top_n_selection=base_config.top_n_selection,
                min_score_threshold=base_config.min_score_threshold, min_odds=1.0, max_odds=999.0, min_axis_confidence="A"
            )),
            ("③ 【勝負度サマリー】軸信頼度 Sランクのみ (鉄板軸超厳選)", SimulationConfig(
                bet_type=base_config.bet_type, top_n_selection=base_config.top_n_selection,
                min_score_threshold=base_config.min_score_threshold, min_odds=1.0, max_odds=999.0, min_axis_confidence="S"
            )),
            ("④ 【オッズフィルター】単勝 2.5倍 〜 15.0倍 (妙味ゾーン厳選)", SimulationConfig(
                bet_type=base_config.bet_type, top_n_selection=base_config.top_n_selection,
                min_score_threshold=base_config.min_score_threshold, min_odds=2.5, max_odds=15.0, min_axis_confidence="ALL"
            )),
            ("⑤ 【二重厳選】軸信頼度 Aランク以上 ＋ 単勝 2.5倍〜15.0倍", SimulationConfig(
                bet_type=base_config.bet_type, top_n_selection=base_config.top_n_selection,
                min_score_threshold=base_config.min_score_threshold, min_odds=2.5, max_odds=15.0, min_axis_confidence="A"
            )),
            ("⑥ 【二重超厳選】軸信頼度 Sランクのみ ＋ 単勝 2.0倍〜10.0倍", SimulationConfig(
                bet_type=base_config.bet_type, top_n_selection=base_config.top_n_selection,
                min_score_threshold=base_config.min_score_threshold, min_odds=2.0, max_odds=10.0, min_axis_confidence="S"
            )),
        ]

        results = []
        for name, cfg in filter_scenarios:
            res = self.run_simulation(cfg, races_list=all_races)
            res["scenario_name"] = name
            results.append(res)

        return {
            "bet_type": base_config.bet_type,
            "total_evaluated_races": results[0]["total_races_evaluated"] if results else 0,
            "scenarios": results
        }

    def format_filtered_simulation_markdown(self, comparison_result: Dict[str, Any]) -> str:
        """
        レース絞り込みバックテスト結果を解説Markdownレポート形式に整形出力する
        """
        b_type = comparison_result.get("bet_type", "tansho")
        tot_eval = comparison_result.get("total_evaluated_races", 0)
        scenarios = comparison_result.get("scenarios", [])

        lines = [
            f"# 🎯 レース絞り込み・オッズ＆勝負度サマリー別 バックテスト検証レポート (馬券種別: {b_type})",
            "",
            f"対象過去評価レース総数: **{tot_eval} 件** から、「勝負度サマリー (軸信頼度ランク)」および「オッズフィルター (過剰人気排除・妙味狙い)」による回収率改善効果を検証した結果です。",
            "",
            "| 絞り込みシナリオ | 買付レース数 | 見送り数 | 勝率/的中率 | 購入合計 | 回収合計 | 回収率 (ROI) | 改善判定 |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :--- |"
        ]

        base_roi = scenarios[0]["recovery_rate"] if scenarios else 77.0

        for sc in scenarios:
            name = sc["scenario_name"]
            p_races = sc["total_races"]
            skipped = sc["skipped_races_by_confidence"] + sc["skipped_horses_by_odds"]
            hit_r = sc["hit_rate"]
            bets = int(sc["total_bets"])
            returns = int(sc["total_return"])
            roi = sc["recovery_rate"]

            if roi >= 100.0:
                judge = "🔥 **プラス収支達成 (超優秀)**"
            elif roi > base_roi + 5.0:
                judge = "✅ 回収率大幅改善 (+5%UP)"
            elif roi >= base_roi:
                judge = "⚠️ 同水準"
            else:
                judge = "❌ 収支悪化"

            lines.append(f"| {name} | {p_races}件 | {skipped}件 | {hit_r:.1f}% | {bets:,}円 | {returns:,}円 | **{roi:.1f}%** | {judge} |")

        lines.extend([
            "",
            "---",
            "### 💡 バックテスト分析のポイント・立ち回り指南",
            "- **軸信頼度 Aランク以上への厳選**: 勝負度サマリーで「Cランク(混戦軸)」と判定された波乱含みのレースを見送ることで、無駄な負け筋を排除できます。",
            "- **過剰人気・オッズ低すぎ馬の見送り**: 単勝オッズ2.0倍未満の絶対的人気馬に頼り切らず、2.5倍〜15.0倍の適正オッズ馬に絞ることでオッズ期待値が跳ね上がります。"
        ])

        return "\n".join(lines)



def generate_rank_stack_bar(win_pct: float, top2_pct: float, top3_pct: float, width: int = 15) -> str:
    """1着・2着・3着・着外の割合を1本のスタックバー文字で表現"""
    p1 = float(win_pct)
    p2 = max(0.0, float(top2_pct) - p1)
    p3 = max(0.0, float(top3_pct) - float(top2_pct))
    p_out = max(0.0, 100.0 - float(top3_pct))

    b1 = int(round(p1 / 100.0 * width))
    b2 = int(round(p2 / 100.0 * width))
    b3 = int(round(p3 / 100.0 * width))
    b_out = max(0, width - (b1 + b2 + b3))

    bar_str = ("█" * b1) + ("▒" * b2) + ("░" * b3) + ("·" * b_out)
    return f"[{bar_str}] (1着:{p1:.0f}%/2着:{p2:.0f}%/3着:{p3:.0f}%/着外:{p_out:.0f}%)"


class MonteCarloRaceSimulator:
    """モンテカルロ法による仮想レース反復シミュレータ"""
    def __init__(self, num_simulations: int = 1000):
        self.num_simulations = num_simulations

    def simulate(self, race_info: Dict[str, Any], predictions: List[Dict[str, Any]]) -> Dict[str, Any]:
        if not predictions:
            return {}

        import random
        n_horses = len(predictions)
        stats = {str(h["horse_num"]): {"wins": 0, "top2": 0, "top3": 0, "top5": 0, "out": 0, "horse": h} for h in predictions}

        for _ in range(self.num_simulations):
            sim_scores = []
            for h in predictions:
                base_score = float(h.get("score", 50.0))
                noise = random.gauss(0, 4.0)
                sim_score = base_score + noise
                sim_scores.append((sim_score, str(h["horse_num"])))

            sim_scores.sort(key=lambda x: x[0], reverse=True)

            for rank_idx, (_, h_num) in enumerate(sim_scores, start=1):
                st = stats[h_num]
                if rank_idx == 1:
                    st["wins"] += 1
                if rank_idx <= 2:
                    st["top2"] += 1
                if rank_idx <= 3:
                    st["top3"] += 1
                if rank_idx <= 5:
                    st["top5"] += 1
                else:
                    st["out"] += 1

        summary = []
        for h in predictions:
            h_num = str(h["horse_num"])
            st = stats[h_num]
            w_pct = (st["wins"] / self.num_simulations) * 100.0
            t2_pct = (st["top2"] / self.num_simulations) * 100.0
            t3_pct = (st["top3"] / self.num_simulations) * 100.0
            t5_pct = (st["top5"] / self.num_simulations) * 100.0
            out_pct = (st["out"] / self.num_simulations) * 100.0

            p1 = w_pct
            p2 = max(0.0, t2_pct - w_pct)
            p3 = max(0.0, t3_pct - t2_pct)

            if w_pct >= 30.0 and t3_pct >= 65.0:
                htype = "🎯 軸鉄板型"
            elif w_pct < 15.0 and t3_pct >= 55.0:
                htype = "🥈 相手・ヒモ型"
            elif w_pct >= 15.0 and (p2 + p3) < 10.0:
                htype = "💣 ピンパー型"
            elif t3_pct < 20.0:
                htype = "🔻 着外濃厚型"
            else:
                htype = "⚖️ 標準型"

            bar = generate_rank_stack_bar(w_pct, t2_pct, t3_pct)

            summary.append({
                "mark": h.get("mark", "−"),
                "horse_num": h_num,
                "bracket_num": h.get("bracket_num", "−"),
                "horse_name": h.get("horse_name", ""),
                "win_pct": round(w_pct, 1),
                "place2_pct": round(p2, 1),
                "place3_pct": round(p3, 1),
                "top3_pct": round(t3_pct, 1),
                "top5_pct": round(t5_pct, 1),
                "out_pct": round(out_pct, 1),
                "stack_bar": bar,
                "horse_type": htype
            })

        return {
            "num_simulations": self.num_simulations,
            "summary": summary
        }

    def format_mc_simulation_markdown(self, mc_res: Dict[str, Any]) -> str:
        if not mc_res or "summary" not in mc_res:
            return ""

        n_sims = mc_res.get("num_simulations", 1000)
        summary = mc_res.get("summary", [])

        lines = [
            f"## 🎲 モンテカルロ仮想レース試行 ({n_sims}回反復計算) 各着順確率分布 ＆ タイプ分析",
            "",
            "| 印 | 馬番 | 枠 | 馬名 | 1着率 (勝率) | 2着率 | 3着率 | 複勝率 (3着内) | 5着内率 | 着外率 | 着順分布スタックバー | タイプ判定 |",
            "| :---: | :---: | :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |"
        ]

        for s in summary:
            lines.append(
                f"| **{s['mark']}** | {s['horse_num']} | {s['bracket_num']} | **{s['horse_name']}** | "
                f"**{s['win_pct']}%** | {s['place2_pct']}% | {s['place3_pct']}% | **{s['top3_pct']}%** | "
                f"{s['top5_pct']}% | {s['out_pct']}% | `{s['stack_bar']}` | {s['horse_type']} |"
            )

        lines.extend([
            "",
            "> **【着順分布スタックバーの見方】** `█`:1着率 / `▒`:2着率 / `░`:3着率 / `·`:着外率",
            "> **【タイプ判定の見方】** 🎯 軸鉄板型 (単勝・軸推奨) / 🥈 相手・ヒモ型 (相手重視) / 💣 ピンパー型 (1着固定or爆発力) / 🔻 着外濃厚型 (軽視)"
        ])

        return "\n".join(lines)


class VenueRuleFinder:
    def __init__(self, engine: SimulationEngine):
        self.engine = engine

    def group_races_by_venue(self, races: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
        venue_map: Dict[str, List[Dict[str, Any]]] = {}
        for r in races:
            track = str(r.get("race_track", "その他")).strip()
            if not track:
                track = "その他"
            if track not in venue_map:
                venue_map[track] = []
            venue_map[track].append(r)
        return venue_map

    def detect_venue_patches(
        self,
        venue_name: str,
        venue_races: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        patches = []
        if not venue_races:
            return patches

        # 1. 重/不良馬場 前残りブーストパッチ
        bad_condition_races = [r for r in venue_races if str(r.get("condition", "")) in ["重", "不良", "水浮"]]
        if len(bad_condition_races) >= 3:
            patches.append({
                "rule_id": "BAD_TRACK_FRONT_RUNNER_BOOST",
                "title": f"【自動検出パッチ】{venue_name}・重/不良馬場における前残り・ポジション倍率強化",
                "condition": "馬場状態が『重』または『不良』の開催日",
                "effect_description": "4角3番手以内の展開想定馬に対し、ポジションスコアを 1.25倍〜1.3倍（+5〜8点）へ自動増幅",
                "score_delta": 6.0
            })

        # 2. 浦和・水沢・園田・笠松等 小回り競馬場専用 特例パッチ
        short_turn_venues = ["浦和", "水沢", "園田", "笠松", "高知", "姫路", "川崎", "名古屋", "佐賀"]
        if any(sv in venue_name for sv in short_turn_venues):
            patches.append({
                "rule_id": f"SHORT_TRACK_INNER_FRONT_{venue_name}",
                "title": f"【自動検出パッチ】{venue_name}・小回り内枠(1~3枠)×逃げ・先行超優位バイアス",
                "condition": f"会場が『{venue_name}』 かつ 1〜3枠 かつ 逃げ・先行脚質",
                "effect_description": "1角までの距離の短さと小回り急コーナーバイアスを考慮し、評価スコアに +3.5点 を自動加算",
                "score_delta": 3.5
            })

            patches.append({
                "rule_id": f"SHORT_TRACK_OUTER_PENALTY_{venue_name}",
                "title": f"【自動検出パッチ】{venue_name}・小回り7・8枠外回されリスクペナルティ",
                "condition": f"会場が『{venue_name}』 かつ 7〜8枠",
                "effect_description": "きついコーナーで外々を回されるポジションロスを考慮し、評価スコアから -3.0点 を自動減点",
                "score_delta": -3.0
            })

        # 3. 岩手競馬（水沢 ⇔ 盛岡）コース替わり一変パッチ
        if "水沢" in venue_name:
            patches.append({
                "rule_id": "IWATE_MORIOKA_TO_MIZUSAWA_BOOST",
                "title": "【自動検出パッチ】水沢・前走盛岡からのコース一変・小回り好転ブースト",
                "condition": "前走が『盛岡』で大敗 かつ 今回『水沢』出走の先行馬",
                "effect_description": "広大な盛岡から小回りの水沢へのコース適性一変を期待し、+3.0点 を自動加算",
                "score_delta": 3.0
            })

        # 4. 盛岡競馬場 広大コース＆高低差適性パッチ
        if "盛岡" in venue_name:
            patches.append({
                "rule_id": "MORIOKA_WIDE_COURSE_BOOST",
                "title": "【自動検出パッチ】盛岡・高低差＆広大コース適性（上がり上位・広大コース実績）",
                "condition": "会場が『盛岡』 かつ 上がり上位または広大コース(東京/阪神/大井/門別等)実績あり",
                "effect_description": "地方唯一の芝コースおよび坂のある広大ダートへの適性を評価し、+3.0点 を自動加算",
                "score_delta": 3.0
            })

        # 5. 地方小回り・オッズ過剰人気(単勝2.0倍未満)リスク回避買い目最適化パッチ
        if any(sv in venue_name for sv in ["浦和", "水沢", "盛岡", "園田", "笠松", "高知"]):
            patches.append({
                "rule_id": f"LOW_ODDS_OVERPOPULAR_FILTER_{venue_name}",
                "title": f"【自動検出パッチ】{venue_name}・過剰人気(単勝2.0倍未満)リスク回避・適正オッズ厳選",
                "condition": f"会場が『{venue_name}』 かつ 単勝オッズ2.0倍未満",
                "effect_description": "小回りトラブル時の低オッズ取りこぼしによる回収率低下を防ぐため、単勝単体購入を見送り、適正オッズ(2.5~15.0倍)馬または馬連・3連複軸へシフト",
                "score_delta": 0.0
            })

        # 6. コース・枠順成績の自動比較パッチ
        course_bracket_counts: Dict[str, Dict[str, List[int]]] = {}
        for r in venue_races:
            c_key = f"{r.get('race_type', '')} {r.get('race_distance', '')}".strip()
            if not c_key:
                c_key = "全コース"
            if c_key not in course_bracket_counts:
                course_bracket_counts[c_key] = {"inner_ranks": [], "outer_ranks": []}

            for horse in r.get("results", []):
                try:
                    b_num = int(horse.get("bracket_num", 0))
                    rank = int(horse.get("rank", 99))
                except (ValueError, TypeError):
                    continue

                if 1 <= b_num <= 3:
                    course_bracket_counts[c_key]["inner_ranks"].append(rank)
                elif 6 <= b_num <= 8:
                    course_bracket_counts[c_key]["outer_ranks"].append(rank)

        for c_key, ranks in course_bracket_counts.items():
            if len(ranks["outer_ranks"]) >= 5 and len(ranks["inner_ranks"]) >= 5:
                outer_top3_rate = sum(1 for r in ranks["outer_ranks"] if r <= 3) / len(ranks["outer_ranks"])
                inner_top3_rate = sum(1 for r in ranks["inner_ranks"] if r <= 3) / len(ranks["inner_ranks"])

                if inner_top3_rate > outer_top3_rate * 2.0:
                    patches.append({
                        "rule_id": f"COURSE_OUTER_PENALTY_{c_key.replace(' ', '_')}",
                        "title": f"【自動検出パッチ】{venue_name}・{c_key} 外枠被せられリスクペナルティ",
                        "condition": f"コース条件が 『{c_key}』 かつ 7〜8枠",
                        "effect_description": "包まれ・外回されリスクを考慮し、評価スコアから -5点 を自動減点",
                        "score_delta": -5.0
                    })
                elif outer_top3_rate > inner_top3_rate * 2.0:
                    patches.append({
                        "rule_id": f"COURSE_OUTER_BOOST_{c_key.replace(' ', '_')}",
                        "title": f"【自動検出パッチ】{venue_name}・{c_key} 外枠砂被り回避ブースト",
                        "condition": f"コース条件が 『{c_key}』 かつ 6〜8枠",
                        "effect_description": "砂被り回避・スムーズ差しを評価し、評価スコアに +5点 を自動加算",
                        "score_delta": 5.0
                    })

        return patches


    def analyze_all_venues(self) -> Dict[str, Dict[str, Any]]:
        all_races = self.engine.load_all_races()
        if not all_races:
            logger.warning("⚠️ バックテスト分析対象のレース結果データが存在しません。")
            return {}

        venue_map = self.group_races_by_venue(all_races)
        total_venues = len(venue_map)
        logger.info(f"📊 全 {total_venues} 会場のロジック最適化分析・バックテストを開始します...")

        results_by_venue = {}
        search_grid = [
            SimulationConfig(bet_type="tansho", top_n_selection=1, min_score_threshold=40.0),
            SimulationConfig(bet_type="tansho", top_n_selection=1, min_score_threshold=30.0),
            SimulationConfig(bet_type="fukusho", top_n_selection=1, min_score_threshold=30.0),
            SimulationConfig(bet_type="wide", top_n_selection=3, min_score_threshold=35.0),
        ]

        for idx, (venue_name, venue_races) in enumerate(venue_map.items(), start=1):
            logger.info(f"⏳ [{idx}/{total_venues}] 会場ロジック分析中: {venue_name} ({len(venue_races)} レース)...")
            best_config = None
            best_stats = {"recovery_rate": -1.0}

            for cfg in search_grid:
                res = self.engine.run_simulation(cfg, races_list=venue_races)
                if res["recovery_rate"] > best_stats["recovery_rate"]:
                    best_stats = res
                    best_config = cfg

            if best_config is None:
                best_config = SimulationConfig()

            patches = self.detect_venue_patches(venue_name, venue_races)

            results_by_venue[venue_name] = {
                "venue_name": venue_name,
                "race_count": len(venue_races),
                "best_config": best_config,
                "best_stats": best_stats,
                "patches": patches
            }

        return results_by_venue

class RacePredictor:
    def __init__(self, evaluator: RaceEvaluator):
        self.evaluator = evaluator

    def predict_race(self, race_json: Dict[str, Any], horse_master_dict: Dict[str, Dict[str, Any]], mc_trials: int = 0) -> Dict[str, Any]:
        evaluated = self.evaluator.evaluate_race(race_json, horse_master_dict)
        if not evaluated:
            return {}

        top_score = evaluated[0]["score"] if evaluated else 60.0
        second_score = evaluated[1]["score"] if len(evaluated) >= 2 else (top_score - 5.0)
        fifth_score = evaluated[4]["score"] if len(evaluated) >= 5 else (top_score - 10.0)

        score_gap_5 = top_score - fifth_score
        score_gap_2 = top_score - second_score

        if score_gap_5 >= 10.0:
            chaos_type = "堅調レース (1強・上位抗争)"
            chaos_stars = "★☆☆☆☆ (低)"
            max_delta = 2
        elif score_gap_5 >= 5.0:
            chaos_type = "標準レース (平穏〜中波乱)"
            chaos_stars = "★★★☆☆ (中)"
            max_delta = 3
        else:
            chaos_type = "大混戦レース (波乱警戒・ヒモ荒れ)"
            chaos_stars = "★★★★★ (高)"
            max_delta = 4

        if top_score >= 75.0 and score_gap_2 >= 4.0:
            axis_confidence = "【Sランク】鉄板軸 (圧倒的一強)"
        elif top_score >= 65.0 or score_gap_2 >= 2.5:
            axis_confidence = "【Aランク】有力軸 (上位堅実)"
        elif top_score >= 55.0 and score_gap_2 >= 1.0:
            axis_confidence = "【Bランク】標準軸 (展開次第)"
        else:
            axis_confidence = "【Cランク】混戦軸 (軸崩れ警戒)"

        if score_gap_5 >= 10.0:
            bet_style = "【本線勝負】少点数・馬連/馬単絞り買い推奨"
            short_summary = "上位人気の実力馬が拮抗しており堅実な展開が予想されます。本線を中心に少点数で手堅く狙うのが有効です。"
        elif score_gap_5 >= 5.0:
            bet_style = "【バランス重視】馬連・ワイド軸流し（紐穴警戒）"
            short_summary = "標準的な混戦模様です。軸馬からの相手選びで穴馬の飛び込みにも配慮した資金配分が推奨されます。"
        else:
            bet_style = "【高配当狙い】手広く3連複/3連単フォーメーション軸流し"
            short_summary = "全頭のスコア差が小さく非常に難解な大混戦模様。特定展開・バイアスによる紐荒れ・高配当跳ねに警戒が必要です。"

        delta_count = 0
        predictions = []

        for idx, h in enumerate(evaluated):
            score_diff = top_score - h["score"]
            reasons = " ".join(h.get("reasons", []))
            jockey = str(h.get("jockey", ""))

            if idx == 0:
                mark = "◎"
            elif idx == 1:
                mark = "○"
            elif idx == 2:
                mark = "▲"
            elif 3 <= idx <= 5 and ("バイアス" in reasons or "好調" in reasons or h["score"] >= 40.0 or any(yj in jockey for yj in ["☆", "△", "▲", "◇", "★"])):
                mark = "☆"
            else:
                if score_diff >= 20.0 or h["score"] < 20.0 or ("前走10着以下大敗" in reasons and "バイアス" not in reasons and "好調" not in reasons):
                    mark = "✕"
                elif delta_count < max_delta and score_diff <= 15.0:
                    mark = "△"
                    delta_count += 1
                else:
                    mark = "−"

            h["mark"] = mark
            predictions.append(h)

        honmei = predictions[0] if len(predictions) > 0 else None
        taikou = predictions[1] if len(predictions) > 1 else None
        tanana = predictions[2] if len(predictions) > 2 else None

        himo_candidates = [h for h in predictions[1:] if h.get("mark") in ["○", "▲", "☆", "△"]]
        himo_list = himo_candidates[:5]

        bets = {}
        if honmei:
            h_num = honmei['horse_num']
            h_name = honmei['horse_name']
            bets["単勝"] = f"【単勝】 {h_num} ({h_name}) 1点"

            if himo_list:
                himo_nums = ", ".join([h['horse_num'] for h in himo_list])
                bets["馬連"] = f"【馬連軸流し】 {h_num} − {himo_nums} (計 {len(himo_list)} 点)"
                bets["ワイド"] = f"【ワイド軸流し】 {h_num} − {himo_nums} (計 {len(himo_list)} 点)"

            if taikou and tanana:
                t_num = taikou['horse_num']
                a_num = tanana['horse_num']
                other_himos = ", ".join([h['horse_num'] for h in predictions[3:6]]) if len(predictions) > 3 else f"{t_num},{a_num}"
                bets["3連複"] = f"【3連複フォーメーション】 1頭目:{h_num} − 2頭目:{t_num},{a_num} − 3頭目:{other_himos}"

        mc_result = {}
        if mc_trials > 0:
            mc_sim = MonteCarloRaceSimulator(num_simulations=mc_trials)
            mc_result = mc_sim.simulate(race_json, predictions)

        pace_result = {}
        if NkPaceSimulator is not None:
            try:
                dist_str = str(race_json.get("race_distance", "1400"))
                dist_match = re.search(r'\d+', dist_str)
                dist_m = int(dist_match.group()) if dist_match else 1400
                track_name = str(race_json.get("race_track", ""))
                
                pace_sim = NkPaceSimulator(venue_name=track_name, distance_m=dist_m)
                pace_result = pace_sim.simulate(predictions, race_json, horse_master_dict)
            except Exception as e:
                logger.error(f"Pace simulation error: {e}")

        return {
            "race_info": race_json,
            "predictions": predictions,
            "recommended_bets": bets,
            "mc_result": mc_result,
            "pace_result": pace_result,
            "race_diagnosis": {
                "chaos_type": chaos_type,
                "chaos_stars": chaos_stars,
                "score_gap_5": round(score_gap_5, 1),
                "axis_confidence": axis_confidence,
                "bet_style": bet_style,
                "short_summary": short_summary
            }
        }

    def generate_note_markdown(self, prediction_result: Dict[str, Any]) -> str:
        race_info = prediction_result.get("race_info", {})
        preds = prediction_result.get("predictions", [])
        bets = prediction_result.get("recommended_bets", {})
        diag = prediction_result.get("race_diagnosis", {})

        track = race_info.get("race_track", "")
        race_num = race_info.get("race_num", "")
        race_name = race_info.get("race_name", "")
        target_date = race_info.get("target_date", "")

        race_grade = race_info.get("race_grade", "")
        race_class = race_info.get("race_class", "")
        race_type = race_info.get("race_type", "")
        race_distance = race_info.get("race_distance", "")
        race_course = race_info.get("race_course", "")
        weather = race_info.get("weather", "晴")
        condition = race_info.get("condition", "良")

        cond_parts = [p for p in [race_class, race_grade] if p]
        cond_str = " / ".join(cond_parts) if cond_parts else "一般"

        course_str = f"{race_type}{race_distance}".strip()
        if race_course:
            course_str += f" ({race_course})"
        if not course_str:
            course_str = "情報なし"

        lines = [
            f"# 【出走全頭能力評価・徹底予想】{target_date} {track}{race_num}R {race_name}",
            "",
            "## 📊 AIレース診断・勝負度サマリー",
            f"*   **レース混戦度・波乱度** : **【{diag.get('chaos_type', '標準')}】 {diag.get('chaos_stars', '')}** (上位〜5位スコア差: `{diag.get('score_gap_5', 0)}pt`)",
            f"*   **軸馬信頼度 (◎)** : **{diag.get('axis_confidence', '標準軸')}**",
            f"*   **推奨馬券スタイル** : **{diag.get('bet_style', 'バランス重視')}**",
            f"*   **AIレース分析見解** : {diag.get('short_summary', '')}",
            "",
            "## 📌 レース概要・条件 ＆ 馬場・コースバイアス",
            f"*   **開催日・レース** : {target_date} 【{track}】 第{race_num}R",
            f"*   **レース名・条件** : **{race_name}** （条件: {cond_str}）",
            f"*   **コース・距離** : **{course_str}**",
            f"*   **天候・馬場状態** : **天候: {weather} / 馬場状態: {condition}**",
            "",
            "## 🎯 出走全頭・総合評価スコア一覧 (100点満点採点 / 馬能力最重視版)",
            "",
            "| 印 | 馬番 | 枠 | 馬名 | 騎手 | 総合スコア | 予測タイム (基準差) | タイム指数 | 主な評価根拠 |",
            "| :---: | :---: | :---: | :--- | :--- | :---: | :---: | :---: | :--- |"
        ]

        for p in preds:
            reasons_str = " / ".join(p.get("reasons", [])[:2]) if p.get("reasons") else "基本能力評価"
            score_str = f"{p['score']:.1f}点"
            idx_val = p.get("max_time_index")
            idx_str = f"{idx_val:.1f}" if idx_val is not None else "-"
            p_time = p.get("predicted_time", "-")
            t_diff = p.get("time_diff")
            diff_str = f"{t_diff:+.2f}s" if t_diff is not None else "-"
            time_pred_str = f"{p_time} ({diff_str})" if p_time != "-" else "-"
            lines.append(f"| **{p['mark']}** | {p['horse_num']} | {p['bracket_num']} | **{p['horse_name']}** | {p['jockey']} | `{score_str}` | `{time_pred_str}` | `{idx_str}` | {reasons_str} |")

        pace_res = prediction_result.get("pace_result", {})
        if pace_res and format_pace_simulation_markdown:
            pace_md = format_pace_simulation_markdown(pace_res)
            if pace_md:
                lines.extend([
                    "",
                    pace_md
                ])

        mc_res = prediction_result.get("mc_result", {})
        if mc_res and mc_res.get("summary"):
            mc_sim = MonteCarloRaceSimulator()
            mc_md = mc_sim.format_mc_simulation_markdown(mc_res)
            if mc_md:
                lines.extend([
                    "",
                    mc_md
                ])

        lines.extend([
            "",
            "## 💡 上位・注目馬の個別評価詳細解説",
            ""
        ])

        for p in preds:
            if p["mark"] in ["◎", "○", "▲", "☆"]:
                mark_label = "本命" if p["mark"] == "◎" else ("対抗" if p["mark"] == "○" else ("単穴" if p["mark"] == "▲" else "特注穴馬"))
                lines.append(f"### {p['mark']} {mark_label}：{p['horse_num']}番 {p['horse_name']} (総合スコア: {p['score']}点)")
                for r in p.get("reasons", []):
                    lines.append(f"- {r}")
                lines.append("")

        lines.extend([
            "## 🎫 推奨買い目・資金配分アドバイス",
            ""
        ])
        for b_type, b_desc in bets.items():
            lines.append(f"- {b_desc}")

        lines.extend([
            "",
            "---",
            "*※本予想は馬自身の競走実績・タイム差・複勝率等の絶対能力評価を最重視した100点満点スコアリングロジックに基づき自動生成されています。*"
        ])

        return "\n".join(lines)

def extract_date_digits(date_val: Any) -> str:
    """日付オブジェクトや文字列からYYYYMMDDの8桁数字を抽出する"""
    if not date_val:
        return ""
    s_val = str(date_val).strip()
    digits = "".join(filter(str.isdigit, s_val))
    return digits[:8] if len(digits) >= 8 else digits


def filter_past_history(
    history: List[Dict[str, Any]],
    target_date_val: str,
    target_race_id: str = ""
) -> List[Dict[str, Any]]:
    """
    検証対象レースの日付 (target_date_val) および レースID (target_race_id) を用い、
    当日および未来のレース結果を過去走履歴から遮断（データリーク防止）する
    """
    if not history:
        return []

    target_date_norm = extract_date_digits(target_date_val)
    target_race_id_norm = str(target_race_id).strip()

    filtered = []
    for h_row in history:
        if not isinstance(h_row, dict):
            continue

        row_race_id = str(
            h_row.get("race_id", "")
            or h_row.get("race_id_str", "")
            or h_row.get("RID", "")
        ).strip()

        # 当日レースの自データを除外
        if target_race_id_norm and row_race_id and row_race_id == target_race_id_norm:
            continue

        row_date_raw = (
            h_row.get("日付")
            or h_row.get("date")
            or h_row.get("開催日")
            or h_row.get("target_date")
            or h_row.get("race_date")
            or ""
        )
        row_date_norm = extract_date_digits(row_date_raw)

        # 対象日当日および未来のレース結果を除外
        if len(row_date_norm) == 8 and len(target_date_norm) == 8:
            if row_date_norm >= target_date_norm:
                continue

        filtered.append(h_row)

    return filtered


def normalize_horse_history(raw_history: List[Any]) -> List[Dict[str, Any]]:
    """2次元リスト形式(List[List])または辞書形式(List[Dict])の過去走データをDictのリストへ一律正規化する"""
    if not raw_history:
        return []
    cleaned = []
    # Case A: List[List] 形式（1行目がヘッダー）
    if isinstance(raw_history, list) and len(raw_history) >= 1 and isinstance(raw_history[0], (list, tuple)):
        header = [str(col).strip() for col in raw_history[0]]
        for row in raw_history[1:]:
            if isinstance(row, (list, tuple)):
                row_dict = {}
                for col_name, val in zip(header, row):
                    row_dict[col_name] = str(val).strip() if val is not None else ""
                cleaned.append(row_dict)
    # Case B: List[Dict] 形式
    elif isinstance(raw_history, list):
        for h in raw_history:
            if isinstance(h, dict):
                cleaned.append(h)
    return cleaned