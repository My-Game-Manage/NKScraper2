"""test_simulator.py

競馬スクレイピング・分析エンジン Simulator モジュール群のユニットテスト
"""

import sys
from pathlib import Path
import unittest

# scratch ディレクトリを sys.path に追加してモジュールを正しく読み込めるように設定
sys.path.insert(0, '/workspace/scratch')

# プロジェクトルート（tests/ の親ディレクトリ）を sys.path の先頭に追加
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# 1. Config
from src.core.simulator import SimulationConfig

# 2. Utils
from src.core.simulator import (
    extract_date_digits,
    filter_past_history,
    normalize_horse_history,
    extract_last_corner_pos,
    normalize_track_type,
    time_to_seconds,
    seconds_to_time,
    determine_axis_confidence_rank
)

# 3. TimeIndexEngine
from src.core.simulator import TimeIndexEngine

# 4. BiasAnalyzer
from src.core.simulator import PersonnelTrendAnalyzer, DailyBiasAnalyzer

# 5. Evaluator & VenueRuleFinder
from src.core.simulator import RaceEvaluator, VenueRuleFinder

# 6. MonteCarlo & Visualization
from src.core.simulator import generate_rank_stack_bar, MonteCarloRaceSimulator

# 7. Predictor
from src.core.simulator import RacePredictor

# 8. BacktestEngine
from src.core.simulator import SimulationEngine

# 9. Facade Layer (simulator.py)
import src.core.simulator


class TestSimulationConfig(unittest.TestCase):

    def test_default_config_values(self):
        cfg = SimulationConfig()
        self.assertEqual(cfg.bet_type, "tansho")
        self.assertEqual(cfg.top_n_selection, 1)
        self.assertEqual(cfg.min_score_threshold, 40.0)
        self.assertEqual(cfg.default_base_score, 60.0)
        self.assertEqual(cfg.min_axis_confidence, "ALL")

    def test_custom_config_values(self):
        cfg = SimulationConfig(
            bet_type="fukusho",
            min_score_threshold=50.0,
            min_axis_confidence="A"
        )
        self.assertEqual(cfg.bet_type, "fukusho")
        self.assertEqual(cfg.min_score_threshold, 50.0)
        self.assertEqual(cfg.min_axis_confidence, "A")


class TestUtils(unittest.TestCase):

    def test_extract_date_digits(self):
        self.assertEqual(extract_date_digits("2025/12/02"), "20251202")
        self.assertEqual(extract_date_digits("2025-12-02 12:00:00"), "20251202")
        self.assertEqual(extract_date_digits(""), "")

    def test_normalize_track_type(self):
        self.assertEqual(normalize_track_type("芝1600m"), "芝")
        self.assertEqual(normalize_track_type("ダ1400m"), "ダート")
        self.assertEqual(normalize_track_type("障害2800m"), "障害")

    def test_time_conversions(self):
        self.assertEqual(time_to_seconds("1:34.5"), 94.5)
        self.assertEqual(seconds_to_time(94.5), "1:34.5")

    def test_extract_last_corner_pos(self):
        self.assertEqual(extract_last_corner_pos("3-3-2-1"), 1)
        self.assertEqual(extract_last_corner_pos("10-8-5"), 5)
        self.assertIsNone(extract_last_corner_pos("-"))

    def test_filter_past_history(self):
        history = [
            {"target_date": "20251101", "race_id": "R1"},
            {"target_date": "20251202", "race_id": "R2"},  # 同日データ -> 除外
            {"target_date": "20251210", "race_id": "R3"}   # 未来データ -> 除外
        ]
        filtered = filter_past_history(history, "20251202", "R2")
        self.assertEqual(len(filtered), 1)
        self.assertEqual(filtered[0]["race_id"], "R1")

    def test_determine_axis_confidence_rank(self):
        rank, label = determine_axis_confidence_rank(78.0, 70.0)
        self.assertEqual(rank, "S")
        self.assertIn("鉄板軸", label)

        rank, label = determine_axis_confidence_rank(50.0, 49.5)
        self.assertEqual(rank, "C")
        self.assertIn("混戦軸", label)


class TestTimeIndexEngine(unittest.TestCase):

    def setUp(self):
        self.engine = TimeIndexEngine()

    def test_get_base_time(self):
        bt = self.engine.get_base_time("東京", "芝", 1600, "G1", "良")
        self.assertIsInstance(bt, float)
        self.assertLess(bt, 100.0)

    def test_calculate_predicted_time_and_index(self):
        history = [
            {"着順": "1", "タイム": "1:33.0", "レース名": "G1", "タイプ": "芝", "距離": "1600", "馬場": "良"},
            {"着順": "2", "タイム": "1:33.5", "レース名": "G2", "タイプ": "芝", "距離": "1600", "馬場": "良"}
        ]
        p_time, t_diff, speed_idx, comment = self.engine.calculate_predicted_time_and_index(
            history, "東京", "芝", 1600, "G1", "良"
        )
        self.assertIsNotNone(p_time)
        self.assertIsNotNone(speed_idx)
        self.assertIn("予測タイム", comment)


