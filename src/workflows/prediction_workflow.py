# src/workflows/prediction_workflow.py
import concurrent.futures
import logging
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.constants.netkeibatag import JYO_NAME_MAP

from src.core.simulator.personnel_analyzer import PersonnelTrendAnalyzer
from src.core.simulator.evaluator import RaceEvaluator
from src.core.simulator.predictor import RacePredictor
from src.core.simulator.config import SimulationConfig
from src.core.simulator.backtest_engine import SimulationEngine

from src.core.reporting.note_prediction_formatter import generate_note_prediction_articles
from src.core.reporting.writer import NkWriter

from src.workflows.summary_workflow import load_shutuba_races, run_shutuba_summary_workflow

# 蓄積データが少ない間、騎手・厩舎プロファイルは最新状態で計測する
# (過去レース再予想では未来の結果を含む点に注意。方針確定後に False へ)
USE_LATEST_PERSONNEL_PROFILES = False

NAME_TO_CODE = {v: k for k, v in JYO_NAME_MAP.items()}


def get_today_jst_str() -> str:
    return datetime.now(timezone(timedelta(hours=9), 'JST')).strftime('%Y%m%d')


def _get_race_num_int(pred_item: dict) -> int:
    """予測結果辞書からレース番号を数値として抽出"""
    try:
        raw = str(pred_item.get("race_info", {}).get("race_num", "0"))
        nums = re.findall(r"\d+", raw)
        return int(nums[0]) if nums else 0
    except Exception:
        return 0


def _predict_single_race_job(args):
    """単一レース予想並列処理ジョブ (予測計算結果 dict を返却)"""
    race_data, horse_master, predictor, trials = args
    try:
        pred_res = predictor.predict_race(race_data, horse_master, mc_trials=trials)
        if not pred_res:
            return None
        return pred_res
    except Exception as e:
        logging.error(f"予想計算エラー ({race_data.get('race_id', '')}): {e}")
        return None


def run_prediction_workflow(target_date: str, course_codes: list, race_nums: list, trials: int = 0, is_test: bool = False):
    """全レース・指定条件での予想自動生成ワークフロー (JSON構造化データ蓄積 + note投稿用統合記事作成)"""
    target_date = target_date or get_today_jst_str()
    results_dir = Path("data_test/results") if is_test else Path("data/results")
    horses_dir = Path("data_test/horses") if is_test else Path("data/horses")

    writer = NkWriter(base_dir="data_test" if is_test else "data")

    sim_engine = SimulationEngine(results_dir=str(results_dir), horses_dir=str(horses_dir))
    all_races = sim_engine.load_all_races()
    horse_master = sim_engine.load_horse_master(force_reload=True)
    # リーケージ防止: プロファイルと経験則データは対象日より前のレースのみ使う
    past_races = [r for r in all_races if str(r.get("target_date", "")) < target_date]
    j_prof, t_prof = PersonnelTrendAnalyzer.extract_profiles_from_races(
        all_races, before_date="" if USE_LATEST_PERSONNEL_PROFILES else target_date)

    evaluator = RaceEvaluator(SimulationConfig(), jockey_profiles=j_prof, trainer_profiles=t_prof, empirical_races=past_races, results_dir=results_dir)
    predictor = RacePredictor(evaluator)

    shutuba_races = load_shutuba_races(target_date, is_test=is_test)

    logging.info(f"【予想自動生成】{len(shutuba_races)} 件の出馬表データを並列処理中...")

    target_race_nums = [str(n).zfill(2) for n in race_nums] + [str(int(n)) for n in race_nums if str(n).isdigit()]
    filtered_races = []

    for race_data in shutuba_races:
        r_info = race_data.get("race_info", {}) if isinstance(race_data.get("race_info"), dict) else {}
        track = str(race_data.get("race_track") or r_info.get("race_track", ""))
        r_num = str(race_data.get("race_num") or r_info.get("race_num", ""))

        if course_codes:
            track_code = NAME_TO_CODE.get(track, "")
            if track_code not in course_codes and track not in course_codes:
                continue

        if race_nums and r_num not in target_race_nums:
            continue

        filtered_races.append(race_data)

    jobs = [(r, horse_master, predictor, trials) for r in filtered_races]
    all_pred_results = []

    max_workers = min(os.cpu_count() or 4, len(jobs) or 1)
    if max_workers > 1 and len(jobs) >= 2:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            res_list = list(executor.map(_predict_single_race_job, jobs))
            for pred_res in res_list:
                if pred_res:
                    all_pred_results.append(pred_res)
    else:
        for job in jobs:
            pred_res = _predict_single_race_job(job)
            if pred_res:
                all_pred_results.append(pred_res)

    logging.info(f"✅ 全 {len(all_pred_results)} レースの予測計算が完了しました。")

    if not all_pred_results:
        logging.warning("⚠️ 予測結果が空です。処理を終了します。")
        return

    # 会場ごとにグループ化
    track_preds_map = {}
    for pr in all_pred_results:
        tr = str(pr.get("race_info", {}).get("race_track", "その他"))
        if tr not in track_preds_map:
            track_preds_map[tr] = []
        track_preds_map[tr].append(pr)

    # 1. 会場ごとに predictions.json (蓄積用データ) を保存
    for track_name, p_list in track_preds_map.items():
        p_list.sort(key=_get_race_num_int)
        track_data = {
            "target_date": target_date,
            "track_name": track_name,
            "race_count": len(p_list),
            "predictions": p_list
        }
        writer.save_prediction_json(target_date, track_name, track_data, is_test=is_test)

    # 2. note投稿用統合記事 (使い捨て Markdown) を data/note_articles/{target_date}/ に保存
    if generate_note_prediction_articles is not None:
        for track_name, p_list in track_preds_map.items():
            articles = generate_note_prediction_articles(target_date, track_name, p_list)
            for art in articles:
                fname = art["filename"]
                content = art["content"]
                writer.save_note_article(target_date, fname, content, is_test=is_test)

    # 原典照合用出馬表サマリーの自動生成
    # 不要になったのでひとまずコメントアウト
    #run_shutuba_summary_workflow(target_date, course_codes, race_nums, is_test=is_test)


