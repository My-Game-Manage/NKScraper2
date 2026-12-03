"""
src/core/simulator/evaluator.py
100点満点総合スコアリング評価エンジンおよび会場別ルール/パッチ自動検出モジュール
"""

import json
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple, TYPE_CHECKING

from .config import SimulationConfig
from .utils import normalize_horse_history, filter_past_history, seconds_to_time, time_to_seconds
from .time_index_engine import TimeIndexEngine
from .bias_analyzer import DailyBiasAnalyzer
from .rating_engine import RatingEngine

try:
    from src.core.pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
except ImportError:
    try:
        from pace_analyzer import NkPaceSimulator, format_pace_simulation_markdown
    except ImportError:
        NkPaceSimulator = None
        format_pace_simulation_markdown = None

if TYPE_CHECKING:
    from backtest_engine import SimulationEngine

logger = logging.getLogger(__name__)


class RaceEvaluator:
    """出走馬の各種実績・能力・陣営・枠順・バイアス等を統合し100点満点スコアリングを実施する評価クラス"""

    DEFAULT_S_JOCKEYS = [
        "ルメール", "C.デムーロ", "モレイラ", "川田", "川田将雅", "笹川", "笹川翼",
        "岡部誠", "吉原寛人", "吉原", "吉村智洋", "矢野", "矢野貴之", "御神本", "御神本訓"
    ]
    DEFAULT_A_JOCKEYS = [
        "坂井瑠星", "坂井", "松山弘平", "松山", "武豊", "バルザローナ", "戸崎", "戸崎圭太",
        "横山武", "横山武史", "本田", "本田正重", "野畑", "野畑凌", "張田昂", "和田譲",
        "和田譲治", "今井貴大", "下原理", "藤原幹生", "赤岡修次", "宮川実"
    ]
    DEFAULT_TOP_STABLES = [
        "友道", "須貝", "中内田", "矢作", "池江", "杉山晴", "木村", "手塚", "国枝",
        "藤田", "小野", "新子", "角川", "荒山", "荒山勝徳", "小久保", "小久保智",
        "藤田輝", "藤田輝信", "坂井英", "坂井英光", "渡辺和", "田中淳"
    ]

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

        self.s_jockey_ids: Set[str] = set()
        self.a_jockey_ids: Set[str] = set()
        self.top_stable_ids: Set[str] = set()

        self.shinba_jockeys = set(self.DEFAULT_SHINBA_JOCKEYS)
        self.shinba_stables = set(self.DEFAULT_SHINBA_STABLES)
        self.graded_jockeys = set(self.DEFAULT_GRADED_JOCKEYS)
        self.graded_stables = set(self.DEFAULT_GRADED_STABLES)
        self.bad_condition_jockeys = set(self.DEFAULT_BAD_CONDITION_JOCKEYS)
        self.bad_condition_stables = set(self.DEFAULT_BAD_CONDITION_STABLES)

        # 動的マスタ (personnel_master.json) の自動読込・統合
        master_paths = [
            self.results_dir.parent / "analysis" / "personnel_master.json",
            Path("data/analysis/personnel_master.json"),
            Path("data_test/analysis/personnel_master.json")
        ]

        for m_path in master_paths:
            if m_path.exists():
                try:
                    with open(m_path, "r", encoding="utf-8") as f:
                        m_data = json.load(f)
                        for jid, jinfo in m_data.get("jockeys", {}).items():
                            r_lvl = jinfo.get("rank_level", "")
                            jname = jinfo.get("name", "")
                            clean_jid = re.sub(r"\D", "", str(jid))
                            if r_lvl == "S":
                                self.s_jockey_ids.add(str(jid))
                                if clean_jid:
                                    self.s_jockey_ids.add(clean_jid)
                                if jname:
                                    self.s_jockeys.add(jname)
                            elif r_lvl == "A":
                                self.a_jockey_ids.add(str(jid))
                                if clean_jid:
                                    self.a_jockey_ids.add(clean_jid)
                                if jname:
                                    self.a_jockeys.add(jname)

                        for sid, sinfo in m_data.get("stables", {}).items():
                            clean_sid = re.sub(r"\D", "", str(sid))
                            sname = sinfo.get("name", "")
                            if sinfo.get("is_top_stable", False):
                                self.top_stable_ids.add(str(sid))
                                if clean_sid:
                                    self.top_stable_ids.add(clean_sid)
                                if sname:
                                    self.top_stables.add(sname)
                    break
                except Exception as e:
                    logger.warning(f"personnel_master.json 読み込みエラー ({m_path}): {e}")

        if self.jockey_profiles:
            for j_key, prof in self.jockey_profiles.items():
                rides = prof.get("rides", 0)
                rate = prof.get("fukusho_rate", 0.0)
                clean_k = re.sub(r"\D", "", str(j_key))
                if rides >= 3:
                    if rate >= 35.0:
                        self.s_jockeys.add(str(j_key))
                        if clean_k:
                            self.s_jockey_ids.add(clean_k)
                    elif rate >= 22.0:
                        self.a_jockeys.add(str(j_key))
                        if clean_k:
                            self.a_jockey_ids.add(clean_k)

        if self.trainer_profiles:
            for t_key, prof in self.trainer_profiles.items():
                runs = prof.get("runs", 0)
                rate = prof.get("fukusho_rate", 0.0)
                clean_k = re.sub(r"\D", "", str(t_key))
                if runs >= 3 and rate >= 28.0:
                    self.top_stables.add(str(t_key))
                    if clean_k:
                        self.top_stable_ids.add(clean_k)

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
        target_type_norm = "芝" if is_turf else ("ダート" if is_dirt else ("芝" if "芝" in race_type else "ダート"))

        target_date_val = str(race_json.get("target_date", ""))
        prior_bias = {}
        if self.results_dir and target_date_val and race_track:
            prior_bias = DailyBiasAnalyzer.extract_prior_bias(
                self.results_dir,
                target_date_val,
                race_track,
                all_races=self.empirical_races
            )


        # 🌟 全出走馬の「パフォーマンス・レイティング」事前一括計算
        dist_str_pre = re.sub(r"[^0-9]", "", str(race_json.get("race_distance", "1600")))
        target_dist_pre = int(dist_str_pre) if dist_str_pre else 1600

        horse_ratings_map = {}
        for h_item in results:
            h_id_tmp = str(h_item.get("horse_id", ""))
            h_name_tmp = str(h_item.get("horse_name", "")).strip()
            clean_h_id_tmp = re.sub(r"\D", "", h_id_tmp)
            m_data = (
                horse_master_dict.get(h_id_tmp)
                or horse_master_dict.get(clean_h_id_tmp)
                or horse_master_dict.get(h_name_tmp)
                or {}
            )
            h_hist_raw = m_data.get("horse_history", [])
            h_hist = filter_past_history(
                normalize_horse_history(h_hist_raw),
                target_date_val,
                str(race_json.get("race_id", ""))
            )
            r_prof = RatingEngine.calculate_horse_rating_profile(h_hist)
            key_id = h_id_tmp or h_name_tmp
            if key_id:
                horse_ratings_map[key_id] = r_prof

        field_peaks = [prof["peak_rating"] for prof in horse_ratings_map.values()]
        sorted_peaks = sorted(field_peaks, reverse=True) if field_peaks else [70.0]
        max_peak = sorted_peaks[0]
        second_peak = sorted_peaks[1] if len(sorted_peaks) > 1 else max_peak
        peak_margin = max_peak - second_peak

        field_recents = [prof["recent_rating"] for prof in horse_ratings_map.values()]
        sorted_recents = sorted(field_recents, reverse=True) if field_recents else [70.0]
        max_recent = sorted_recents[0]

        evaluated_horses = []


        for horse in results:
            horse_id = str(horse.get("horse_id", ""))
            horse_num = str(horse.get("horse_num", ""))
            bracket_num = str(horse.get("bracket_num", ""))

            jockey_id = str(horse.get("jockey_id", "")).strip()
            clean_j_id = re.sub(r"\D", "", jockey_id)
            jockey = str(horse.get("jockey", "")).strip()

            stable_id = str(horse.get("stable_id", "")).strip()
            clean_s_id = re.sub(r"\D", "", stable_id)
            stable = str(horse.get("stable", "")).strip()

            rank = str(horse.get("rank", ""))
            odds = str(horse.get("odds", "0"))
            popularity = str(horse.get("popularity", "0"))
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

            history = normalize_horse_history(raw_history)
            target_date_val = str(race_json.get("target_date", ""))
            target_race_id_val = str(race_json.get("race_id", ""))
            history = filter_past_history(history, target_date_val, target_race_id_val)

            dist_str = re.sub(r"[^0-9]", "", str(race_json.get("race_distance", "1600")))
            target_dist_int = int(dist_str) if dist_str else 1600

            pred_time_sec, time_diff_sec, speed_idx, time_comment = self.time_index_engine.calculate_predicted_time_and_index(
                history,
                target_track=race_track,
                target_type=target_type_norm,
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
                has_graded_top5 = False
                has_upper_class_top3 = False

                for h_row in history[:10]:
                    r_str = str(h_row.get("着順", ""))
                    r_val = 99
                    if r_str.isdigit():
                        r_val = int(r_str)
                        valid_ranks.append(r_val)
                        if r_val <= 3:
                            top3_cnt += 1

                    h_track = str(h_row.get("開催", "") or h_row.get("場名", ""))
                    if race_track and race_track in h_track:
                        same_course_cnt += 1
                        if r_val <= 3:
                            same_course_top3 += 1

                    td_str = str(h_row.get("着差", "") or h_row.get("タイム差", ""))
                    td_val = 99.0
                    try:
                        td_val = float(re.sub(r"[^0-9.]", "", td_str))
                        if td_val < min_time_diff:
                            min_time_diff = td_val
                    except ValueError:
                        pass

                    # 🌟 レースレベル(重賞・上級クラス)判定
                    h_class = str(h_row.get("クラス", "") or h_row.get("条件", "") or h_row.get("race_class", ""))
                    h_grade = str(h_row.get("グレード", "") or h_row.get("race_grade", "") or h_row.get("grade", ""))
                    h_rname = str(h_row.get("レース名", "") or h_row.get("race_name", "") or h_row.get("R名", ""))

                    is_h_graded = (
                        any(g in h_grade.upper() for g in ["G1", "G2", "G3", "JPN1", "JPN2", "JPN3", "JG1", "JG2", "JG3"])
                        or any(g in h_rname or g in h_class for g in ["重賞", "S1", "S2", "S3", "G1", "G2", "G3", "Jpn1", "Jpn2", "Jpn3"])
                    )

                    is_h_upper = is_h_graded or any(
                        u in h_class or u in h_rname
                        for u in ["オープン", "OP", "リステッド", " (L)", "（L）", "3勝", "1600万"]
                    )

                    if is_h_graded and (r_val <= 5 or td_val <= 0.5):
                        has_graded_top5 = True
                    if is_h_upper and (r_val <= 3 or td_val <= 0.5):
                        has_upper_class_top3 = True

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

                # 🌟 重賞・上級クラス実績（レースレベル）加点
                graded_score = getattr(self.config, "graded_proven_score", 2.0)
                upper_score = getattr(self.config, "upper_class_proven_score", 1.0)

                if has_graded_top5:
                    score += graded_score
                    reasons.append(f"重賞・グレード競走実績あり(5着以内/接戦) +{graded_score:.1f}pt")
                elif has_upper_class_top3:
                    score += upper_score
                    reasons.append(f"OP・上級クラス好走実績あり(3着以内/接戦) +{upper_score:.1f}pt")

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

            # 🌟 ID優先 ＆ 名前フォールバック 騎手スコアリング
            is_s_jockey = (
                (jockey_id and jockey_id in self.s_jockey_ids)
                or (clean_j_id and clean_j_id in self.s_jockey_ids)
                or any(sj in jockey for sj in self.s_jockeys if sj)
            )
            is_a_jockey = (
                (jockey_id and jockey_id in self.a_jockey_ids)
                or (clean_j_id and clean_j_id in self.a_jockey_ids)
                or any(aj in jockey for aj in self.a_jockeys if aj)
            )

            if is_s_jockey:
                score += self.config.s_jockey_score
                reasons.append(f"S評価騎手({jockey}) +{self.config.s_jockey_score:.1f}pt")
            elif is_a_jockey:
                score += self.config.a_jockey_score
                reasons.append(f"A評価騎手({jockey}) +{self.config.a_jockey_score:.1f}pt")

            # 🌟 ID優先 ＆ 名前フォールバック 厩舎スコアリング
            is_top_stable = (
                (stable_id and stable_id in self.top_stable_ids)
                or (clean_s_id and clean_s_id in self.top_stable_ids)
                or any(st in stable for st in self.top_stables if st)
            )

            if is_top_stable:
                top_stable_pts = getattr(self.config, "top_stable_revival_score", 1.5)
                score += top_stable_pts
                reasons.append(f"トップ厩舎・リーディング上位({stable}) +{top_stable_pts:.1f}pt")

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

                if (jockey and jockey in prior_bias.get("hot_jockeys", set())) or (jockey_id and jockey_id in prior_bias.get("hot_jockeys", set())):
                    score += 1.0
                    reasons.append(f"前日({p_date})同会場好調騎手({jockey}) +1.0pt")
                if (stable and stable in prior_bias.get("hot_stables", set())) or (stable_id and stable_id in prior_bias.get("hot_stables", set())):
                    score += 1.0
                    reasons.append(f"前日({p_date})同会場好調厩舎({stable}) +1.0pt")


            # 🌟 客観的パフォーマンス・レイティング加点 (Rating Engine)
            h_key = horse_id or horse_name
            r_prof = horse_ratings_map.get(h_key, {"peak_rating": 70.0, "recent_rating": 70.0, "history_ratings": []})
            peak_r = r_prof.get("peak_rating", 70.0)
            recent_r = r_prof.get("recent_rating", 70.0)

            # 1. 絶対レイティング水準加点
            if peak_r >= 105.0:
                score += 2.0
                reasons.append(f"【G1/超抜レイティング保持(Peak:{peak_r:.1f})】 +2.0pt")
            elif peak_r >= 95.0:
                score += 1.5
                reasons.append(f"【G2/G3/OP級レイティング保持(Peak:{peak_r:.1f})】 +1.5pt")
            elif peak_r >= 88.0:
                score += 1.0
                reasons.append(f"【3勝/A級レイティング保持(Peak:{peak_r:.1f})】 +1.0pt")

            # 2. メンバー内相対レイティング比較加点
            if peak_r == max_peak and peak_r >= 90.0:
                if peak_margin >= 3.0:
                    score += 2.5
                    reasons.append(f"【メンバー単独最上位レイティング(Peak:{peak_r:.1f} / 2位差:{peak_margin:.1f})】 +2.5pt")
                else:
                    score += 1.5
                    reasons.append(f"【メンバー最高レイティング(Peak:{peak_r:.1f})】 +1.5pt")
            elif (max_peak - peak_r <= 6.0) and peak_r >= 88.0:
                score += 1.0
                reasons.append(f"【メンバー上位レイティング(Peak:{peak_r:.1f})】 +1.0pt")

            # 3. 近走レイティングパフォーマンス維持加点
            if recent_r >= 95.0 or (recent_r == max_recent and recent_r >= 88.0):
                score += 1.0
                reasons.append(f"【近走高レイティングパフォーマンス(近走平均:{recent_r:.1f})】 +1.0pt")


            # 🌟 自動検出 負け要因・失速リスク評価 (Automatic Loss Factor Risk Scoring)
            # 1. 急激な距離変更リスク (過去5走平均から±400m以上増減)
            if history and len(history) > 0:
                past_dists = []
                for h_row in history[:5]:
                    d_s = re.sub(r"[^0-9]", "", str(h_row.get("距離", "0")))
                    if d_s.isdigit() and int(d_s) > 0:
                        past_dists.append(int(d_s))
                if past_dists:
                    avg_past_d = sum(past_dists) / len(past_dists)
                    if abs(target_dist_int - avg_past_d) >= 400:
                        dist_pen = getattr(self.config, "distance_shift_penalty", -2.0)
                        score += dist_pen
                        reasons.append(f"【自動検出負け要因】急激な距離変更(過去走平均{avg_past_d:.0f}m➔今回{target_dist_int}m)適応失速リスク {dist_pen:+.1f}pt")

            # 2. 馬体重大幅増減リスク (±10kg以上)
            w_diff_str = str(horse.get("weight_diff", "0"))
            try:
                w_diff_val = float(re.sub(r"[^0-9.-]", "", w_diff_str))
                if abs(w_diff_val) >= 10.0:
                    w_pen = getattr(self.config, "weight_shift_penalty", -1.5)
                    score += w_pen
                    reasons.append(f"【自動検出負け要因】馬体重急激増減({w_diff_val:+.0f}kg)仕上がり・体調リスク {w_pen:+.1f}pt")
            except ValueError:
                pass

            # 3. 小回りコース大外枠被せられリスク (7〜8枠)
            if venue_profile_type == "FRONT_RUNNER_SHORT" and b_num in [7, 8]:
                short_outer_pen = getattr(self.config, "short_track_outer_penalty", -2.0)
                score += short_outer_pen
                reasons.append(f"【自動検出負け要因】小回り会場({race_track})大外枠({b_num}枠)被せられ・距離ロスリスク {short_outer_pen:+.1f}pt")

            # 4. 重/不良ダート内枠キックバック・包まれ失速リスク (1〜2枠)
            if is_dirt and is_bad_condition and b_num in [1, 2]:
                bad_inner_pen = getattr(self.config, "bad_track_inner_penalty", -1.5)
                score += bad_inner_pen
                reasons.append(f"【自動検出負け要因】重/不良ダート内枠(1~2枠)キックバック・包まれ失速リスク {bad_inner_pen:+.1f}pt")

            # 5. 前走大敗（10着以下）の連続不振リスク（不利言い訳なし）
            if history and len(history) > 0:
                prev_r_str = str(history[0].get("着順", ""))
                if prev_r_str.isdigit() and int(prev_r_str) >= 10:
                    if not (is_s_jockey or is_a_jockey or is_top_stable or has_graded_top5 or peak_r >= 100.0):
                        blowout_pen = getattr(self.config, "unmitigated_blowout_penalty", -2.0)
                        score += blowout_pen
                        reasons.append(f"【自動検出負け要因】前走大敗({prev_r_str}着)理由なき不振継続リスク {blowout_pen:+.1f}pt")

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
                "raw_reasons": horse.get("reasons", []),
                "peak_rating": peak_r,
                "recent_rating": recent_r
            })

        evaluated_horses.sort(key=lambda x: x["score"], reverse=True)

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

                        evaluated_horses.sort(key=lambda x: x["score"], reverse=True)
            except Exception as e:
                logger.error(f"Pace score adjustment error: {e}")

        return evaluated_horses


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

        if any(sv in venue_name for sv in ["浦和", "水沢", "盛岡", "園田", "笠松", "高知"]):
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
