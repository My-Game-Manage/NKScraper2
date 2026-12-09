"""
src/core/simulator/bias_analyzer.py
トラックバイアス・騎手/厩舎適性・当日傾向分析モジュール (高速メモイゼーション＆会場別インデックスキャッシュ対応)
"""

import json
import logging
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from .sim_utils import extract_last_corner_pos
except ImportError:
    try:
        from src.core.simulator.sim_utils import extract_last_corner_pos
    except ImportError:
        from sim_utils import extract_last_corner_pos

logger = logging.getLogger(__name__)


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

            for horse in results:
                j_id = str(horse.get("jockey_id", "")).strip() or str(horse.get("jockey", "")).strip()
                t_id = str(horse.get("stable_id", "")).strip() or str(horse.get("stable", "")).strip()
                rank_str = str(horse.get("rank", ""))

                if not rank_str.isdigit():
                    continue

                rank = int(rank_str)
                is_top3 = 1 if rank <= 3 else 0

                if j_id:
                    if j_id not in jockey_stats:
                        jockey_stats[j_id] = {"rides": 0, "top3": 0}
                    jockey_stats[j_id]["rides"] += 1
                    jockey_stats[j_id]["top3"] += is_top3

                if t_id:
                    if t_id not in trainer_stats:
                        trainer_stats[t_id] = {"runs": 0, "top3": 0}
                    trainer_stats[t_id]["runs"] += 1
                    trainer_stats[t_id]["top3"] += is_top3

        jockey_profiles: Dict[str, Dict[str, Any]] = {}
        for j_id, st in jockey_stats.items():
            rides = st["rides"]
            top3 = st["top3"]
            f_rate = (top3 / rides * 100.0) if rides > 0 else 0.0
            jockey_profiles[j_id] = {"rides": rides, "top3": top3, "fukusho_rate": f_rate}

        trainer_profiles: Dict[str, Dict[str, Any]] = {}
        for t_id, st in trainer_stats.items():
            runs = st["runs"]
            top3 = st["top3"]
            f_rate = (top3 / runs * 100.0) if runs > 0 else 0.0
            trainer_profiles[t_id] = {"runs": runs, "top3": top3, "fukusho_rate": f_rate}

        return jockey_profiles, trainer_profiles


class DailyBiasAnalyzer:
    """開催日・会場ごとのトラックバイアスおよび好調騎手/厩舎傾向を分析するクラス (高速メモイゼーション化対応)"""

    _bias_cache: Dict[Tuple[str, str], Dict[str, Any]] = {}
    _track_indexed_races: Dict[str, List[Dict[str, Any]]] = {}
    _indexed_races_ref_id: Optional[int] = None

    @classmethod
    def clear_cache(cls):
        """キャッシュおよびインデックスのクリア"""
        cls._bias_cache.clear()
        cls._track_indexed_races.clear()
        cls._indexed_races_ref_id = None

    @classmethod
    def _ensure_index(cls, all_races: List[Dict[str, Any]]):
        """レースリストの会場別インデックスを高速作成"""
        if cls._indexed_races_ref_id != id(all_races):
            cls._track_indexed_races = {}
            for r in all_races:
                t = str(r.get("race_track", "")).strip()
                if t not in cls._track_indexed_races:
                    cls._track_indexed_races[t] = []
                cls._track_indexed_races[t].append(r)
            cls._indexed_races_ref_id = id(all_races)

    @classmethod
    def extract_prior_bias(
        cls,
        results_dir: Path,
        target_date: str,
        target_track: str,
        all_races: Optional[List[Dict[str, Any]]] = None
    ) -> Dict[str, Any]:
        date_num = "".join(filter(str.isdigit, str(target_date)))
        if len(date_num) != 8:
            return {}

        clean_track = str(target_track).strip()
        cache_key = (date_num, clean_track)

        # O(1) キャッシュ参照
        if cache_key in cls._bias_cache:
            return cls._bias_cache[cache_key]

        prior_races = []

        if all_races is not None and len(all_races) > 0:
            cls._ensure_index(all_races)
            track_races = cls._track_indexed_races.get(clean_track, [])
            for r in track_races:
                r_date = str(r.get("target_date", ""))
                if r_date < date_num:
                    prior_races.append(r)
        elif results_dir and results_dir.exists():
            for json_file in results_dir.glob("**/*.json"):
                try:
                    with open(json_file, "r", encoding="utf-8") as fp:
                        data = json.load(fp)
                        r_date = str(data.get("target_date", ""))
                        r_track = str(data.get("race_track", "")).strip()
                        if r_track == clean_track and r_date < date_num:
                            prior_races.append(data)
                except Exception:
                    continue

        if not prior_races:
            res = {}
        else:
            prior_races.sort(key=lambda x: str(x.get("target_date", "")), reverse=True)
            latest_prior_date = str(prior_races[0].get("target_date", ""))
            day_races = [r for r in prior_races if str(r.get("target_date", "")) == latest_prior_date]

            hot_jockeys = set()
            hot_stables = set()
            type_analysis = {}

            for race in day_races:
                results = race.get("results", []) or race.get("horses", [])
                r_type = str(race.get("race_type", ""))
                norm_type = "芝" if "芝" in r_type else ("ダート" if ("ダ" in r_type or "ダート" in r_type) else "")

                if norm_type and norm_type not in type_analysis:
                    type_analysis[norm_type] = {"inner_top3": 0, "inner_total": 0, "outer_top3": 0, "outer_total": 0}

                for horse in results:
                    rank_str = str(horse.get("rank", ""))
                    if not rank_str.isdigit():
                        continue

                    rank = int(rank_str)
                    j_id = str(horse.get("jockey_id", "")).strip() or str(horse.get("jockey", "")).strip()
                    t_id = str(horse.get("stable_id", "")).strip() or str(horse.get("stable", "")).strip()
                    b_num = 0
                    try:
                        b_num = int(horse.get("bracket_num", 0))
                    except ValueError:
                        pass

                    if rank <= 3:
                        if j_id:
                            hot_jockeys.add(j_id)
                        if t_id:
                            hot_stables.add(t_id)

                    if norm_type and b_num > 0:
                        if 1 <= b_num <= 3:
                            type_analysis[norm_type]["inner_total"] += 1
                            if rank <= 3:
                                type_analysis[norm_type]["inner_top3"] += 1
                        elif 6 <= b_num <= 8:
                            type_analysis[norm_type]["outer_total"] += 1
                            if rank <= 3:
                                type_analysis[norm_type]["outer_top3"] += 1

            for n_type, stats in type_analysis.items():
                in_tot = stats["inner_total"]
                out_tot = stats["outer_total"]
                in_rate = (stats["inner_top3"] / in_tot * 100.0) if in_tot > 0 else 0.0
                out_rate = (stats["outer_top3"] / out_tot * 100.0) if out_tot > 0 else 0.0

                stats["inner_rate"] = round(in_rate, 1)
                stats["outer_rate"] = round(out_rate, 1)
                stats["inner_bias"] = (in_rate >= 40.0 and in_rate >= out_rate + 15.0)
                stats["outer_bias"] = (out_rate >= 40.0 and out_rate >= in_rate + 15.0)

            res = {
                "prior_date": latest_prior_date,
                "hot_jockeys": hot_jockeys,
                "hot_stables": hot_stables,
                "type_analysis": type_analysis
            }

        cls._bias_cache[cache_key] = res
        return res
