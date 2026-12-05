"""
src/core/simulator/bias_analyzer.py
トラックバイアス・騎手/厩舎適性・当日傾向分析モジュール
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from .sim_utils import extract_last_corner_pos


class PersonnelTrendAnalyzer:
    """過去レース結果から騎手および調教師の条件別複勝率プロファイルを抽出・集計するクラス"""

    @staticmethod
    def extract_profiles_from_races(
        races: List[Dict[str, Any]]
    ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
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
            is_graded = (
                any(g in r_grade.upper() for g in ["G1", "G2", "G3", "JG1", "JG2", "JG3"])
                or "重賞" in r_name
                or "重賞" in r_class
            )
            is_bad = cond in ["重", "不", "不良", "水浮"]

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
                            "rides": 0,
                            "top3": 0,
                            "shinba_rides": 0,
                            "shinba_top3": 0,
                            "g_rides": 0,
                            "g_top3": 0,
                            "bad_rides": 0,
                            "bad_top3": 0,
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
                            "runs": 0,
                            "top3": 0,
                            "venues": {},
                            "shinba_runs": 0,
                            "shinba_top3": 0,
                            "g_runs": 0,
                            "g_top3": 0,
                            "bad_runs": 0,
                            "bad_top3": 0,
                        }
                    trainer_stats[tname]["runs"] += 1
                    if rank <= 3:
                        trainer_stats[tname]["top3"] += 1
                    if track:
                        trainer_stats[tname]["venues"][track] = (
                            trainer_stats[tname]["venues"].get(track, 0) + (1 if rank <= 3 else 0)
                        )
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
                "shinba_fukusho_rate": round(
                    (st["shinba_top3"] / st["shinba_rides"] * 100.0) if st["shinba_rides"] > 0 else 0.0, 1
                ),
                "g_rides": st["g_rides"],
                "g_fukusho_rate": round(
                    (st["g_top3"] / st["g_rides"] * 100.0) if st["g_rides"] > 0 else 0.0, 1
                ),
                "bad_rides": st["bad_rides"],
                "bad_fukusho_rate": round(
                    (st["bad_top3"] / st["bad_rides"] * 100.0) if st["bad_rides"] > 0 else 0.0, 1
                ),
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
                "shinba_fukusho_rate": round(
                    (st["shinba_top3"] / st["shinba_runs"] * 100.0) if st["shinba_runs"] > 0 else 0.0, 1
                ),
                "g_runs": st["g_runs"],
                "g_fukusho_rate": round(
                    (st["g_top3"] / st["g_runs"] * 100.0) if st["g_runs"] > 0 else 0.0, 1
                ),
                "bad_runs": st["bad_runs"],
                "bad_fukusho_rate": round(
                    (st["bad_top3"] / st["bad_runs"] * 100.0) if st["bad_runs"] > 0 else 0.0, 1
                ),
            }

        return jockey_profiles, trainer_profiles


class DailyBiasAnalyzer:
    """開催前日・開催当日のレース結果からトラックバイアス（枠順・脚質）および好調騎手/厩舎を分析するクラス"""

    _bias_cache: Dict[Tuple[str, str, str], Dict[str, Any]] = {}

    @classmethod
    def clear_cache(cls):
        cls._bias_cache.clear()

    @classmethod
    def extract_prior_bias(
        cls,
        results_dir: Path,
        target_date: str,
        race_track: str,
        all_races: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        if not target_date or not race_track:
            return {}

        cache_key = (str(results_dir), str(target_date), str(race_track))
        if cache_key in cls._bias_cache:
            return cls._bias_cache[cache_key]

        date_races_map: Dict[str, List[Dict[str, Any]]] = {}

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

        bias_by_type: Dict[str, Dict[str, Any]] = {
            "芝": {"horses": [], "races": 0},
            "ダート": {"horses": [], "races": 0},
        }
        hot_jockeys: Set[str] = set()
        hot_stables: Set[str] = set()
        jockey_counts: Dict[str, int] = {}
        stable_counts: Dict[str, int] = {}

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
                    "corner_pos": c_pos,
                })

        for j, cnt in jockey_counts.items():
            if cnt >= 2:
                hot_jockeys.add(j)
        for t, cnt in stable_counts.items():
            if cnt >= 2:
                hot_stables.add(t)

        type_analysis: Dict[str, Dict[str, Any]] = {}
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
            "type_analysis": type_analysis,
        }
        cls._bias_cache[cache_key] = result_payload
        return result_payload
