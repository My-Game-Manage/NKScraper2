"""
src/core/simulator/venue_ticket_optimizer.py
条件別・最適券種マトリクス抽出ツール (会場 × 競馬場 × 距離 × レース格 × 混戦度 毎の最適買い目分析) (マルチプロセス＆高速メモイゼーション対応版)
"""

import os
import re
import json
import sys
import logging
import concurrent.futures
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple, Set, Union

# NumPy / OpenBLAS のマルチスレッド干渉によるデッドロック防止設定
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
os.environ["VECLIB_MAXIMUM_THREADS"] = "1"
os.environ["NUMEXPR_NUM_THREADS"] = "1"

current_dir = Path(__file__).resolve().parent
for p_dir in [current_dir, current_dir.parent, Path('/workspace/scratch'), Path('/workspace/knowledge')]:
    if p_dir.exists() and str(p_dir) not in sys.path:
        sys.path.insert(0, str(p_dir))

try:
    from .config import SimulationConfig
    from .evaluator import RaceEvaluator
    from .bias_analyzer import PersonnelTrendAnalyzer, DailyBiasAnalyzer
    from .sim_utils import determine_axis_confidence_rank
except (ImportError, ValueError):
    try:
        from src.core.simulator.config import SimulationConfig
        from src.core.simulator.bias_analyzer import PersonnelTrendAnalyzer, DailyBiasAnalyzer
        from src.core.simulator.evaluator import RaceEvaluator
        from src.core.simulator.sim_utils import determine_axis_confidence_rank
    except (ImportError, ModuleNotFoundError):
        from config import SimulationConfig
        from bias_analyzer import PersonnelTrendAnalyzer, DailyBiasAnalyzer
        from evaluator import RaceEvaluator
        from sim_utils import determine_axis_confidence_rank

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# 🌟 マルチプロセス並列化用のワーカー初期化・タスク定義
# ----------------------------------------------------------------------
_opt_worker_master: Optional[Dict[str, Dict[str, Any]]] = None
_opt_worker_j_prof: Optional[Dict[str, Dict[str, Any]]] = None
_opt_worker_t_prof: Optional[Dict[str, Dict[str, Any]]] = None
_opt_worker_results_dir: Optional[str] = None
_opt_worker_races: Optional[List[Dict[str, Any]]] = None


def _init_optimizer_worker(
    master: Dict[str, Dict[str, Any]],
    j_prof: Dict[str, Dict[str, Any]],
    t_prof: Dict[str, Dict[str, Any]],
    results_dir_str: str,
    races: Optional[List[Dict[str, Any]]] = None
):
    global _opt_worker_master, _opt_worker_j_prof, _opt_worker_t_prof, _opt_worker_results_dir, _opt_worker_races
    _opt_worker_master = master
    _opt_worker_j_prof = j_prof
    _opt_worker_t_prof = t_prof
    _opt_worker_results_dir = results_dir_str
    _opt_worker_races = races
    if DailyBiasAnalyzer and hasattr(DailyBiasAnalyzer, "clear_cache"):
        DailyBiasAnalyzer.clear_cache()


