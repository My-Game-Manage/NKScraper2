# tests/test_workflows.py - NetKeiba Analysis Engine Unit Tests
import unittest
from unittest.mock import MagicMock, patch
import sys
import os
from pathlib import Path
import tempfile
import shutil
from datetime import datetime

# プロジェクトルート（tests/ の親ディレクトリ）を sys.path の先頭に追加
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Mock modules if not installed or available in test environment
if 'playwright' not in sys.modules:
    playwright_mock = MagicMock()
    sys.modules['playwright'] = playwright_mock
    sys.modules['playwright.sync_api'] = playwright_mock

if 'src.scraper' not in sys.modules:
    sys.modules['src.scraper'] = MagicMock()
    sys.modules['scraper'] = MagicMock()

import main
from src.workflows import prediction_workflow, summary_workflow, verification_workflow


class TestMainCLIParser(unittest.TestCase):
    """main.py の CLI 引数パースおよび動作分岐のユニットテスト"""

    def test_build_arg_parser_predict_default_trials(self):
        """--predict 指定時に --trials が未指定の場合、trials が None となることを検証"""
        parser = main.build_arg_parser()
        args = parser.parse_args(["--predict", "--date", "20261201"])
        
        self.assertTrue(args.predict)
        self.assertIsNone(args.trials, "デフォルトの trials は None であるべきです")
        self.assertEqual(args.date, "20261201")

    def test_build_arg_parser_sim_race_explicit_trials(self):
        """--sim_race 指定時に --trials 500 が正しくパースされることを検証"""
        parser = main.build_arg_parser()
        args = parser.parse_args(["--sim_race", "--trials", "500"])
        
        self.assertTrue(args.sim_race)
        self.assertEqual(args.trials, 500)

    def test_normalize_date_format(self):
        """日付フォーマット正規化のテスト"""
        self.assertEqual(main.normalize_date_format("2026-12-01"), "20261201")
        self.assertEqual(main.normalize_date_format("20261201"), "20261201")
        self.assertEqual(main.normalize_date_format(""), "")
        self.assertEqual(main.normalize_date_format(datetime(2026, 12, 1)), "20261201")

    def test_convert_to_course_codes(self):
        """会場名から会場コードへの変換テスト"""
        codes = main.convert_to_course_codes(["東京", "05"])
        self.assertIn("05", codes)


class TestEdgeCasesAndErrors(unittest.TestCase):
    """異常系・境界値・エラーハンドリングのユニットテスト"""

    def test_normalize_date_format_edge_cases(self):
        """不正な日付フォーマットや特殊入力の境界値テスト"""
        self.assertEqual(main.normalize_date_format(None), "")
        self.assertEqual(main.normalize_date_format("abc"), "")
        self.assertEqual(main.normalize_date_format("2026/12/01"), "20261201")

    def test_convert_to_course_codes_invalid_and_mixed(self):
        """存在しない会場名が含まれる場合のスキップおよびコード変換テスト"""
        # 無効な文字会場名はスキップされ、有効な（"東京" -> "05", "06" -> "06"）のみが抽出される
        codes = main.convert_to_course_codes(["未知の会場", "東京", "06"])
        self.assertEqual(codes, ["05", "06"])

    def test_load_shutuba_races_empty_data(self):
        """存在しない日付を指定した場合に例外を出さず空リストが返されることの検証"""
        tmp_dir = Path(tempfile.mkdtemp())
        try:
            races = summary_workflow.load_shutuba_races("99999999", is_test=True)
            self.assertIsInstance(races, list)
            self.assertEqual(len(races), 0)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_predict_single_race_job_exception_handling(self):
        """単一レース予想ジョブ内で例外が発生してもクラッシュせず None を返して終了することの検証"""
        mock_predictor = MagicMock()
        mock_predictor.predict_race.side_effect = Exception("予期せぬモデル計算エラー")

        race_data = {"race_track": "東京", "race_num": "1", "race_id": "202605010101"}
        args = (race_data, {}, mock_predictor, Path("/tmp"), "20261201", 0)

        # 例外が内部でキャッチされ、None が返されることを確認
        res = prediction_workflow._predict_single_race_job(args)
        self.assertIsNone(res)


