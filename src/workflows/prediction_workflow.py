# src/workflows/prediction_workflow.py
import concurrent.futures
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    from src.constants.netkeibatag import JYO_NAME_MAP
except ImportError:
    from netkeibatag import JYO_NAME_MAP

try:
    from src.core.simulator import (
        PersonnelTrendAnalyzer,
        RaceEvaluator,
        RacePredictor,
        SimulationConfig,
        SimulationEngine,
    )
except ImportError:
    try:
        from simulator import (
            PersonnelTrendAnalyzer,
            RaceEvaluator,
            RacePredictor,
            SimulationConfig,
            SimulationEngine,
        )
    except ImportError:
        from bias_analyzer import PersonnelTrendAnalyzer
        from evaluator import RaceEvaluator
        from predictor import RacePredictor
        from config import SimulationConfig
        from backtest_engine import SimulationEngine

try:
    from src.core.reporting.note_generator import generate_note_prediction_articles
except ImportError:
    try:
        from note_generator import generate_note_prediction_articles
    except ImportError:
        generate_note_prediction_articles = None

try:
    from src.workflows.summary_workflow import load_shutuba_races, run_shutuba_summary_workflow
except ImportError:
    from summary_workflow import load_shutuba_races, run_shutuba_summary_workflow

NAME_TO_CODE = {v: k for k, v in JYO_NAME_MAP.items()}


def get_today_jst_str() -> str:
    return datetime.now(timezone(timedelta(hours=9), 'JST')).strftime('%Y%m%d')


def _predict_single_race_job(args):
    """単一レース予想並列処理ジョブ"""
    race_data, horse_master, predictor, out_dir, target_date, trials = args
    try:
        track = str(race_data.get("race_track", ""))
        r_num = str(race_data.get("race_num", ""))
        pred_res = predictor.predict_race(race_data, horse_master, mc_trials=trials)
        if not pred_res:
            return None, None

        note_md = predictor.generate_note_markdown(pred_res)
        r_date = str(race_data.get("target_date", target_date))
        save_dir = (out_dir / r_date / track / "mc_predictions") if trials > 0 else (out_dir / r_date / track)
        save_dir.mkdir(parents=True, exist_ok=True)
        formatted_num = r_num.zfill(2)
        save_path = save_dir / f"{r_date}-{track}{formatted_num}R_prediction.md"

        with open(save_path, "w", encoding="utf-8") as fp:
            fp.write(note_md)

        logging.info(f"🎯 個別予想出力完了: {save_path}")
        return str(save_path), pred_res
    except Exception as e:
        logging.error(f"予想出力エラー ({race_data.get('race_id', '')}): {e}")
        return None, None