def _optimize_single_race_task(race: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """
    1レース分の評価・16賭式シミュレーションをワーカープロセスで独立計算する
    """
    engine_cfg = SimulationConfig(bet_type="tansho", top_n_selection=1, min_score_threshold=30.0)
    evaluator = RaceEvaluator(
        engine_cfg,
        jockey_profiles=_opt_worker_j_prof,
        trainer_profiles=_opt_worker_t_prof,
        empirical_races=_opt_worker_races,
        results_dir=Path(_opt_worker_results_dir) if _opt_worker_results_dir else Path("data/results")
    )

    evaluated = evaluator.evaluate_race(race, _opt_worker_master or {})
    if not evaluated or not race.get("results"):
        return None

    top_score = evaluated[0]["score"] if len(evaluated) >= 1 else 60.0
    second_score = evaluated[1]["score"] if len(evaluated) >= 2 else (top_score - 5.0)
    third_score = evaluated[2]["score"] if len(evaluated) >= 3 else (second_score - 3.0)
    fifth_score = evaluated[4]["score"] if len(evaluated) >= 5 else (top_score - 10.0)

    score_gap_1_2 = round(top_score - second_score, 1)
    score_gap_2_3 = round(second_score - third_score, 1)
    score_gap_1_5 = round(top_score - fifth_score, 1)

    if score_gap_1_2 >= 3.0 or (top_score >= 75.0 and score_gap_1_2 >= 2.0):
        chaos_pattern = "1強型 (DOMINANT)"
    elif score_gap_1_2 <= 1.5 and score_gap_2_3 >= 1.5:
        chaos_pattern = "2強型 (DUO_BATTLE)"
    elif score_gap_1_2 <= 2.0 and (score_gap_2_3 < 1.5 or score_gap_1_5 <= 5.0):
        chaos_pattern = "大混戦型 (CHAOS_BOX)"
    else:
        chaos_pattern = "標準型 (STANDARD)"

    for idx, h in enumerate(evaluated):
        if idx == 0:
            mark = "◎"
        elif idx == 1:
            mark = "○"
        elif idx == 2:
            mark = "▲"
        elif 3 <= idx <= 5:
            mark = "☆" if idx == 3 else "△"
        else:
            mark = "−"
        h["mark"] = mark

    optimizer_inst = VenueTicketOptimizer()
    conds = optimizer_inst.classify_race_conditions(race)
    strategies = optimizer_inst.generate_strategies(evaluated)
    if not strategies:
        return None

    payouts_info = race.get("payouts", {})
    actual_results = race.get("results", [])

    st_returns = {}
    for st_name in optimizer_inst.STRATEGY_KEYS:
        if st_name in strategies:
            st_info = strategies[st_name]
            bet_amt, ret_amt, hit = optimizer_inst.evaluate_strategy_returns(st_info, actual_results, payouts_info)
            num_bets = int(bet_amt / 100.0)
            st_returns[st_name] = {
                "bet_amount": bet_amt,
                "return_amount": ret_amt,
                "hit": hit,
                "num_bets": num_bets
            }

    return {
        "conds": conds,
        "chaos_pattern": chaos_pattern,
        "st_returns": st_returns
    }


class VenueTicketOptimizer:
    """条件別（会場・コース・距離・レース格・混戦度）に最高回収率の券種パターンを分析・抽出するクラス (マルチプロセス＆キャッシュ対応)"""

    STRATEGY_KEYS = [
        "単勝1点 (◎)",
        "単勝2頭 (◎,○)",
        "馬連軸流し (◎−○▲☆△)",
        "馬連2頭軸 (◎○−相手)",
        "馬連BOX (上位4頭)",
        "馬単1着固定 (◎➔○▲☆△)",
        "馬単2頭軸裏表 (◎⇄○/◎○➔相手)",
        "馬単BOX (上位4頭)",
        "ワイド軸流し (◎−○▲)",
        "ワイドBOX (上位4頭)",
        "3連複1頭軸 (◎−○▲☆△)",
        "3連複2頭軸 (◎○−▲☆△)",
        "3連複フォーメーション (1:◎/2:○▲/3:○▲☆△)",
        "3連複BOX (上位5頭)",
        "3連単1着固定 (1:◎/2:○▲/3:○▲☆△)",
        "3連単裏表フォーメーション (1・2:◎○➔3:▲☆△)",
    ]

    def __init__(self, base_dir: Union[str, Path] = "data", test_base_dir: Union[str, Path] = "data_test"):
        self.base_dir = Path(base_dir)
        self.test_base_dir = Path(test_base_dir)

    def load_all_races(self) -> List[Dict[str, Any]]:
        races = []
        for root in [self.base_dir, self.test_base_dir]:
            results_dir = root / "results"
            if results_dir.exists():
                for f in results_dir.glob("**/*.json"):
                    try:
                        with open(f, "r", encoding="utf-8") as fp:
                            data = json.load(fp)
                            if isinstance(data, dict) and "results" in data:
                                races.append(data)
                    except Exception:
                        continue
        return races

    def _parse_payout_amount(self, payout_val: Any) -> float:
        if not payout_val:
            return 0.0
        cleaned = re.sub(r"[^\d]", "", str(payout_val))
        return float(cleaned) if cleaned else 0.0

    def classify_race_conditions(self, race_json: Dict[str, Any]) -> Dict[str, str]:
        track = str(race_json.get("race_track", "その他")).strip() or "その他"
        raw_r_num = str(race_json.get("race_num", "1")).strip()
        try:
            r_num = int(re.sub(r"\D", "", raw_r_num))
        except ValueError:
            r_num = 1

        race_type = str(race_json.get("race_type", ""))
        if "芝" in race_type:
            surface = "芝"
        elif "障" in race_type or "障害" in race_type:
            surface = "障害"
        else:
            surface = "ダート"

        dist_str = str(race_json.get("race_distance", "1400"))
        dist_m = int(re.sub(r"\D", "", dist_str)) if re.search(r"\d+", dist_str) else 1400

        if dist_m <= 1400:
            dist_cat = "短距離(~1400m)"
        elif dist_m <= 1800:
            dist_cat = "マイル(1401-1800m)"
        else:
            dist_cat = "中長距離(1801m~)"

        race_name = str(race_json.get("race_name", ""))
        race_grade = str(race_json.get("race_grade", "")).upper()
        name_str = race_name.upper()

        is_grade = (
            any(g in race_grade for g in ["G1", "G2", "G3", "JPN1", "JPN2", "JPN3", "J.G1", "J.G2", "J.G3", "L", "OP", "重賞"]) or
            any(g in name_str for g in ["G1", "G2", "G3", "JPN1", "JPN2", "JPN3", "重賞"])
        )
        is_main = (r_num >= 9) or is_grade

        race_class_cat = "メイン・後半(9-12R)" if is_main else "平場・前半(1-8R)"

        return {
            "venue": track,
            "race_num": str(r_num),
            "surface": surface,
            "dist_cat": dist_cat,
            "race_class_cat": race_class_cat,
        }

    def generate_strategies(self, predictions: List[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
        honmei = next((p for p in predictions if p.get("mark") == "◎"), None)
        taikou = next((p for p in predictions if p.get("mark") == "○"), None)
        tanana = next((p for p in predictions if p.get("mark") == "▲"), None)
        anama = next((p for p in predictions if p.get("mark") == "☆"), None)
        himo_list = [p for p in predictions if p.get("mark") in ["○", "▲", "☆", "△"]]

        if not honmei:
            return {}

        h1 = str(honmei["horse_num"]).zfill(2)
        h2 = str(taikou["horse_num"]).zfill(2) if taikou else ""
        h3 = str(tanana["horse_num"]).zfill(2) if tanana else ""
        h4 = str(anama["horse_num"]).zfill(2) if anama else ""

        all_himos = [str(p["horse_num"]).zfill(2) for p in himo_list]
        top4 = [str(p["horse_num"]).zfill(2) for p in predictions[:4]]
        top5 = [str(p["horse_num"]).zfill(2) for p in predictions[:5] if p.get("mark") in ["◎", "○", "▲", "☆", "△"]]

        other_himos = [str(p["horse_num"]).zfill(2) for p in himo_list if str(p["horse_num"]).zfill(2) not in [h1, h2]][:3]

        strategies = {}

        # 1. 単勝1点
        strategies["単勝1点 (◎)"] = {"type": "single", "horses": [h1]}

        # 2. 単勝2頭
        if h2:
            strategies["単勝2頭 (◎,○)"] = {"type": "single", "horses": [h1, h2]}

        # 3. 馬連軸流し
        if all_himos:
            pairs = {tuple(sorted([h1, p])) for p in all_himos if p != h1}
            strategies["馬連軸流し (◎−○▲☆△)"] = {"type": "umaren", "pairs": pairs}

        # 4. 馬連2頭軸
        if h2:
            pairs = {tuple(sorted([h1, h2]))}
            for p in other_himos:
                pairs.add(tuple(sorted([h1, p])))
                pairs.add(tuple(sorted([h2, p])))
            strategies["馬連2頭軸 (◎○−相手)"] = {"type": "umaren", "pairs": pairs}

        # 5. 馬連BOX
        if len(top4) >= 2:
            pairs = set()
            for i in range(len(top4)):
                for j in range(i + 1, len(top4)):
                    pairs.add(tuple(sorted([top4[i], top4[j]])))
            strategies["馬連BOX (上位4頭)"] = {"type": "umaren", "pairs": pairs}

        # 6. 馬単1着固定
        if all_himos:
            pairs = {(h1, p) for p in all_himos if p != h1}
            strategies["馬単1着固定 (◎➔○▲☆△)"] = {"type": "umatan", "pairs": pairs}

        # 7. 馬単2頭軸裏表
        if h2:
            pairs = {(h1, h2), (h2, h1)}
            for p in other_himos:
                pairs.add((h1, p))
                pairs.add((h2, p))
            strategies["馬単2頭軸裏表 (◎⇄○/◎○➔相手)"] = {"type": "umatan", "pairs": pairs}

        # 8. 馬単BOX
        if len(top4) >= 2:
            pairs = set()
            for i in range(len(top4)):
                for j in range(len(top4)):
                    if i != j:
                        pairs.add((top4[i], top4[j]))
            strategies["馬単BOX (上位4頭)"] = {"type": "umatan", "pairs": pairs}

        # 9. ワイド軸流し
        wide_himos = all_himos[:2] if len(all_himos) >= 2 else all_himos
        if wide_himos:
            pairs = {tuple(sorted([h1, p])) for p in wide_himos if p != h1}
            strategies["ワイド軸流し (◎−○▲)"] = {"type": "wide", "pairs": pairs}

        # 10. ワイドBOX
        if len(top4) >= 2:
            pairs = set()
            for i in range(len(top4)):
                for j in range(i + 1, len(top4)):
                    pairs.add(tuple(sorted([top4[i], top4[j]])))
            strategies["ワイドBOX (上位4頭)"] = {"type": "wide", "pairs": pairs}

        # 11. 3連複1頭軸
        if len(all_himos) >= 2:
            trios = set()
            for i in range(len(all_himos)):
                for j in range(i + 1, len(all_himos)):
                    trios.add(tuple(sorted([h1, all_himos[i], all_himos[j]])))
            strategies["3連複1頭軸 (◎−○▲☆△)"] = {"type": "sanrenfuku", "trios": trios}

        # 12. 3連複2頭軸
        if h2 and other_himos:
            trios = {tuple(sorted([h1, h2, p])) for p in other_himos if p not in [h1, h2]}
            strategies["3連複2頭軸 (◎○−▲☆△)"] = {"type": "sanrenfuku", "trios": trios}

        # 13. 3連複フォーメーション
        if h2 and h3:
            leg1 = [h1]
            leg2 = [h2, h3]
            leg3 = [h2, h3] + [p for p in all_himos if p not in [h2, h3]][:3]
            trios = set()
            for a in leg1:
                for b in leg2:
                    if a == b:
                        continue
                    for c in leg3:
                        if c != a and c != b:
                            trios.add(tuple(sorted([a, b, c])))
            strategies["3連複フォーメーション (1:◎/2:○▲/3:○▲☆△)"] = {"type": "sanrenfuku", "trios": trios}

        # 14. 3連複BOX
        if len(top5) >= 3:
            trios = set()
            for i in range(len(top5)):
                for j in range(i + 1, len(top5)):
                    for k in range(j + 1, len(top5)):
                        trios.add(tuple(sorted([top5[i], top5[j], top5[k]])))
            strategies["3連複BOX (上位5頭)"] = {"type": "sanrenfuku", "trios": trios}

        # 15. 3連単1着固定
        if h2 and h3:
            leg1 = [h1]
            leg2 = [h2, h3]
            leg3 = [h2, h3] + [p for p in all_himos if p not in [h2, h3]][:3]
            triplets = set()
            for a in leg1:
                for b in leg2:
                    if a == b:
                        continue
                    for c in leg3:
                        if c != a and c != b:
                            triplets.add((a, b, c))
            strategies["3連単1着固定 (1:◎/2:○▲/3:○▲☆△)"] = {"type": "sanrentan", "triplets": triplets}

        # 16. 3連単裏表フォーメーション
        if h2 and other_himos:
            triplets = set()
            for a in [h1, h2]:
                for b in [h1, h2]:
                    if a == b:
                        continue
                    for c in other_himos:
                        if c != a and c != b:
                            triplets.add((a, b, c))
            strategies["3連単裏表フォーメーション (1・2:◎○➔3:▲☆△)"] = {"type": "sanrentan", "triplets": triplets}

        return strategies

    def evaluate_strategy_returns(
        self,
        strategy_info: Dict[str, Any],
        actual_results: List[Dict[str, Any]],
        payouts_info: Dict[str, Any]
    ) -> Tuple[float, float, bool]:

        unit = 100.0
        st_type = strategy_info.get("type")

        result_map = {}
        top_ranks = []
        for r in actual_results:
            h_num = str(r.get("horse_num", "")).strip().zfill(2)
            try:
                rank = int(r.get("rank", 99))
            except (ValueError, TypeError):
                rank = 99
            result_map[h_num] = rank
            if rank < 99:
                top_ranks.append((rank, h_num))

        top_ranks.sort(key=lambda x: x[0])
        r1 = top_ranks[0][1] if len(top_ranks) >= 1 else ""
        r2 = top_ranks[1][1] if len(top_ranks) >= 2 else ""
        r3 = top_ranks[2][1] if len(top_ranks) >= 3 else ""

        if st_type == "single":
            horses = strategy_info.get("horses", [])
            bet_amt = unit * len(horses)
            ret_amt = 0.0
            hit = False
            for h in horses:
                if r1 and h == r1:
                    hit = True
                    tan_pay = payouts_info.get("単勝", {}).get("payouts", [])
                    if tan_pay:
                        ret_amt += self._parse_payout_amount(tan_pay[0])
            return bet_amt, ret_amt, hit

        elif st_type == "umaren":
            pairs = strategy_info.get("pairs", set())
            bet_amt = unit * len(pairs)
            ret_amt = 0.0
            hit = False
            if r1 and r2:
                act_pair = tuple(sorted([r1, r2]))
                if act_pair in pairs:
                    hit = True
                    uma_pay = payouts_info.get("馬連", {}).get("payouts", [])
                    if uma_pay:
                        ret_amt = self._parse_payout_amount(uma_pay[0])
            return bet_amt, ret_amt, hit

        elif st_type == "umatan":
            pairs = strategy_info.get("pairs", set())
            bet_amt = unit * len(pairs)
            ret_amt = 0.0
            hit = False
            if r1 and r2:
                act_pair = (r1, r2)
                if act_pair in pairs:
                    hit = True
                    umatan_pay = payouts_info.get("馬単", {}).get("payouts", [])
                    if umatan_pay:
                        ret_amt = self._parse_payout_amount(umatan_pay[0])
            return bet_amt, ret_amt, hit

        elif st_type == "wide":
            pairs = strategy_info.get("pairs", set())
            bet_amt = unit * len(pairs)
            ret_amt = 0.0
            hit = False
            wide_res = payouts_info.get("ワイド", {}).get("results", [])
            wide_pay = payouts_info.get("ワイド", {}).get("payouts", [])
            if len(wide_res) >= 2 and len(wide_pay) >= 1:
                for i in range(0, len(wide_res) - 1, 2):
                    w_pair = tuple(sorted([wide_res[i].zfill(2), wide_res[i + 1].zfill(2)]))
                    p_idx = i // 2
                    if w_pair in pairs:
                        hit = True
                        if p_idx < len(wide_pay):
                            ret_amt += self._parse_payout_amount(wide_pay[p_idx])
            return bet_amt, ret_amt, hit

        elif st_type == "sanrenfuku":
            trios = strategy_info.get("trios", set())
            bet_amt = unit * len(trios)
            ret_amt = 0.0
            hit = False
            if r1 and r2 and r3:
                act_trio = tuple(sorted([r1, r2, r3]))
                if act_trio in trios:
                    hit = True
                    san_pay = payouts_info.get("3連複", {}).get("payouts", [])
                    if san_pay:
                        ret_amt = self._parse_payout_amount(san_pay[0])
            return bet_amt, ret_amt, hit

        elif st_type == "sanrentan":
            triplets = strategy_info.get("triplets", set())
            bet_amt = unit * len(triplets)
            ret_amt = 0.0
            hit = False
            if r1 and r2 and r3:
                act_triplet = (r1, r2, r3)
                if act_triplet in triplets:
                    hit = True
                    santan_pay = payouts_info.get("3連単", {}).get("payouts", [])
                    if santan_pay:
                        ret_amt = self._parse_payout_amount(santan_pay[0])
            return bet_amt, ret_amt, hit

        return 0.0, 0.0, False

    def run_optimization_analysis(
        self,
        races_list: Optional[List[Dict[str, Any]]] = None,
        horse_master: Optional[Dict[str, Dict[str, Any]]] = None,
        use_multiprocessing: bool = True,
        max_workers: Optional[int] = None
    ) -> Dict[str, Any]:
        """条件別に最高回収率の券種パターンを抽出する (マルチプロセス対応版)"""
        engine_cfg = SimulationConfig(bet_type="tansho", top_n_selection=1, min_score_threshold=30.0)
        races = races_list if races_list is not None else self.load_all_races()

        if not races:
            return {"total_evaluated_races": 0, "matrix_data": {}}

        j_prof, t_prof = PersonnelTrendAnalyzer.extract_profiles_from_races(races)

        if horse_master is None:
            horse_master = {}

        matrix_data = {
            "by_venue": {},
            "by_course_attr": {},
            "by_race_class": {},
            "by_chaos_pattern": {},
            "by_venue_and_class": {},
            "by_venue_class_chaos": {},
            "by_venue_and_chaos": {},
            "by_class_and_chaos": {},
            "overall": {st: {"races": 0, "bets": 0, "bet_amount": 0.0, "return_amount": 0.0, "hits": 0} for st in self.STRATEGY_KEYS}
        }

        evaluated_races_count = 0
        workers = max_workers or min(os.cpu_count() or 4, 8)

        executed_parallel = False
        if use_multiprocessing and len(races) > 10 and workers > 1:
            try:
                results_dir_str = str(self.base_dir / "results")
                chunksize = max(1, len(races) // (workers * 4))

                with concurrent.futures.ProcessPoolExecutor(
                    max_workers=workers,
                    initializer=_init_optimizer_worker,
                    initargs=(horse_master, j_prof, t_prof, results_dir_str, races)
                ) as executor:
                    task_results = list(executor.map(_optimize_single_race_task, races, chunksize=chunksize))

                for res in task_results:
                    if not res:
                        continue
                    evaluated_races_count += 1
                    conds = res["conds"]
                    chaos_pattern = res["chaos_pattern"]
                    st_returns = res["st_returns"]

                    venue_key = conds["venue"]
                    course_key = f"{conds['venue']}・{conds['surface']}・{conds['dist_cat']}"
                    class_key = conds["race_class_cat"]
                    venue_class_key = f"{conds['venue']} × {conds['race_class_cat']}"
                    venue_class_chaos_key = f"{conds['venue']} × {conds['race_class_cat']} × {chaos_pattern}"
                    venue_chaos_key = f"{conds['venue']} × {chaos_pattern}"
                    class_chaos_key = f"{conds['race_class_cat']} × {chaos_pattern}"

                    def _init_group(group_dict, key):
                        if key not in group_dict:
                            group_dict[key] = {st: {"races": 0, "bets": 0, "bet_amount": 0.0, "return_amount": 0.0, "hits": 0} for st in self.STRATEGY_KEYS}

                    _init_group(matrix_data["by_venue"], venue_key)
                    _init_group(matrix_data["by_course_attr"], course_key)
                    _init_group(matrix_data["by_race_class"], class_key)
                    _init_group(matrix_data["by_chaos_pattern"], chaos_pattern)
                    _init_group(matrix_data["by_venue_and_class"], venue_class_key)
                    _init_group(matrix_data["by_venue_class_chaos"], venue_class_chaos_key)
                    _init_group(matrix_data["by_venue_and_chaos"], venue_chaos_key)
                    _init_group(matrix_data["by_class_and_chaos"], class_chaos_key)

                    for st_name, st_res in st_returns.items():
                        num_bets = st_res["num_bets"]
                        bet_amt = st_res["bet_amount"]
                        ret_amt = st_res["return_amount"]
                        hit = st_res["hit"]

                        for g_dict, g_key in [
                            (matrix_data["by_venue"], venue_key),
                            (matrix_data["by_course_attr"], course_key),
                            (matrix_data["by_race_class"], class_key),
                            (matrix_data["by_chaos_pattern"], chaos_pattern),
                            (matrix_data["by_venue_and_class"], venue_class_key),
                            (matrix_data["by_venue_class_chaos"], venue_class_chaos_key),
                            (matrix_data["by_venue_and_chaos"], venue_chaos_key),
                            (matrix_data["by_class_and_chaos"], class_chaos_key),
                            (matrix_data, "overall")
                        ]:
                            st_stat = g_dict[g_key][st_name]
                            st_stat["races"] += 1
                            st_stat["bets"] += num_bets
                            st_stat["bet_amount"] += bet_amt
                            st_stat["return_amount"] += ret_amt
                            if hit:
                                st_stat["hits"] += 1

                executed_parallel = True
            except Exception as e:
                logger.warning(f"マルチプロセス最適化処理中にエラー ({e})。シングルプロセスにフォールバックします。")
                evaluated_races_count = 0
                matrix_data = {
                    "by_venue": {},
                    "by_course_attr": {},
                    "by_race_class": {},
                    "by_chaos_pattern": {},
                    "by_venue_and_class": {},
                    "by_venue_class_chaos": {},
                    "by_venue_and_chaos": {},
                    "by_class_and_chaos": {},
                    "overall": {st: {"races": 0, "bets": 0, "bet_amount": 0.0, "return_amount": 0.0, "hits": 0} for st in self.STRATEGY_KEYS}
                }

        # シングルプロセス・順次処理 (フォールバック)
        if not executed_parallel:
            evaluator = RaceEvaluator(engine_cfg, jockey_profiles=j_prof, trainer_profiles=t_prof, empirical_races=races)

            for race in races:
                conds = self.classify_race_conditions(race)
                evaluated = evaluator.evaluate_race(race, horse_master)
                if not evaluated or not race.get("results"):
                    continue

                top_score = evaluated[0]["score"] if len(evaluated) >= 1 else 60.0
                second_score = evaluated[1]["score"] if len(evaluated) >= 2 else (top_score - 5.0)
                third_score = evaluated[2]["score"] if len(evaluated) >= 3 else (second_score - 3.0)
                fifth_score = evaluated[4]["score"] if len(evaluated) >= 5 else (top_score - 10.0)

                score_gap_1_2 = round(top_score - second_score, 1)
                score_gap_2_3 = round(second_score - third_score, 1)
                score_gap_1_5 = round(top_score - fifth_score, 1)

                if score_gap_1_2 >= 3.0 or (top_score >= 75.0 and score_gap_1_2 >= 2.0):
                    chaos_pattern = "1強型 (DOMINANT)"
                elif score_gap_1_2 <= 1.5 and score_gap_2_3 >= 1.5:
                    chaos_pattern = "2強型 (DUO_BATTLE)"
                elif score_gap_1_2 <= 2.0 and (score_gap_2_3 < 1.5 or score_gap_1_5 <= 5.0):
                    chaos_pattern = "大混戦型 (CHAOS_BOX)"
                else:
                    chaos_pattern = "標準型 (STANDARD)"

                for idx, h in enumerate(evaluated):
                    if idx == 0:
                        mark = "◎"
                    elif idx == 1:
                        mark = "○"
                    elif idx == 2:
                        mark = "▲"
                    elif 3 <= idx <= 5:
                        mark = "☆" if idx == 3 else "△"
                    else:
                        mark = "−"
                    h["mark"] = mark

                strategies = self.generate_strategies(evaluated)
                if not strategies:
                    continue

                evaluated_races_count += 1
                venue_key = conds["venue"]
                course_key = f"{conds['venue']}・{conds['surface']}・{conds['dist_cat']}"
                class_key = conds["race_class_cat"]
                venue_class_key = f"{conds['venue']} × {conds['race_class_cat']}"
                venue_class_chaos_key = f"{conds['venue']} × {conds['race_class_cat']} × {chaos_pattern}"
                venue_chaos_key = f"{conds['venue']} × {chaos_pattern}"
                class_chaos_key = f"{conds['race_class_cat']} × {chaos_pattern}"

                def _init_group(group_dict, key):
                    if key not in group_dict:
                        group_dict[key] = {st: {"races": 0, "bets": 0, "bet_amount": 0.0, "return_amount": 0.0, "hits": 0} for st in self.STRATEGY_KEYS}

                _init_group(matrix_data["by_venue"], venue_key)
                _init_group(matrix_data["by_course_attr"], course_key)
                _init_group(matrix_data["by_race_class"], class_key)
                _init_group(matrix_data["by_chaos_pattern"], chaos_pattern)
                _init_group(matrix_data["by_venue_and_class"], venue_class_key)
                _init_group(matrix_data["by_venue_class_chaos"], venue_class_chaos_key)
                _init_group(matrix_data["by_venue_and_chaos"], venue_chaos_key)
                _init_group(matrix_data["by_class_and_chaos"], class_chaos_key)

                payouts_info = race.get("payouts", {})
                actual_results = race.get("results", [])

                for st_name in self.STRATEGY_KEYS:
                    if st_name in strategies:
                        st_info = strategies[st_name]
                        bet_amt, ret_amt, hit = self.evaluate_strategy_returns(st_info, actual_results, payouts_info)
                        num_bets = int(bet_amt / 100.0)

                        for g_dict, g_key in [
                            (matrix_data["by_venue"], venue_key),
                            (matrix_data["by_course_attr"], course_key),
                            (matrix_data["by_race_class"], class_key),
                            (matrix_data["by_chaos_pattern"], chaos_pattern),
                            (matrix_data["by_venue_and_class"], venue_class_key),
                            (matrix_data["by_venue_class_chaos"], venue_class_chaos_key),
                            (matrix_data["by_venue_and_chaos"], venue_chaos_key),
                            (matrix_data["by_class_and_chaos"], class_chaos_key),
                            (matrix_data, "overall")
                        ]:
                            st_stat = g_dict[g_key][st_name]
                            st_stat["races"] += 1
                            st_stat["bets"] += num_bets
                            st_stat["bet_amount"] += bet_amt
                            st_stat["return_amount"] += ret_amt
                            if hit:
                                st_stat["hits"] += 1

        return {
            "total_evaluated_races": evaluated_races_count,
            "matrix_data": matrix_data
        }

    def format_matrix_report_markdown(self, analysis_result: Dict[str, Any]) -> str:
        tot_races = analysis_result.get("total_evaluated_races", 0)
        matrix = analysis_result.get("matrix_data", {})

        lines = [
            "# 📊 【全自動抽出】条件別・最適券種マトリクス分析レポート",
            "",
            "## 🎯 1. 概要・検証目的",
            f"対象過去評価レース総数: **{tot_races} 件** から、各条件（会場別・コース距離別・メイン/平場別・混戦度別）ごとに全16種類の券種・買い目戦略を実行し、**最高回収率（ROI %）を叩き出す最適券種マトリクス**を抽出した結果です。",
            "",
        ]

        def _format_stats_table(stats_dict: Dict[str, Dict[str, Any]], title: str) -> List[str]:
            sub_lines = [f"### {title}", ""]
            for group_name, strategies in stats_dict.items():
                if not isinstance(strategies, dict):
                    continue
                valid_sts = []
                for st_name, st in strategies.items():
                    r_cnt = st.get("races", 0)
                    b_amt = st.get("bet_amount", 0.0)
                    ret_amt = st.get("return_amount", 0.0)
                    roi = (ret_amt / b_amt * 100.0) if b_amt > 0 else 0.0
                    hit_rate = (st.get("hits", 0) / r_cnt * 100.0) if r_cnt > 0 else 0.0
                    avg_bets = (b_amt / (r_cnt * 100.0)) if r_cnt > 0 else 0.0
                    valid_sts.append({
                        "name": st_name,
                        "races": r_cnt,
                        "b_amt": b_amt,
                        "ret_amt": ret_amt,
                        "roi": roi,
                        "hit_rate": hit_rate,
                        "avg_bets": avg_bets
                    })

                if not valid_sts or valid_sts[0]["races"] == 0:
                    continue

                valid_sts.sort(key=lambda x: x["roi"], reverse=True)
                best_st = valid_sts[0]

                sub_lines.append(f"#### 🏆 【{group_name}】 （対象: {best_st['races']} レース）")
                sub_lines.append(f"- 🌟 **最高回収率券種**: **`{best_st['name']}`** ➔ 回収率: **`{best_st['roi']:.1f}%`** （的中率: `{best_st['hit_rate']:.1f}%` / 平均点数: `{best_st['avg_bets']:.1f}点`）")
                sub_lines.append("")
                sub_lines.append("| 順位 | 券種・買い目パターン | 平均点数 | 的中率 | 投資額 | 回収額 | 回収率 (ROI) | 評価 |")
                sub_lines.append("| :---: | :--- | :---: | :---: | :---: | :---: | :---: | :---: |")

                for rank, st in enumerate(valid_sts[:6], start=1):
                    eval_tag = "🟢 超優秀" if st["roi"] >= 100.0 else ("🟡 良好" if st["roi"] >= 85.0 else "⚪ 標準")
                    sub_lines.append(
                        f"| {rank} | **{st['name']}** | `{st['avg_bets']:.1f}点` | `{st['hit_rate']:.1f}%` | {st['b_amt']:,.0f}円 | {st['ret_amt']:,.0f}円 | **`{st['roi']:.1f}%`** | {eval_tag} |"
                    )
                sub_lines.append("")

            return sub_lines

        overall_stats = matrix.get("overall", {})
        if overall_stats:
            lines.extend(_format_stats_table({"全レース総合": overall_stats}, "🌐 2. 全レース総合 最適券種ランキング"))

        by_venue = matrix.get("by_venue", {})
        if by_venue:
            lines.extend(_format_stats_table(by_venue, "🏟️ 3. 会場（競馬場）別 最適券種マトリクス"))

        by_class = matrix.get("by_race_class", {})
        if by_class:
            lines.extend(_format_stats_table(by_class, "🏆 4. レース格別（メイン・後半 vs 平場） 最適券種比較"))

        by_chaos = matrix.get("by_chaos_pattern", {})
        if by_chaos:
            lines.extend(_format_stats_table(by_chaos, "⚡ 5. 混戦度（1強/2強/大混戦/標準）別 最適券種比較"))

        by_course = matrix.get("by_course_attr", {})
        if by_course:
            sorted_courses = dict(sorted(by_course.items(), key=lambda x: list(x[1].values())[0].get("races", 0), reverse=True)[:10])
            lines.extend(_format_stats_table(sorted_courses, "🏇 6. 主要コース属性（会場 × 芝・ダ × 距離）別 最適券種マトリクス"))

        lines.extend([
            "## 💡 7. note予想・実戦導入に向けたアクションガイド",
            "",
            "1. **高回収率券種への自動シフト**: 上記マトリクスで ROI 100% 超を記録している「会場 × レース格 × 券種」の組み合わせを `predictor.py` の自動選択ロジックへ組み込むことで、検証記事（`main.py --verify`）の収支を直接引き上げます。",
            "2. **メインレース(9-12R)での爆発力確保**: メインレースにおいては、単勝・ワイドの低配当買いを抑制し、馬単BOX/1着固定または3連複・3連単フォーメーションへ資金集中させる設定が極めて有効です。",
            "",
            "---",
            "*※本マトリクスは全蓄積レースデータを対象に、16種類の券種・買い目戦略のバックテストシミュレーションを実行・抽出したものです。*"
        ])

        return "\n".join(lines)

    def save_results(self, analysis_result: Dict[str, Any], json_path: str = "data/venue_ticket_matrix.json", md_path: str = "data/venue_ticket_matrix_report.md") -> Tuple[str, str]:
        j_p = Path(json_path)
        m_p = Path(md_path)

        j_p.parent.mkdir(parents=True, exist_ok=True)
        m_p.parent.mkdir(parents=True, exist_ok=True)

        with open(j_p, "w", encoding="utf-8") as fp:
            json.dump(analysis_result, fp, ensure_ascii=False, indent=2)

        md_content = self.format_matrix_report_markdown(analysis_result)
        with open(m_p, "w", encoding="utf-8") as fp:
            fp.write(md_content)

        return str(j_p), str(m_p)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    optimizer = VenueTicketOptimizer()
    print("Executing venue ticket optimization analysis (multiprocessing enabled)...")
    res = optimizer.run_optimization_analysis()
    j_file, m_file = optimizer.save_results(res)
    print(f"Analysis complete. Saved JSON to {j_file} and Markdown report to {m_file}.")
