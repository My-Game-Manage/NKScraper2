"""
src/core/simulator/config.py
シミュレーション設定・パラメータ管理モジュール
"""


class SimulationConfig:
    """評価スコアの各種重み付けパラメータ、オッズ・信頼度閾値を定義する設定クラス"""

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
        turn_aptitude_high_score: float = 1.5,
        turn_aptitude_mid_score: float = 1.0,
        turn_unfit_penalty: float = -1.0,
        young_potential_score: float = 1.0,
        peak_rating_potential_score: float = 1.0,
        qualified_stepup_score: float = 1.0,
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
        min_axis_confidence: str = "ALL",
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
        self.turn_aptitude_high_score = turn_aptitude_high_score
        self.turn_aptitude_mid_score = turn_aptitude_mid_score
        self.turn_unfit_penalty = turn_unfit_penalty
        self.young_potential_score = young_potential_score
        self.peak_rating_potential_score = peak_rating_potential_score
        self.qualified_stepup_score = qualified_stepup_score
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