def run_prediction_workflow(target_date: str, course_codes: list, race_nums: list, trials: int = 0, is_test: bool = False):
    """全レース・指定条件での予想自動生成ワークフロー (個別予想 + note投稿用統合記事自動生成)"""
    target_date = target_date or get_today_jst_str()
    results_dir = Path("data_test/results") if is_test else Path("data/results")
    horses_dir = Path("data_test/horses") if is_test else Path("data/horses")
    out_dir = Path("data_test/predictions") if is_test else Path("data/predictions")
    note_articles_dir = Path("data_test/note_articles") if is_test else Path("data/note_articles")

    sim_engine = SimulationEngine(results_dir=str(results_dir), horses_dir=str(horses_dir))
    all_races = sim_engine.load_all_races()
    horse_master = sim_engine.load_horse_master(force_reload=True)
    j_prof, t_prof = PersonnelTrendAnalyzer.extract_profiles_from_races(all_races)

    evaluator = RaceEvaluator(SimulationConfig(), jockey_profiles=j_prof, trainer_profiles=t_prof, empirical_races=all_races, results_dir=results_dir)
    predictor = RacePredictor(evaluator)

    shutuba_races = load_shutuba_races(target_date, is_test=is_test)

    logging.info(f"【予想自動生成】{len(shutuba_races)} 件の出馬表データを並列処理中...")

    target_race_nums = [str(n).zfill(2) for n in race_nums] + [str(int(n)) for n in race_nums if str(n).isdigit()]
    filtered_races = []

    for race_data in shutuba_races:
        track = str(race_data.get("race_track", ""))
        r_num = str(race_data.get("race_num", ""))

        if course_codes:
            track_code = NAME_TO_CODE.get(track, "")
            if track_code not in course_codes and track not in course_codes:
                continue

        if race_nums and r_num not in target_race_nums:
            continue

        filtered_races.append(race_data)

    jobs = [(r, horse_master, predictor, out_dir, target_date, trials) for r in filtered_races]
    generated_count = 0
    all_pred_results = []

    max_workers = min(os.cpu_count() or 4, len(jobs) or 1)
    if max_workers > 1 and len(jobs) >= 2:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            res_list = list(executor.map(_predict_single_race_job, jobs))
            for save_path, pred_res in res_list:
                if save_path and pred_res:
                    generated_count += 1
                    all_pred_results.append(pred_res)
    else:
        for job in jobs:
            save_path, pred_res = _predict_single_race_job(job)
            if save_path and pred_res:
                generated_count += 1
                all_pred_results.append(pred_res)

    logging.info(f"✅ 全 {generated_count} レースの個別予想Markdownを作成しました。 (出力先: {out_dir})")

    # note投稿用統合記事の自動生成 (パターンB)
    if generate_note_prediction_articles is not None and all_pred_results:
        track_preds_map = {}
        for pr in all_pred_results:
            tr = str(pr.get("race_info", {}).get("race_track", "その他"))
            if tr not in track_preds_map:
                track_preds_map[tr] = []
            track_preds_map[tr].append(pr)

        note_article_paths = []
        for track_name, p_list in track_preds_map.items():
            articles = generate_note_prediction_articles(target_date, track_name, p_list)
            for art in articles:
                fname = art["filename"]
                content = art["content"]

                # 1. data/note_articles/{target_date}/ に保存
                note_dir = note_articles_dir / target_date
                note_dir.mkdir(parents=True, exist_ok=True)
                note_path = note_dir / fname
                with open(note_path, "w", encoding="utf-8") as fp:
                    fp.write(content)

                # 2. data/predictions/{target_date}/{track_name}/ にも保存
                track_pred_dir = out_dir / target_date / track_name
                track_pred_dir.mkdir(parents=True, exist_ok=True)
                alt_path = track_pred_dir / fname
                with open(alt_path, "w", encoding="utf-8") as fp:
                    fp.write(content)

                logging.info(f"📝 note投稿用予想記事を作成しました ({art['type']}): {note_path}")
                note_article_paths.append(str(note_path))

    run_shutuba_summary_workflow(target_date, course_codes, race_nums, is_test=is_test)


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
    out_dir = Path("data_test/predictions") if is_test else Path("data/predictions")

    sim_engine = SimulationEngine(results_dir=str(results_dir), horses_dir=str(horses_dir))
    all_races = sim_engine.load_all_races()
    horse_master = sim_engine.load_horse_master(force_reload=True)
    j_prof, t_prof = PersonnelTrendAnalyzer.extract_profiles_from_races(all_races)

    evaluator = RaceEvaluator(SimulationConfig(), jockey_profiles=j_prof, trainer_profiles=t_prof, empirical_races=all_races, results_dir=results_dir)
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

        note_md = predictor.generate_note_markdown(pred_res)
        r_date = str(race_data.get("target_date", target_date))
        save_dir = (out_dir / r_date / track / "mc_predictions") if trials > 0 else (out_dir / r_date / track)
        save_dir.mkdir(parents=True, exist_ok=True)
        formatted_num = r_num.zfill(2)
        save_path = save_dir / f"{r_date}-{track}{formatted_num}R_sim_prediction.md"

        with open(save_path, "w", encoding="utf-8") as fp:
            fp.write(note_md)

        logging.info(f"🎯 モンテカルロシミュレーション予想完了: {save_path}")
        saved_paths.append(str(save_path))

    if not saved_paths:
        logging.warning("⚠️ シミュレーション対象のレースデータが見つかりませんでした。")

    return saved_paths
