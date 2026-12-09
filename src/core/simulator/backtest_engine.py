"""
src/core/simulator/backtest_engine.py
シミュレーション・過去検証・勝負度サマリー絞り込み検証エンジンモジュール (マルチプロセス並列化 ＆ 高速メモイゼーション対応版)
"""

import os
import re
import json
import pickle
import logging
import concurrent.futures
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple, Union

# NumPy / OpenBLAS のマルチスレッド干渉によるデッドロック防止設定
os.environ["OMP_NUM_THREADS"] = "1"
os.environ["OPENBLAS_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"
os.environ["VECLIB_MAXIMUM_THREADS"] = "1"
os.environ["NUMEXPR_NUM_THREADS"] = "1"

try:
    from .config import SimulationConfig
    from .bias_analyzer import PersonnelTrendAnalyzer, DailyBiasAnalyzer
    from .evaluator import RaceEvaluator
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
_worker_master: Optional[Dict[str, Dict[str, Any]]] = None
_worker_j_prof: Optional[Dict[str, Dict[str, Any]]] = None
_worker_t_prof: Optional[Dict[str, Dict[str, Any]]] = None
_worker_results_dir: Optional[str] = None
_worker_races: Optional[List[Dict[str, Any]]] = None


def _init_simulation_worker(
    master: Dict[str, Dict[str, Any]],
    j_prof: Dict[str, Dict[str, Any]],
    t_prof: Dict[str, Dict[str, Any]],
    results_dir_str: str,
    races: Optional[List[Dict[str, Any]]] = None
):
    global _worker_master, _worker_j_prof, _worker_t_prof, _worker_results_dir, _worker_races
    _worker_master = master
    _worker_j_prof = j_prof
    _worker_t_prof = t_prof
    _worker_results_dir = results_dir_str
    _worker_races = races
    if DailyBiasAnalyzer and hasattr(DailyBiasAnalyzer, "clear_cache"):
        DailyBiasAnalyzer.clear_cache()


def _simulate_single_race_task(args: Tuple[Dict[str, Any], Any]) -> Tuple[int, int, float, bool]:
    """
    1レース分のシミュレーションをワーカープロセスで独立実行する
    Returns: (is_race_evaluated (1 or 0), bets_count, total_returns, is_hit)
    """
    race, config = args

    evaluator = RaceEvaluator(
        config,
        jockey_profiles=_worker_j_prof,
        trainer_profiles=_worker_t_prof,
        empirical_races=_worker_races,
        results_dir=Path(_worker_results_dir) if _worker_results_dir else None
    )

    evaluated = evaluator.evaluate_race(race, _worker_master or {})
    if not evaluated:
        return (0, 0, 0.0, False)

    results = race.get("results", [])
    if not results:
        return (0, 0, 0.0, False)

    rank_map = {}
    payout_map = race.get("payouts", {})
    odds_map = {}

    for r in results:
        h_num = str(r.get("horse_num", "")).strip()
        rank_str = str(r.get("rank", "")).strip()
        if rank_str.isdigit():
            rank_map[h_num] = int(rank_str)
        try:
            odds_map[h_num] = float(r.get("odds", 0.0))
        except (ValueError, TypeError):
            odds_map[h_num] = 0.0

    top_score = evaluated[0]["score"] if evaluated else 60.0
    second_score = evaluated[1]["score"] if len(evaluated) >= 2 else (top_score - 5.0)
    third_score = evaluated[2]["score"] if len(evaluated) >= 3 else (second_score - 3.0)
    fifth_score = evaluated[4]["score"] if len(evaluated) >= 5 else (top_score - 10.0)

    axis_conf, _ = determine_axis_confidence_rank(top_score, second_score, third_score, fifth_score)

    if config.min_axis_confidence == "S" and axis_conf != "S":
        return (0, 0, 0.0, False)
    elif config.min_axis_confidence == "A" and axis_conf not in ["S", "A"]:
        return (0, 0, 0.0, False)

    selected = evaluated[: config.top_n_selection]
    valid_selected = [h for h in selected if h["score"] >= config.min_score_threshold]

    if not valid_selected:
        return (0, 0, 0.0, False)

    total_bets = 0
    total_returns = 0.0
    race_hit = False
    unit = config.bet_unit_amount

    if config.bet_type in ["tansho", "単勝"]:
        for h in valid_selected:
            h_num = str(h["horse_num"]).strip()
            h_odds = odds_map.get(h_num, 0.0)
            if config.min_odds <= h_odds <= config.max_odds:
                total_bets += 1
                if rank_map.get(h_num) == 1:
                    race_hit = True
                    tan_pay = payout_map.get("単勝", {}).get("payouts", [])
                    if tan_pay:
                        try:
                            pay_val = float(re.sub(r"[^\d]", "", str(tan_pay[0])))
                            total_returns += pay_val
                        except Exception:
                            total_returns += unit * h_odds
                    else:
                        total_returns += unit * h_odds

    elif config.bet_type in ["fukusho", "複勝"]:
        for h in valid_selected:
            h_num = str(h["horse_num"]).strip()
            h_odds = odds_map.get(h_num, 0.0)
            if config.min_odds <= h_odds <= config.max_odds:
                total_bets += 1
                if rank_map.get(h_num, 99) <= 3:
                    race_hit = True
                    fuku_pay = payout_map.get("複勝", {}).get("payouts", [])
                    fuku_res = payout_map.get("複勝", {}).get("results", [])
                    if fuku_pay and fuku_res and h_num in fuku_res:
                        try:
                            idx = fuku_res.index(h_num)
                            pay_val = float(re.sub(r"[^\d]", "", str(fuku_pay[idx])))
                            total_returns += pay_val
                        except Exception:
                            total_returns += unit * max(1.1, h_odds * 0.3)
                    else:
                        total_returns += unit * max(1.1, h_odds * 0.3)

    return (1, total_bets, total_returns, race_hit)


class SimulationEngine:
    """過去レース結果データを用いたバックテスト・回収率検証エンジン (マルチプロセス＆キャッシュ対応)"""

    def __init__(self, results_dir: str = "data/results", horses_dir: str = "data/horses"):
        self.results_dir = Path(results_dir)
        self.horses_dir = Path(horses_dir)

    def load_horse_master(self, force_reload: bool = False) -> Dict[str, Dict[str, Any]]:
        if not self.horses_dir.exists():
            return {}

        cache_dir = self.horses_dir.parent / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / "horse_master_cache.pkl"

        if not force_reload and cache_file.exists():
            try:
                with open(cache_file, "rb") as fp:
                    master_data = pickle.load(fp)
                    if isinstance(master_data, dict) and len(master_data) > 0:
                        return master_data
            except Exception as e:
                logger.warning(f"キャッシュ読込失敗 ({e})。再生成します。")

        master_data = {}
        json_files = list(self.horses_dir.glob("**/*.json"))
        for f in json_files:
            try:
                with open(f, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                    h_id = str(data.get("horse_id", "")).strip()
                    clean_id = re.sub(r"\D", "", h_id)
                    h_name = str(data.get("horse_name", "")).strip()

                    if h_id:
                        master_data[h_id] = data
                    if clean_id:
                        master_data[clean_id] = data
                    if h_name:
                        master_data[h_name] = data
            except Exception:
                continue

        if master_data:
            try:
                with open(cache_file, "wb") as fp:
                    pickle.dump(master_data, fp)
            except Exception:
                pass

        return master_data

    def load_all_races(self) -> List[Dict[str, Any]]:
        if not self.results_dir.exists():
            return []

        races = []
        for f in self.results_dir.glob("**/*.json"):
            try:
                with open(f, "r", encoding="utf-8") as fp:
                    data = json.load(fp)
                    if isinstance(data, dict) and "results" in data:
                        races.append(data)
            except Exception:
                continue
        return races

    def run_simulation(
        self,
        config: SimulationConfig,
        races_list: Optional[List[Dict[str, Any]]] = None,
        horse_master: Optional[Dict[str, Dict[str, Any]]] = None,
        use_multiprocessing: bool = True,
        max_workers: Optional[int] = None
    ) -> Dict[str, Any]:
        """
        過去レース全件に対してシミュレーションを実行する (マルチプロセス並列処理対応)
        """
        races = races_list if races_list is not None else self.load_all_races()
        master = horse_master if horse_master is not None else self.load_horse_master()

        if not races:
            return {"total_races": 0, "total_bets": 0, "total_return": 0.0, "recovery_rate": 0.0, "hit_rate": 0.0}

        j_prof, t_prof = PersonnelTrendAnalyzer.extract_profiles_from_races(races)

        total_races = 0
        total_bets = 0
        total_returns = 0.0
        hit_races = 0
        unit = config.bet_unit_amount

        workers = max_workers or min(os.cpu_count() or 4, 8)

        # 🌟 マルチプロセス並列実行分岐
        executed_parallel = False
        if use_multiprocessing and len(races) > 10 and workers > 1:
            try:
                results_dir_str = str(self.results_dir)
                task_args = [(r, config) for r in races]
                chunksize = max(1, len(races) // (workers * 4))

                with concurrent.futures.ProcessPoolExecutor(
                    max_workers=workers,
                    initializer=_init_simulation_worker,
                    initargs=(master, j_prof, t_prof, results_dir_str, races)
                ) as executor:
                    res_list = list(executor.map(_simulate_single_race_task, task_args, chunksize=chunksize))

                for r_eval, r_bets, r_ret, r_hit in res_list:
                    total_races += r_eval
                    total_bets += r_bets
                    total_returns += r_ret
                    if r_hit:
                        hit_races += 1

                executed_parallel = True
            except Exception as e:
                logger.warning(f"マルチプロセス処理中にエラー ({e})。シングルプロセスにフォールバックします。")
                total_races = 0
                total_bets = 0
                total_returns = 0.0
                hit_races = 0

        # シングルプロセス・順次処理 (フォールバック)
        if not executed_parallel:
            evaluator = RaceEvaluator(
                config,
                jockey_profiles=j_prof,
                trainer_profiles=t_prof,
                empirical_races=races,
                results_dir=self.results_dir
            )
            for race in races:
                evaluated = evaluator.evaluate_race(race, master)
                if not evaluated:
                    continue

                results = race.get("results", [])
                if not results:
                    continue

                rank_map = {}
                payout_map = race.get("payouts", {})
                odds_map = {}

                for r in results:
                    h_num = str(r.get("horse_num", "")).strip()
                    rank_str = str(r.get("rank", "")).strip()
                    if rank_str.isdigit():
                        rank_map[h_num] = int(rank_str)
                    try:
                        odds_map[h_num] = float(r.get("odds", 0.0))
                    except (ValueError, TypeError):
                        odds_map[h_num] = 0.0

                top_score = evaluated[0]["score"] if evaluated else 60.0
                second_score = evaluated[1]["score"] if len(evaluated) >= 2 else (top_score - 5.0)
                third_score = evaluated[2]["score"] if len(evaluated) >= 3 else (second_score - 3.0)
                fifth_score = evaluated[4]["score"] if len(evaluated) >= 5 else (top_score - 10.0)

                axis_conf, _ = determine_axis_confidence_rank(top_score, second_score, third_score, fifth_score)

                if config.min_axis_confidence == "S" and axis_conf != "S":
                    continue
                elif config.min_axis_confidence == "A" and axis_conf not in ["S", "A"]:
                    continue

                selected = evaluated[: config.top_n_selection]
                valid_selected = [h for h in selected if h["score"] >= config.min_score_threshold]

                if not valid_selected:
                    continue

                total_races += 1
                race_hit = False

                if config.bet_type in ["tansho", "単勝"]:
                    for h in valid_selected:
                        h_num = str(h["horse_num"]).strip()
                        h_odds = odds_map.get(h_num, 0.0)
                        if config.min_odds <= h_odds <= config.max_odds:
                            total_bets += 1
                            if rank_map.get(h_num) == 1:
                                race_hit = True
                                tan_pay = payout_map.get("単勝", {}).get("payouts", [])
                                if tan_pay:
                                    try:
                                        pay_val = float(re.sub(r"[^\d]", "", str(tan_pay[0])))
                                        total_returns += pay_val
                                    except Exception:
                                        total_returns += unit * h_odds
                                else:
                                    total_returns += unit * h_odds

                elif config.bet_type in ["fukusho", "複勝"]:
                    for h in valid_selected:
                        h_num = str(h["horse_num"]).strip()
                        h_odds = odds_map.get(h_num, 0.0)
                        if config.min_odds <= h_odds <= config.max_odds:
                            total_bets += 1
                            if rank_map.get(h_num, 99) <= 3:
                                race_hit = True
                                fuku_pay = payout_map.get("複勝", {}).get("payouts", [])
                                fuku_res = payout_map.get("複勝", {}).get("results", [])
                                if fuku_pay and fuku_res and h_num in fuku_res:
                                    try:
                                        idx = fuku_res.index(h_num)
                                        pay_val = float(re.sub(r"[^\d]", "", str(fuku_pay[idx])))
                                        total_returns += pay_val
                                    except Exception:
                                        total_returns += unit * max(1.1, h_odds * 0.3)
                                else:
                                    total_returns += unit * max(1.1, h_odds * 0.3)

                if race_hit:
                    hit_races += 1

        total_bet_amount = total_bets * unit
        recovery_rate = (total_returns / total_bet_amount * 100.0) if total_bet_amount > 0 else 0.0
        hit_rate = (hit_races / total_races * 100.0) if total_races > 0 else 0.0

        return {
            "total_races": total_races,
            "total_bets": total_bets,
            "total_bet_amount": total_bet_amount,
            "total_return": total_returns,
            "recovery_rate": round(recovery_rate, 2),
            "hit_rate": round(hit_rate, 2),
        }

    def run_filtered_comparison_backtest(
        self,
        races_list: Optional[List[Dict[str, Any]]] = None,
        use_multiprocessing: bool = True,
        max_workers: Optional[int] = None
    ) -> Dict[str, Any]:
        """オッズ・勝負度サマリーの比較バックテストを実行する (マルチプロセス設定引き継ぎ)"""
        races = races_list if races_list is not None else self.load_all_races()

        base_config = SimulationConfig(bet_type="tansho", top_n_selection=1, min_score_threshold=30.0)

        configs = {
            "ALL_NO_FILTER": SimulationConfig(
                min_score_threshold=base_config.min_score_threshold, min_odds=1.0, max_odds=999.0, min_axis_confidence="ALL"
            ),
            "CONFIDENCE_A_PLUS": SimulationConfig(
                min_score_threshold=base_config.min_score_threshold, min_odds=1.0, max_odds=999.0, min_axis_confidence="A"
            ),
            "CONFIDENCE_S_ONLY": SimulationConfig(
                min_score_threshold=base_config.min_score_threshold, min_odds=1.0, max_odds=999.0, min_axis_confidence="S"
            ),
            "ODDS_2.5_15.0_FILTER": SimulationConfig(
                min_score_threshold=base_config.min_score_threshold, min_odds=2.5, max_odds=15.0, min_axis_confidence="ALL"
            ),
            "ODDS_FILTER_AND_CONF_A": SimulationConfig(
                min_score_threshold=base_config.min_score_threshold, min_odds=2.5, max_odds=15.0, min_axis_confidence="A"
            ),
            "ODDS_FILTER_AND_CONF_S": SimulationConfig(
                min_score_threshold=base_config.min_score_threshold, min_odds=2.0, max_odds=10.0, min_axis_confidence="S"
            ),
        }

        comparison_results = {}
        for label, cfg in configs.items():
            comparison_results[label] = self.run_simulation(
                cfg,
                races_list=races,
                use_multiprocessing=use_multiprocessing,
                max_workers=max_workers
            )

        return comparison_results

    def format_filtered_simulation_markdown(self, comparison_results: Dict[str, Any]) -> str:
        all_res = comparison_results.get("ALL_NO_FILTER", {})
        tot_eval = all_res.get("total_races", 0)

        lines = [
            "# 📊 【絞り込みバックテスト検証レポート】オッズフィルター ＆ 勝負度サマリー比較",
            "",
            "## 🎯 1. 概要・検証目的",
            f"対象過去評価レース総数: **{tot_eval} 件** から、「勝負度サマリー (軸信頼度ランク)」および「オッズフィルター (過剰人気排除・妙味狙い)」による回収率改善効果を検証した結果です。",
            "",
            "## 📈 2. 絞り込み条件別 回収率・的中率・損益比較",
            "",
            "| 検証条件パラメータ | 対象購入数 | 的中率 | 投資額 | 回収額 | 損益 | 回収率 (ROI) |",
            "| :--- | :---: | :---: | :---: | :---: | :---: | :---: |"
        ]

        labels_map = {
            "ALL_NO_FILTER": "① フィルタなし (全対象馬・全オッズ)",
            "CONFIDENCE_A_PLUS": "② 軸信頼度 Aランク以上限定 (S/A)",
            "CONFIDENCE_S_ONLY": "③ 軸信頼度 Sランク鉄板のみ",
            "ODDS_2.5_15.0_FILTER": "④ オッズ 2.5〜15.0倍 限定",
            "ODDS_FILTER_AND_CONF_A": "⑤ オッズ 2.5〜15.0倍 ✕ 信頼度A以上",
            "ODDS_FILTER_AND_CONF_S": "⑥ オッズ 2.0〜10.0倍 ✕ 信頼度S鉄板",
        }

        for key, name in labels_map.items():
            res = comparison_results.get(key, {})
            bets = res.get("total_bets", 0)
            hit_r = res.get("hit_rate", 0.0)
            bet_amt = res.get("total_bet_amount", 0.0)
            ret_amt = res.get("total_return", 0.0)
            rec_r = res.get("recovery_rate", 0.0)
            diff = ret_amt - bet_amt
            diff_str = f"{'＋' if diff >= 0 else ''}{diff:,.0f}円"

            lines.append(
                f"| **{name}** | {bets} 件 | `{hit_r:.1f}%` | {bet_amt:,.0f}円 | {ret_amt:,.0f}円 | `{diff_str}` | **`{rec_r:.1f}%`** |"
            )

        lines.extend([
            "",
            "## 💡 3. 検証分析サマリー・運用インサイト",
            "",
            "- **全レース基本水準**: フィルタなし時の基準回収率は **`" + f"{all_res.get('recovery_rate', 0.0):.1f}" + "%`** です。",
            "- **軸信頼度の絞り込み効果**: S/Aランク軸馬に限定することで、無駄な混戦レースの見送りと的中率・回収率の向上が期待できます。",
            "- **オッズフィルター効果**: 低配当（2.5倍未満）の過剰人気排除により、オッズ妙味のあるゾーンへの投資集中が可能です。",
            "",
            "---",
            "*※本レポートは全蓄積レースデータを対象に、様々なフィルター条件でのバックテストシミュレーションを実行・比較したものです。*"
        ])

        return "\n".join(lines)
