"""
src/core/simulator/personnel_analyzer.py
過去レース結果からの騎手・調教師プロファイル（複勝率）集計モジュール
"""

import logging
from typing import Any, Dict, List, Tuple

logger = logging.getLogger(__name__)


class PersonnelTrendAnalyzer:
    """過去レース結果から騎手および調教師の条件別複勝率プロファイルを抽出・集計するクラス"""

    @staticmethod
    def extract_profiles_from_races(
        races: List[Dict[str, Any]],
        before_date: str = "",
    ) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
        """騎手・厩舎プロファイルを集計する。

        before_date (YYYYMMDD) を指定すると、その日より前のレースだけを
        使う。過去レースの予想を作り直す際のリーケージ防止用。
        """
        jockey_stats: Dict[str, Dict[str, Any]] = {}
        trainer_stats: Dict[str, Dict[str, Any]] = {}

        for race in races:
            if before_date and str(race.get("target_date", "")) >= before_date:
                continue
            results = race.get("results", []) or race.get("horses", [])
            track = race.get("race_track", "")
            r_name = str(race.get("race_name", ""))
            r_class = str(race.get("race_class", ""))
            r_grade = str(race.get("race_grade", ""))
            cond = str(race.get("condition", ""))

            for horse in results:
                j_id = str(horse.get("jockey_id", "")).strip() or str(horse.get("jockey", "")).strip()
                t_id = str(horse.get("stable_id", "")).strip() or str(horse.get("stable", "")).strip()
                j_name = str(horse.get("jockey", "")).strip()
                t_name = str(horse.get("stable", "")).strip()
                rank_str = str(horse.get("rank", ""))

                if not rank_str.isdigit():
                    continue

                rank = int(rank_str)
                is_top3 = 1 if rank <= 3 else 0

                for key in {j_id, j_name}:
                    if key:
                        if key not in jockey_stats:
                            jockey_stats[key] = {"rides": 0, "top3": 0}
                        jockey_stats[key]["rides"] += 1
                        jockey_stats[key]["top3"] += is_top3

                for key in {t_id, t_name}:
                    if key:
                        if key not in trainer_stats:
                            trainer_stats[key] = {"runs": 0, "top3": 0}
                        trainer_stats[key]["runs"] += 1
                        trainer_stats[key]["top3"] += is_top3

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