class TestCombinedFiltering(unittest.TestCase):
    """条件フィルタリングの複合条件および表記ゆれ吸収のユニットテスト"""

    @patch("src.workflows.prediction_workflow.load_shutuba_races")
    @patch("src.workflows.prediction_workflow.SimulationEngine")
    @patch("src.workflows.prediction_workflow.RaceEvaluator")
    @patch("src.workflows.prediction_workflow.RacePredictor")
    @patch("src.workflows.prediction_workflow._predict_single_race_job")
    @patch("src.workflows.prediction_workflow.run_shutuba_summary_workflow")
    def test_prediction_workflow_combined_filtering(
        self, mock_summary, mock_job, mock_pred_cls, mock_eval_cls, mock_sim_cls, mock_load
    ):
        """会場(course_codes) × レース番号(race_nums) の複合フィルタリング動作テスト"""
        mock_load.return_value = [
            {"race_track": "東京", "race_num": "11", "race_id": "1"},  # 該当する（東京 11R）
            {"race_track": "東京", "race_num": "10", "race_id": "2"},  # レース番号違い
            {"race_track": "中山", "race_num": "11", "race_id": "3"},  # 会場違い
            {"race_track": "阪神", "race_num": "01", "race_id": "4"},  # 会場＆レース番号違い
        ]
        mock_job.return_value = "saved_path"

        # 東京 (コースコード: "05") × 11R の条件で実行
        prediction_workflow.run_prediction_workflow(
            target_date="20261201",
            course_codes=["05"],
            race_nums=["11"],
            trials=0,
            is_test=True
        )

        # 抽出されたジョブの引数を確認（東京11R の 1件のみが _predict_single_race_job に渡されているか）
        self.assertEqual(mock_job.call_count, 1)
        passed_race_data = mock_job.call_args[0][0][0]  # first job arg (race_data)
        self.assertEqual(passed_race_data["race_id"], "1")
        self.assertEqual(passed_race_data["race_track"], "東京")
        self.assertEqual(passed_race_data["race_num"], "11")

    @patch("src.workflows.prediction_workflow.load_shutuba_races")
    @patch("src.workflows.prediction_workflow.SimulationEngine")
    @patch("src.workflows.prediction_workflow.RaceEvaluator")
    @patch("src.workflows.prediction_workflow.RacePredictor")
    @patch("src.workflows.prediction_workflow._predict_single_race_job")
    @patch("src.workflows.prediction_workflow.run_shutuba_summary_workflow")
    def test_race_num_format_padding_flexibility(
        self, mock_summary, mock_job, mock_pred_cls, mock_eval_cls, mock_sim_cls, mock_load
    ):
        """レース番号の 1桁/2桁表記ゆれ（例: "1" と "01"）の自動吸収テスト"""
        mock_load.return_value = [
            {"race_track": "東京", "race_num": "1", "race_id": "1"},   # "1" 表記
            {"race_track": "東京", "race_num": "01", "race_id": "2"},  # "01" 表記
            {"race_track": "東京", "race_num": "2", "race_id": "3"},   # 対象外
        ]
        mock_job.return_value = "saved_path"

        # race_nums に ["1"] を指定（"01" と "1" の双方にマッチすべき）
        prediction_workflow.run_prediction_workflow(
            target_date="20261201",
            course_codes=[],
            race_nums=["1"],
            trials=0,
            is_test=True
        )

        # 2件（"1" と "01"）とも抽出されていることを検証
        self.assertEqual(mock_job.call_count, 2)


class TestPredictionWorkflow(unittest.TestCase):
    """prediction_workflow.py の出力パス制御ユニットテスト"""

    def setUp(self):
        self.tmp_dir = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp_dir, ignore_errors=True)

    def test_predict_single_race_job_normal_path(self):
        """trials=0 の場合、mc_predictions/ ではなく通常ディレクトリに出力されることを検証"""
        mock_predictor = MagicMock()
        mock_predictor.predict_race.return_value = {"race_id": "202605010101"}
        mock_predictor.generate_note_markdown.return_value = "# Prediction Note"

        race_data = {"race_track": "東京", "race_num": "1", "target_date": "20261201"}
        args = (race_data, {}, mock_predictor, self.tmp_dir, "20261201", 0)

        saved_path = prediction_workflow._predict_single_race_job(args)
        
        expected_dir = self.tmp_dir / "20261201" / "東京"
        expected_file = expected_dir / "20261201-東京01R_prediction.md"
        
        self.assertIsNotNone(saved_path)
        self.assertTrue(expected_file.exists(), f"{expected_file} が存在すること")
        self.assertNotIn("mc_predictions", str(saved_path), "通常予想では mc_predictions がパスに含まれないこと")

    def test_predict_single_race_job_mc_path(self):
        """trials > 0 の場合、mc_predictions/ サブフォルダに出力されることを検証"""
        mock_predictor = MagicMock()
        mock_predictor.predict_race.return_value = {"race_id": "202605010101"}
        mock_predictor.generate_note_markdown.return_value = "# MC Prediction Note"

        race_data = {"race_track": "東京", "race_num": "1", "target_date": "20261201"}
        args = (race_data, {}, mock_predictor, self.tmp_dir, "20261201", 1000)

        saved_path = prediction_workflow._predict_single_race_job(args)
        
        expected_dir = self.tmp_dir / "20261201" / "東京" / "mc_predictions"
        expected_file = expected_dir / "20261201-東京01R_prediction.md"
        
        self.assertIsNotNone(saved_path)
        self.assertTrue(expected_file.exists(), f"{expected_file} が存在すること")
        self.assertIn("mc_predictions", str(saved_path), "モンテカルロ試行では mc_predictions がパスに含まれること")