def run_single_race_simulation_workflow(
    target_date: str,
    course_codes: list,
    race_nums: list,
    race_id: str = "",
    trials: int = 1000,
    is_test: bool = False
) -> list:
    """メインレース・指定単体レース向けの高精度モンテカルロシミュレーションを実行する"""
    target_date = target_date or get_today_jst_str()
    results_dir = Path("data_test/results") if is_test else Path("data/results")
    horses_dir = Path("data_test/horses") if is_test else Path("data/horses")

    writer = NkWriter(base_dir="data_test" if is_test else "data")

    sim_engine = SimulationEngine(results_dir=str(results_dir), horses_dir=str(horses_dir))
    all_races = sim_engine.load_all_races()
    horse_master = sim_engine.load_horse_master(force_reload=True)
    # リーケージ防止: プロファイルと経験則データは対象日より前のレースのみ使う
    past_races = [r for r in all_races if str(r.get("target_date", "")) < target_date]
    j_prof, t_prof = PersonnelTrendAnalyzer.extract_profiles_from_races(
        all_races, before_date="" if USE_LATEST_PERSONNEL_PROFILES else target_date)

    evaluator = RaceEvaluator(SimulationConfig(), jockey_profiles=j_prof, trainer_profiles=t_prof, empirical_races=past_races, results_dir=results_dir)
    predictor = RacePredictor(evaluator)

    shutuba_races = load_shutuba_races(target_date, is_test=is_test)

    logging.info(f"【単体レースシミュレーションモード】モンテカルロ試行 ({trials} 回) を実行します...")

    target_race_nums = [str(n).zfill(2) for n in race_nums] + [str(int(n)) for n in race_nums if str(n).isdigit()]
    saved_paths = []

    for race_data in shutuba_races:
        track = str(race_data.get("race_track", ""))
        r_num = str(race_data.get("race_num", ""))
        r_id = str(race_data.get("race_id", ""))

        if course_codes:
            track_code = NAME_TO_CODE.get(track, "")
            if track_code not in course_codes and track not in course_codes:
                continue

        if race_nums and r_num not in target_race_nums:
            continue

        if race_id and race_id != r_id:
            continue

        pred_res = predictor.predict_race(race_data, horse_master, mc_trials=trials)
        if not pred_res:
            continue

        r_date = str(race_data.get("target_date", target_date))
        formatted_num = r_num.zfill(2)

        # 1. note投稿用単体記事 (Markdown)
        note_md = predictor.generate_note_markdown(pred_res)
        note_fname = f"{r_date}_{track}{formatted_num}R_sim_note.md"
        note_path = writer.save_note_article(r_date, note_fname, note_md, is_test=is_test)
        saved_paths.append(str(note_path))

        # 2. 構造化データの保存 (JSON)
        sim_data = {
            "target_date": r_date,
            "track_name": track,
            "race_num": formatted_num,
            "trials": trials,
            "prediction": pred_res
        }
        writer.save_prediction_json(r_date, f"{track}_{formatted_num}R_sim", sim_data, is_test=is_test)

    if not saved_paths:
        logging.warning("⚠️ シミュレーション対象のレースデータが見つかりませんでした。")

    return saved_paths