class TestBiasAnalyzer(unittest.TestCase):

    def test_personnel_trend_analyzer(self):
        races = [
            {
                "race_track": "東京",
                "race_name": "G1レース",
                "race_class": "G1",
                "condition": "良",
                "results": [
                    {"jockey": "ルメール", "stable": "木村", "rank": "1"},
                    {"jockey": "川田", "stable": "中内田", "rank": "2"}
                ]
            }
        ]
        j_prof, t_prof = PersonnelTrendAnalyzer.extract_profiles_from_races(races)
        self.assertIn("ルメール", j_prof)
        self.assertEqual(j_prof["ルメール"]["fukusho_rate"], 100.0)
        self.assertIn("木村", t_prof)


class TestRaceEvaluator(unittest.TestCase):

    def setUp(self):
        self.config = SimulationConfig()
        self.evaluator = RaceEvaluator(self.config)

    def test_evaluate_race(self):
        race_json = {
            "race_track": "東京",
            "race_type": "芝",
            "race_distance": "1600",
            "race_class": "1勝",
            "target_date": "20251202",
            "shutuba_horses": [
                {
                    "horse_id": "H1",
                    "horse_num": "1",
                    "bracket_num": "1",
                    "horse_name": "テストホースA",
                    "jockey": "ルメール",
                    "stable": "木村",
                    "odds": "2.5"
                },
                {
                    "horse_id": "H2",
                    "horse_num": "2",
                    "bracket_num": "2",
                    "horse_name": "テストホースB",
                    "jockey": "川田",
                    "stable": "中内田",
                    "odds": "4.0"
                }
            ]
        }
        horse_master = {
            "H1": {"horse_history": [{"着順": "1", "タイム": "1:33.5", "レース名": "新馬", "距離": "1600"}]},
            "H2": {"horse_history": [{"着順": "3", "タイム": "1:34.0", "レース名": "未勝利", "距離": "1600"}]}
        }
        evaluated = self.evaluator.evaluate_race(race_json, horse_master)
        self.assertEqual(len(evaluated), 2)
        self.assertGreaterEqual(evaluated[0]["score"], evaluated[1]["score"])


class TestMonteCarloRaceSimulator(unittest.TestCase):

    def test_simulation_and_stack_bar(self):
        bar = generate_rank_stack_bar(40.0, 60.0, 80.0)
        self.assertIn("█", bar)
        self.assertIn("1着:40%", bar)

        simulator_mc = MonteCarloRaceSimulator(num_simulations=100)
        predictions = [
            {"horse_num": "1", "horse_name": "馬A", "score": 75.0, "mark": "◎"},
            {"horse_num": "2", "horse_name": "馬B", "score": 65.0, "mark": "○"}
        ]
        res = simulator_mc.simulate({}, predictions)
        self.assertEqual(res["num_simulations"], 100)
        self.assertEqual(len(res["summary"]), 2)

        md = simulator_mc.format_mc_simulation_markdown(res)
        self.assertIn("モンテカルロ仮想レース試行", md)


class TestRacePredictor(unittest.TestCase):

    def test_predict_race_and_markdown(self):
        cfg = SimulationConfig()
        evaluator = RaceEvaluator(cfg)
        predictor = RacePredictor(evaluator)

        race_json = {
            "race_track": "中山",
            "race_num": "11",
            "race_name": "有馬記念",
            "race_type": "芝",
            "race_distance": "2500",
            "target_date": "20251228",
            "shutuba_horses": [
                {
                    "horse_id": "H1",
                    "horse_num": "1",
                    "bracket_num": "1",
                    "horse_name": "シンボリルドルフ",
                    "jockey": "岡部",
                    "odds": "1.5"
                },
                {
                    "horse_id": "H2",
                    "horse_num": "2",
                    "bracket_num": "2",
                    "horse_name": "トウカイテイオー",
                    "jockey": "田原",
                    "odds": "3.5"
                }
            ]
        }
        horse_master = {
            "H1": {"horse_history": [{"着順": "1", "タイム": "2:30.0", "距離": "2500"}]},
            "H2": {"horse_history": [{"着順": "1", "タイム": "2:30.5", "距離": "2500"}]}
        }

        pred_res = predictor.predict_race(race_json, horse_master, mc_trials=50)
        self.assertIn("predictions", pred_res)
        self.assertIn("recommended_bets", pred_res)

        md = predictor.generate_note_markdown(pred_res)
        self.assertIn("有馬記念", md)
        self.assertIn("単勝", md)

from src.core import simulator

class TestSimulatorFacade(unittest.TestCase):

    def test_facade_exports(self):
        self.assertTrue(hasattr(simulator, "SimulationConfig"))
        self.assertTrue(hasattr(simulator, "RaceEvaluator"))
        self.assertTrue(hasattr(simulator, "RacePredictor"))
        self.assertTrue(hasattr(simulator, "SimulationEngine"))
        self.assertTrue(hasattr(simulator, "MonteCarloRaceSimulator"))
        self.assertTrue(hasattr(simulator, "TimeIndexEngine"))


if __name__ == "__main__":
    unittest.main()