class TestSummaryWorkflow(unittest.TestCase):
    """summary_workflow.py のユニットテスト"""

    def setUp(self):
        self.tmp_src = Path(tempfile.mkdtemp())
        self.tmp_dst = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp_src, ignore_errors=True)
        shutil.rmtree(self.tmp_dst, ignore_errors=True)

    def test_sync_data_to_test(self):
        """データ同期処理のテスト"""
        horses_dir = self.tmp_src / "horses"
        horses_dir.mkdir(parents=True, exist_ok=True)
        (horses_dir / "sample_horse.json").write_text("{}", encoding="utf-8")

        copied = summary_workflow.sync_data_to_test(
            target_date="20261201",
            src_dir=str(self.tmp_src),
            dst_dir=str(self.tmp_dst)
        )
        self.assertEqual(copied, 1)
        self.assertTrue((self.tmp_dst / "horses" / "sample_horse.json").exists())


class TestVerificationWorkflow(unittest.TestCase):
    """verification_workflow.py のユニットテスト"""

    @patch("src.workflows.verification_workflow.NkPredictionVerifier")
    @patch("src.workflows.verification_workflow.NkWriter")
    def test_run_verification_workflow(self, mock_writer_cls, mock_verifier_cls):
        """run_verification_workflow の実行動作テスト"""
        mock_verifier = mock_verifier_cls.return_value
        mock_verifier.generate_verification_report.return_value = "# Verification Report"

        mock_writer = mock_writer_cls.return_value
        mock_writer.save_as_markdown.return_value = "data/reports/prediction_verification_JRA_20261201.md"

        with patch("src.workflows.verification_workflow.run_filtered_backtest_workflow", return_value=[]):
            res = verification_workflow.run_verification_workflow(target_date="20261201", is_test=True)
            self.assertEqual(len(res), 2)  # JRA and NAR




class TestPaceAnalyzerIntegration(unittest.TestCase):
    """simulator.py (RacePredictor) への pace_analyzer (NkPaceSimulator) 組み込みのテスト"""

    def setUp(self):
        from src.core.simulator import SimulationConfig, RaceEvaluator, RacePredictor
        self.evaluator = RaceEvaluator(SimulationConfig())
        self.predictor = RacePredictor(self.evaluator)

        self.sample_race = {
            "target_date": "20261201",
            "race_track": "浦和",
            "race_num": "11",
            "race_name": "テスト特別",
            "race_type": "ダート",
            "race_distance": "1400m",
            "shutuba_horses": [
                {"horse_num": "1", "bracket_num": "1", "horse_name": "逃げウマ", "jockey": "笹川", "reasons": ["逃げ", "ハナ"]},
                {"horse_num": "2", "bracket_num": "2", "horse_name": "先行ウマ", "jockey": "矢野", "reasons": ["先行"]},
                {"horse_num": "3", "bracket_num": "3", "horse_name": "差しウマ", "jockey": "吉原", "reasons": ["差し"]},
                {"horse_num": "4", "bracket_num": "4", "horse_name": "追込ウマ", "jockey": "本田", "reasons": ["追込"]},
            ]
        }

    def test_predict_race_includes_pace_result(self):
        """predict_race の戻り値に pace_result が含まれ、3パターンのシナリオが算出されていることを検証"""
        res = self.predictor.predict_race(self.sample_race, {})
        self.assertIn("pace_result", res)
        pace_res = res["pace_result"]
        self.assertIn("scenario_a", pace_res)
        self.assertIn("scenario_b", pace_res)
        self.assertIn("scenario_c", pace_res)

    def test_generate_note_markdown_includes_pace_section(self):
        """generate_note_markdown の出力に Pace別展開＆隊列シミュレーション セクションが含まれることを検証"""
        res = self.predictor.predict_race(self.sample_race, {})
        note_md = self.predictor.generate_note_markdown(res)
        self.assertIn("Pace", note_md)
        self.assertIn("隊列シナリオシミュレーション", note_md)
        self.assertIn("シナリオA", note_md)
        self.assertIn("`[逃げ]`", note_md)


if __name__ == "__main__":
    unittest.main()


