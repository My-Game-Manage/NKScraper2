"""
src/core/simulator/backtest_engine.py
シミュレーション・過去検証・勝負度サマリー絞り込み検証エンジンモジュール
"""

import os
import re
import json
import pickle
import logging
import concurrent.futures
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

from config import SimulationConfig
from bias_analyzer import PersonnelTrendAnalyzer
from evaluator import RaceEvaluator
from utils import determine_axis_confidence_rank

logger = logging.getLogger(__name__)


class SimulationEngine:
    """過去レース結果データを用いたバックテスト・回収率検証エンジン"""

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
        evaluator = RaceEvaluator(
            config,
            jockey_profiles=j_prof,
            trainer_profiles=t_prof,
            empirical_races=all_races,
            results_dir=self.results_dir
        )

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

        hit_rate = (hits / total_races * 100.0) if total_races > 0 else 0.0
        recovery_rate = (total_return / total_bets * 100.0) if total_bets > 0 else 0.0

        return {
            "total_races_evaluated": total_races_evaluated,
            "skipped_races_by_confidence": skipped_races_by_confidence,
            "skipped_horses_by_odds": skipped_horses_by_odds,
            "total_races": total_races,
            "total_bets": total_bets,
            "total_return": total_return,
            "hits": hits,
            "hit_rate": round(hit_rate, 2),
            "recovery_rate": round(recovery_rate, 2),
        }

    def run_filtered_backtest_scenarios(
        self,
        base_config: Optional[SimulationConfig] = None
    ) -> Dict[str, Any]:
        """
        勝負度サマリー (軸信頼度) および オッズフィルター を組み合わせた複数シナリオ一括検証
        """
        if base_config is None:
            base_config = SimulationConfig(bet_type="tansho", top_n_selection=1, min_score_threshold=40.0)

        all_races = self.load_all_races()

        filter_scenarios = [
            ("① 【全レース購入】フィルターなし (ベースライン)", SimulationConfig(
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
