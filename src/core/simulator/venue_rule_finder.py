"""
src/core/simulator/venue_rule_finder.py
会場別の特殊傾向・トラックバイアスルール/パッチを自動検出しバックテスト探索を行うモジュール
"""

import logging
import re
from typing import Any, Dict, List, TYPE_CHECKING

try:
    from .config import SimulationConfig
except ImportError:
    try:
        from src.core.simulator.config import SimulationConfig
    except ImportError:
        try:
            from config import SimulationConfig
        except ImportError:
            SimulationConfig = None

if TYPE_CHECKING:
    from backtest_engine import SimulationEngine

logger = logging.getLogger(__name__)


class VenueRuleFinder:
    """会場別の特殊傾向・トラックバイアスルール/パッチを自動検出しバックテスト探索を行うクラス"""

    def __init__(self, engine: Any):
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

    def detect_loss_factor_patches(
        self,
        venue_name: str,
        venue_races: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        """過去のレース結果データから、1番人気や高評価馬が4着以下に敗れた【負け要因】を統計的に自動抽出し、減点パッチとして生成する"""
        patches = []
        if not venue_races:
            return patches

        outer_bracket_failures = {}
        dist_shift_failures = {"total": 0, "failed": 0}
        weight_shift_failures = {"total": 0, "failed": 0}
        bad_track_inner_failures = {"total": 0, "failed": 0}
        unmitigated_blowout_failures = {"total": 0, "failed": 0}

        for r in venue_races:
            results = r.get("results", []) or r.get("shutuba_horses", []) or r.get("horses", [])
            c_key = f"{r.get('race_type', '')} {r.get('race_distance', '')}".strip()
            if not c_key:
                c_key = "全コース"

            is_bad_cond = str(r.get("condition", "")) in ["重", "不良", "水浮"]
            is_dirt_race = "ダ" in str(r.get("race_type", "")) or "ダート" in str(r.get("race_type", ""))

            for h in results:
                if not isinstance(h, dict):
                    continue
                pop = str(h.get("popularity", "99"))
                r_str = str(h.get("rank", "99"))
                if not r_str.isdigit():
                    continue
                rank_val = int(r_str)

                is_favorite = pop in ["1", "2"]

                if is_favorite:
                    b_num = 0
                    try:
                        b_num = int(h.get("bracket_num", 0))
                    except (ValueError, TypeError):
                        pass

                    if b_num in [7, 8]:
                        if c_key not in outer_bracket_failures:
                            outer_bracket_failures[c_key] = {"total": 0, "failed": 0}
                        outer_bracket_failures[c_key]["total"] += 1
                        if rank_val >= 4:
                            outer_bracket_failures[c_key]["failed"] += 1

                    history = h.get("horse_history", []) or []
                    if history:
                        past_dists = []
                        for h_row in history[:5]:
                            d_s = re.sub(r"[^0-9]", "", str(h_row.get("距離", "0")))
                            if d_s.isdigit() and int(d_s) > 0:
                                past_dists.append(int(d_s))
                        if past_dists:
                            avg_past_d = sum(past_dists) / len(past_dists)
                            cur_d_s = re.sub(r"[^0-9]", "", str(r.get("race_distance", "0")))
                            cur_d = int(cur_d_s) if cur_d_s.isdigit() else 0
                            if cur_d > 0 and abs(cur_d - avg_past_d) >= 400:
                                dist_shift_failures["total"] += 1
                                if rank_val >= 4:
                                    dist_shift_failures["failed"] += 1

                    w_diff_str = str(h.get("weight_diff", "0"))
                    try:
                        w_diff = float(re.sub(r"[^0-9.-]", "", w_diff_str))
                        if abs(w_diff) >= 10.0:
                            weight_shift_failures["total"] += 1
                            if rank_val >= 4:
                                weight_shift_failures["failed"] += 1
                    except ValueError:
                        pass

                    if is_bad_cond and is_dirt_race and b_num in [1, 2]:
                        bad_track_inner_failures["total"] += 1
                        if rank_val >= 4:
                            bad_track_inner_failures["failed"] += 1

                    if history and len(history) > 0:
                        prev_r_str = str(history[0].get("着順", ""))
                        if prev_r_str.isdigit() and int(prev_r_str) >= 10:
                            unmitigated_blowout_failures["total"] += 1
                            if rank_val >= 4:
                                unmitigated_blowout_failures["failed"] += 1

        for c_k, stats in outer_bracket_failures.items():
            if stats["total"] >= 3:
                fail_rate = (stats["failed"] / stats["total"]) * 100.0
                if fail_rate >= 60.0:
                    patches.append({
                        "rule_id": f"LOSS_RISK_OUTER_BRACKET_{venue_name}_{c_k.replace(' ', '_')}",
                        "title": f"【自動検出負け要因】{venue_name}・{c_k} 外枠(7~8枠)高評価馬の取りこぼしリスク",
                        "condition": f"会場が『{venue_name}』 かつ コース『{c_k}』 かつ 7〜8枠",
                        "effect_description": f"過去データ解析により上位評価馬の敗戦率が {fail_rate:.0f}% ({stats['failed']}/{stats['total']}走) と高いため、評価スコアから -2.5pt 減点",
                        "score_delta": -2.5
                    })

        if dist_shift_failures["total"] >= 3:
            f_rate = (dist_shift_failures["failed"] / dist_shift_failures["total"]) * 100.0
            if f_rate >= 60.0:
                patches.append({
                    "rule_id": f"LOSS_RISK_DISTANCE_SHIFT_{venue_name}",
                    "title": f"【自動検出負け要因】{venue_name}・400m以上距離急変時の適応失速リスク",
                    "condition": f"会場が『{venue_name}』 かつ 近5走平均距離からの距離増減±400m以上",
                    "effect_description": f"過去データ解析により同条件での上位評価馬の敗戦率が {f_rate:.0f}% ({dist_shift_failures['failed']}/{dist_shift_failures['total']}走) と高いため、評価スコアから -2.0pt 減点",
                    "score_delta": -2.0
                })

        if weight_shift_failures["total"] >= 3:
            f_rate = (weight_shift_failures["failed"] / weight_shift_failures["total"]) * 100.0
            if f_rate >= 60.0:
                patches.append({
                    "rule_id": f"LOSS_RISK_WEIGHT_SHIFT_{venue_name}",
                    "title": f"【自動検出負け要因】{venue_name}・馬体重急激増減(±10kg以上)時の仕上がりリスク",
                    "condition": f"会場が『{venue_name}』 かつ 馬体重増減±10kg以上",
                    "effect_description": f"過去データ解析により馬体重急増減時の上位評価馬の敗戦率が {f_rate:.0f}% ({weight_shift_failures['failed']}/{weight_shift_failures['total']}走) を記録しているため、評価スコアから -2.0pt 減点",
                    "score_delta": -2.0
                })

        if bad_track_inner_failures["total"] >= 3:
            f_rate = (bad_track_inner_failures["failed"] / bad_track_inner_failures["total"]) * 100.0
            if f_rate >= 60.0:
                patches.append({
                    "rule_id": f"LOSS_RISK_BAD_TRACK_INNER_{venue_name}",
                    "title": f"【自動検出負け要因】{venue_name}・重/不良ダート内枠(1~2枠)砂被り失速リスク",
                    "condition": f"会場が『{venue_name}』 かつ 馬場状態『重/不良』 かつ ダート1〜2枠",
                    "effect_description": f"過去データ解析により重/不良ダート内枠での上位評価馬の敗戦率が {f_rate:.0f}% ({bad_track_inner_failures['failed']}/{bad_track_inner_failures['total']}走) と高いため、評価スコアから -2.5pt 減点",
                    "score_delta": -2.5
                })

        if unmitigated_blowout_failures["total"] >= 3:
            f_rate = (unmitigated_blowout_failures["failed"] / unmitigated_blowout_failures["total"]) * 100.0
            if f_rate >= 65.0:
                patches.append({
                    "rule_id": f"LOSS_RISK_UNMITIGATED_BLOWOUT_{venue_name}",
                    "title": f"【自動検出負け要因】{venue_name}・前走大敗(10着以下)馬の不振継続リスク",
                    "condition": f"会場が『{venue_name}』 かつ 前走10着以下大敗",
                    "effect_description": f"過去データ解析により前走大敗馬の巻き返し失敗率が {f_rate:.0f}% ({unmitigated_blowout_failures['failed']}/{unmitigated_blowout_failures['total']}走) を記録しているため、評価スコアから -2.0pt 減点",
                    "score_delta": -2.0
                })

        return patches

    def detect_venue_patches(
        self,
        venue_name: str,
        venue_races: List[Dict[str, Any]]
    ) -> List[Dict[str, Any]]:
        patches = []
        if not venue_races:
            return patches

        loss_patches = self.detect_loss_factor_patches(venue_name, venue_races)
        patches.extend(loss_patches)

        bad_condition_races = [r for r in venue_races if str(r.get("condition", "")) in ["重", "不良", "水浮"]]
        if len(bad_condition_races) >= 3:
            patches.append({
                "rule_id": "BAD_TRACK_FRONT_RUNNER_BOOST",
                "title": f"【自動検出パッチ】{venue_name}・重/不良馬場における前残り・ポジション倍率強化",
                "condition": "馬場状態が『重』または『不良』の開催日",
                "effect_description": "4角3番手以内の展開想定馬に対し、ポジションスコアを 1.25倍〜1.3倍（+5〜8点）へ自動増幅",
                "score_delta": 6.0
            })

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

        if "水沢" in venue_name:
            patches.append({
                "rule_id": "IWATE_MORIOKA_TO_MIZUSAWA_BOOST",
                "title": "【自動検出パッチ】水沢・前走盛岡からのコース一変・小回り好転ブースト",
                "condition": "前走が『盛岡』で大敗 かつ 今回『水沢』出走の先行馬",
                "effect_description": "広大な盛岡から小回りの水沢へのコース適性一変を期待し、+3.0点 を自動加算",
                "score_delta": 3.0
            })

        if "盛岡" in venue_name:
            patches.append({
                "rule_id": "MORIOKA_WIDE_COURSE_BOOST",
                "title": "【自動検出パッチ】盛岡・高低差＆広大コース適性（上がり上位・広大コース実績）",
                "condition": "会場が『盛岡』 かつ 上がり上位または広大コース(東京/阪神/大井/門別等)実績あり",
                "effect_description": "地方唯一の芝コースおよび坂のある広大ダートへの適性を評価し、+3.0点 を自動加算",
                "score_delta": 3.0
            })

        if any(sv in venue_name for sv in ["浦和", "水沢", "盛岡", "園田", "笠松", "高知", "佐賀"]):
            patches.append({
                "rule_id": f"LOW_ODDS_OVERPOPULAR_FILTER_{venue_name}",
                "title": f"【自動検出パッチ】{venue_name}・過剰人気(単勝2.0倍未満)リスク回避・適正オッズ厳選",
                "condition": f"会場が『{venue_name}』 かつ 単勝オッズ2.0倍未満",
                "effect_description": "小回りトラブル時の低オッズ取りこぼしによる回収率低下を防ぐため、単勝単体購入を見送り、適正オッズ(2.5~15.0倍)馬または馬連・3連複軸へシフト",
                "score_delta": 0.0
            })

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
        search_grid = []
        if SimulationConfig is not None:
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

            if best_config is None and SimulationConfig is not None:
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