class TestPaceScoreAdjustment(unittest.TestCase):
    """展開シナリオに基づく評価スコア（±1.5pt）加減点機能のユニットテスト"""
    def setUp(self):
        from src.core.simulator import RaceEvaluator, SimulationConfig
        self.evaluator = RaceEvaluator(SimulationConfig())

    def test_high_pace_adjustment(self):
        race_json = {
            'race_track': '東京', 'race_num': '11', 'race_distance': '2400m',
            'shutuba_horses': [
                {'horse_num': '1', 'horse_name': '逃げ1', 'reasons': ['逃げ']},
                {'horse_num': '2', 'horse_name': '逃げ2', 'reasons': ['逃げ']},
                {'horse_num': '3', 'horse_name': '逃げ3', 'reasons': ['逃げ']},
                {'horse_num': '4', 'horse_name': '差し馬', 'reasons': ['差し']},
            ]
        }
        res = self.evaluator.evaluate_race(race_json, {})
        sashi = next(h for h in res if h['horse_name'] == '差し馬')
        nige = next(h for h in res if h['horse_name'] == '逃げ1')
        self.assertTrue(any('ハイペース想定' in r for r in sashi['reasons']), '差し馬にハイペース加点が入ること')
        self.assertTrue(any('ハイペース想定' in r for r in nige['reasons']), '逃げ馬にハイペース減点が入ること')

    def test_slow_pace_adjustment(self):
        race_json = {
            'race_track': '浦和', 'race_num': '10', 'race_distance': '1400m',
            'shutuba_horses': [
                {'horse_num': '1', 'horse_name': '逃げ1', 'reasons': ['逃げ']},
                {'horse_num': '2', 'horse_name': '差し馬', 'reasons': ['差し']},
            ]
        }
        res = self.evaluator.evaluate_race(race_json, {})
        nige = next(h for h in res if h['horse_name'] == '逃げ1')
        self.assertTrue(any('スローペース想定' in r for r in nige['reasons']), '逃げ馬にスローペース加点が入ること')

class TestDataLeakagePrevention(unittest.TestCase):
    """データリーク防止（評価対象日当日・未来結果の遮断）および 2次元リスト形式過去走の正常処理のユニットテスト"""

    def setUp(self):
        from src.core.simulator import RaceEvaluator, SimulationConfig
        self.evaluator = RaceEvaluator(SimulationConfig())

    def test_evaluate_race_filters_target_date_history(self):
        """
        過去走データ(2次元リスト形式)に当日(20261201)の1着結果が含まれている場合でも、
        filter_past_history によって当日の結果が遮断され、過去の実績のみで正しく評価・ソートされることを検証
        """
        # 評価対象のレース情報（日付: 20261201）
        race_json = {
            "race_id": "202605010101",
            "target_date": "20261201",
            "race_track": "東京",
            "race_type": "ダート",
            "race_distance": "1600m",
            "race_class": "1勝",
            "condition": "良",
            "shutuba_horses": [
                {"horse_id": "1", "horse_num": "1", "bracket_num": "1", "horse_name": "当日の勝馬(ウマA)", "jockey": "ルメール"},
                {"horse_id": "2", "horse_num": "2", "bracket_num": "2", "horse_name": "過去走上位(ウマB)", "jockey": "川田"}
            ]
        }

        # 馬マスタ（2次元リスト形式 List[List] の過去走データ）
        horse_master_dict = {
            "1": {
                "horse_id": "1",
                "horse_name": "当日の勝馬(ウマA)",
                "horse_history": [
                    ["日付", "開催", "レース名", "着順", "タイム", "タイム差", "距離", "馬場"],
                    ["2026/12/01", "東京", "1勝クラス", "1", "1:36.0", "0.0", "ダ1600", "良"],  # 当日データ（遮断されるべき）
                    ["2024/05/01", "東京", "未勝利", "5", "1:38.8", "1.2", "ダ1600", "良"]       # 過去データ
                ]
            },
            "2": {
                "horse_id": "2",
                "horse_name": "過去走上位(ウマB)",
                "horse_history": [
                    ["日付", "開催", "レース名", "着順", "タイム", "タイム差", "距離", "馬場"],
                    ["2024/05/01", "東京", "1勝クラス", "1", "1:36.5", "0.0", "ダ1600", "良"],  # 過去データ1
                    ["2024/04/01", "中山", "未勝利", "1", "1:37.0", "0.0", "ダ1600", "良"]       # 過去データ2
                ]
            }
        }

        # 評価を実行
        evaluated = self.evaluator.evaluate_race(race_json, horse_master_dict)

        # 検証1: 当日の勝馬(ウマA) の当日の1着結果(2026/12/01)が遮断されていること
        uma_a = next(h for h in evaluated if h["horse_id"] == "1")
        self.assertFalse(
            any("2026/12/01" in r for r in uma_a.get("reasons", [])),
            "当日の結果が評価根拠に含まれていないこと"
        )

        # 検証2: 過去走実績で優る ウマB が評価1位（本命◎）にソートされていること
        self.assertEqual(evaluated[0]["horse_id"], "2", "過去走実績上位のウマBが1位評価されること")
        self.assertGreater(evaluated[0]["score"], evaluated[1]["score"], "1位と2位に明確なスコア差がついていること")
