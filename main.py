# main.py - NetKeiba Data Collector & Prediction Engine
import argparse
import sys
import logging
import json
import shutil
import os
import re
import concurrent.futures
from pathlib import Path
from datetime import datetime, timedelta, timezone

try:
    from src.constants.netkeibatag import JYO_NAME_MAP
except ImportError:
    from netkeibatag import JYO_NAME_MAP

try:
    from src.scraper import NkScraper
except ImportError:
    from scraper import NkScraper

try:
    from src.core.simulator import (
        SimulationEngine,
        RaceEvaluator,
        RacePredictor,
        PersonnelTrendAnalyzer,
        SimulationConfig,
    )
except ImportError:
    from simulator import (
        SimulationEngine,
        RaceEvaluator,
        RacePredictor,
        PersonnelTrendAnalyzer,
        SimulationConfig,
    )

try:
    from src.core.prediction_verifier import NkPredictionVerifier
except ImportError:
    from prediction_verifier import NkPredictionVerifier

try:
    from src.core.writer import NkWriter
except ImportError:
    from writer import NkWriter

try:
    from src.core.formatter import NkFormatter
except ImportError:
    from formatter import NkFormatter

try:
    from src.utils.date_utils import get_today_jst, get_yesterday_date
except ImportError:
    from date_utils import get_today_jst, get_yesterday_date


def parse_list_arg(arg):
    if not arg:
        return []
    return [item.strip() for item in arg.split(',')]


NAME_TO_CODE = {v: k for k, v in JYO_NAME_MAP.items()}


def convert_to_course_codes(input_list: list) -> list:
    clean_codes = []
    for item in input_list:
        item = item.strip()
        if item.isdigit():
            clean_codes.append(item.zfill(2))
        elif item in NAME_TO_CODE:
            clean_codes.append(NAME_TO_CODE[item])
        else:
            print(f"Warning: 会場名 '{item}' が見つかりません。")
    return clean_codes


def get_today_jst_str() -> str:
    return datetime.now(timezone(timedelta(hours=9), 'JST')).strftime('%Y%m%d')


def normalize_date_format(date_val) -> str:
    if not date_val:
        return ""
    if isinstance(date_val, str) and len(date_val) == 8 and date_val.isdigit():
        return date_val
    if isinstance(date_val, datetime):
        return date_val.strftime('%Y%m%d')
    date_str = str(date_val).strip()
    return "".join(filter(str.isdigit, date_str))


def load_shutuba_races(target_date: str, is_test: bool = False) -> list:
    base_dir = Path("data_test/shutuba") if is_test else Path("data/shutuba")
    date_str = target_date or get_today_jst_str()

    json_files = []
    if base_dir.exists():
        json_files = list(base_dir.glob(f"**/*{date_str}*.json"))
        if not json_files:
            json_files = list(base_dir.glob("**/*.json"))

    races = []
    for f in sorted(json_files):
        try:
            with open(f, "r", encoding="utf-8") as fp:
                j_data = json.load(fp)
                if str(j_data.get("target_date", "")) == date_str or not target_date:
                    races.append(j_data)
        except Exception as e:
            logging.error(f"出馬表JSONパースエラー ({f}): {e}")

    if not races:
        md_base = Path("data_test") if is_test else Path("data")
        date_dir = md_base / date_str
        md_files = list(date_dir.glob("**/*00_race_overview.md")) if date_dir.exists() else []
        for f in sorted(md_files):
            try:
                with open(f, "r", encoding="utf-8") as fp:
                    content = fp.read()
                r_data = RacePredictor.parse_shutuba_markdown(content)
                if r_data and r_data.get("results"):
                    races.append(r_data)
            except Exception:
                pass

    return races


def run_shutuba_summary_workflow(
    target_date: str,
    course_codes: list,
    race_nums: list = None,
    is_test: bool = False
) -> list:
    target_date = target_date or get_today_jst_str()
    shutuba_races = load_shutuba_races(target_date, is_test=is_test)

    if not shutuba_races:
        logging.warning(f"⚠️ 対象日付 ({target_date}) の出馬表データが見つかりませんでした。")
        return []

    venue_races = {}
    for race_data in shutuba_races:
        track = str(race_data.get("race_track", ""))
        if not track:
            continue

        if course_codes:
            track_code = NAME_TO_CODE.get(track, "")
            if track_code not in course_codes and track not in course_codes:
                continue

        if track not in venue_races:
            venue_races[track] = []
        venue_races[track].append(race_data)

    formatter = NkFormatter()
    writer = NkWriter(base_dir="data_test" if is_test else "data")
    saved_paths = []

    for venue_name, r_list in venue_races.items():
        try:
            summary_md = formatter.generate_venue_shutuba_summary_markdown(target_date, venue_name, r_list)
            save_path = writer.save_shutuba_summary_markdown(target_date, venue_name, summary_md, is_test=is_test)
            logging.info(f"📋 【ハルシネーションチェック用出馬表まとめ】出力完了: {save_path}")
            saved_paths.append(save_path)
        except Exception as e:
            logging.error(f"出馬表まとめMarkdown生成エラー ({venue_name}): {e}")

    return saved_paths


def _predict_single_race_job(args):
    race_data, horse_master, predictor, out_dir, target_date, trials = args
    try:
        track = str(race_data.get("race_track", ""))
        r_num = str(race_data.get("race_num", ""))
        pred_res = predictor.predict_race(race_data, horse_master, mc_trials=trials)
        if not pred_res:
            return None

        note_md = predictor.generate_note_markdown(pred_res)
        r_date = str(race_data.get("target_date", target_date))
        save_dir = (out_dir / r_date / track / "mc_predictions") if trials > 0 else (out_dir / r_date / track)
        save_dir.mkdir(parents=True, exist_ok=True)
        formatted_num = r_num.zfill(2)
        save_path = save_dir / f"{r_date}-{track}{formatted_num}R_prediction.md"

        with open(save_path, "w", encoding="utf-8") as fp:
            fp.write(note_md)

        logging.info(f"🎯 予想出力完了: {save_path}")
        return str(save_path)
    except Exception as e:
        logging.error(f"予想出力エラー ({race_data.get('race_id', '')}): {e}")
        return None


def run_prediction_workflow(target_date: str, course_codes: list, race_nums: list, trials: int = 0, is_test: bool = False):
    target_date = target_date or get_today_jst_str()
    results_dir = Path("data_test/results") if is_test else Path("data/results")
    horses_dir = Path("data_test/horses") if is_test else Path("data/horses")
    out_dir = Path("data_test/predictions") if is_test else Path("data/predictions")

    sim_engine = SimulationEngine(results_dir=str(results_dir), horses_dir=str(horses_dir))
    all_races = sim_engine.load_all_races()
    horse_master = sim_engine.load_horse_master()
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

    max_workers = min(os.cpu_count() or 4, len(jobs) or 1)
    if max_workers > 1 and len(jobs) >= 2:
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as executor:
            res_list = list(executor.map(_predict_single_race_job, jobs))
            generated_count = sum(1 for r in res_list if r)
    else:
        for job in jobs:
            res = _predict_single_race_job(job)
            if res:
                generated_count += 1

    logging.info(f"✅ 全 {generated_count} レースの予想Markdownを作成しました。 (出力先: {out_dir})")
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
    horse_master = sim_engine.load_horse_master()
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


def sync_data_to_test(target_date: str = "", copy_all_history: bool = True, src_dir: str = "data", dst_dir: str = "data_test") -> int:
    src_base = Path(src_dir)
    dst_base = Path(dst_dir)

    if not src_base.exists():
        logging.warning(f"⚠️ コピー元ディレクトリが存在しません: {src_base.resolve()}")
        return 0

    dst_base.mkdir(parents=True, exist_ok=True)
    copied_count = 0

    src_horses = src_base / "horses"
    dst_horses = dst_base / "horses"
    if src_horses.exists():
        dst_horses.mkdir(parents=True, exist_ok=True)
        for f in src_horses.glob("**/*.json"):
            if f.is_file():
                rel_path = f.relative_to(src_horses)
                target_f = dst_horses / rel_path
                target_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, target_f)
                copied_count += 1

    src_proto = src_base / "protocols"
    dst_proto = dst_base / "protocols"
    if src_proto.exists():
        dst_proto.mkdir(parents=True, exist_ok=True)
        for f in src_proto.glob("**/*"):
            if f.is_file():
                rel_path = f.relative_to(src_proto)
                target_f = dst_proto / rel_path
                target_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, target_f)
                copied_count += 1

    src_shutuba = src_base / "shutuba"
    dst_shutuba = dst_base / "shutuba"
    if src_shutuba.exists():
        dst_shutuba.mkdir(parents=True, exist_ok=True)
        pattern = f"**/*{target_date}*.json" if target_date else "**/*.json"
        for f in src_shutuba.glob(pattern):
            if f.is_file():
                rel_path = f.relative_to(src_shutuba)
                target_f = dst_shutuba / rel_path
                target_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, target_f)
                copied_count += 1

    src_results = src_base / "results"
    dst_results = dst_base / "results"
    if src_results.exists():
        dst_results.mkdir(parents=True, exist_ok=True)
        pattern = "**/*.json" if (copy_all_history or not target_date) else f"**/*{target_date}*.json"
        for f in src_results.glob(pattern):
            if f.is_file():
                rel_path = f.relative_to(src_results)
                target_f = dst_results / rel_path
                target_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, target_f)
                copied_count += 1

    logging.info(f"✅ data/ から data_test/ へのデータ同期が完了しました (合計 {copied_count} ファイル)")
    return copied_count


def run_filtered_backtest_workflow(is_test: bool = False) -> list:
    """
    オッズフィルターおよび勝負度サマリー（軸信頼度）による過去レース絞り込みバックテスト検証レポートを生成・保存する
    """
    results_dir = Path("data_test/results") if is_test else Path("data/results")
    horses_dir = Path("data_test/horses") if is_test else Path("data/horses")
    base_dir = "data_test" if is_test else "data"

    sim_engine = SimulationEngine(results_dir=str(results_dir), horses_dir=str(horses_dir))
    all_races = sim_engine.load_all_races()

    if not all_races:
        logging.warning("⚠️ バックテスト対象の過去レース結果データが存在しません。")
        return []

    logging.info(f"【絞り込みバックテスト】全 {len(all_races)} 件の過去レース結果からオッズ・軸信頼度絞り込み検証を開始します...")

    comp_result = sim_engine.run_filtered_comparison_backtest(races_list=all_races)
    report_md = sim_engine.format_filtered_simulation_markdown(comp_result)

    writer = NkWriter(base_dir=base_dir)
    target_date = get_today_jst_str()
    filename = f"filtered_backtest_report_{target_date}.md"
    save_path = writer.save_as_markdown(target_date, "reports", filename, report_md, is_test=is_test)
    logging.info(f"📊 【絞り込みバックテストレポート】出力完了: {save_path}")
    return [save_path]


def run_verification_workflow(target_date: str = "", is_test: bool = False):
    base_dir = "data_test" if is_test else "data"
    if not target_date:
        results_dir = Path(base_dir) / "results"
        found_dates = []
        if results_dir.exists():
            for json_file in results_dir.glob("**/*.json"):
                try:
                    with open(json_file, "r", encoding="utf-8") as fp:
                        data = json.load(fp)
                        d = str(data.get("target_date", ""))
                        if d and len(d) == 8 and d.isdigit():
                            found_dates.append(d)
                except Exception:
                    pass
        target_date = max(found_dates) if found_dates else get_yesterday_date()

    logging.info(f"【予想検証モード】対象日付 ({target_date}) の予想と結果の照合を開始します...")
    verifier = NkPredictionVerifier(base_dir=base_dir, test_base_dir="data_test")
    writer = NkWriter(base_dir=base_dir)

    saved_paths = []
    for cat in ["JRA", "NAR"]:
        verification_md = verifier.generate_verification_report(target_date, category=cat, is_test=is_test)
        if "⚠️" not in verification_md:
            verif_filename = f"prediction_verification_{cat}_{target_date}.md"
            save_path = writer.save_as_markdown(target_date, "reports", verif_filename, verification_md, is_test=is_test)
            logging.info(f"✅ 検証レポート({cat})を出力しました: {save_path}")
            saved_paths.append(save_path)

    # 絞り込みバックテストレポートの自動生成も同時に実行
    try:
        filter_paths = run_filtered_backtest_workflow(is_test=is_test)
        saved_paths.extend(filter_paths)
    except Exception as e:
        logging.error(f"絞り込みバックテストレポート生成エラー: {e}")

    if not saved_paths:
        logging.warning(f"対象日付 ({target_date}) の検証可能データが存在しませんでした。")

    return saved_paths


def main():
    parser = argparse.ArgumentParser(
        description="NetKeiba Data Collector & Prediction Engine"
    )

    parser.add_argument("--date", type=str, default="", help="対象日 (YYYYMMDD)")
    parser.add_argument("--course", type=parse_list_arg, default=[], help="会場コードまたは会場名")
    parser.add_argument("--race_num", type=parse_list_arg, default=[], help="レース番号")
    parser.add_argument("--race_id", type=str, default="", help="対象レースID")
    parser.add_argument("--no-headless", action="store_false", dest="headless", help="ブラウザを表示して実行")
    parser.set_defaults(headless=True)

    parser.add_argument("--sim_race", action="store_true", dest="sim_race", help="単体レースシミュレーション")
    parser.set_defaults(sim_race=False)
    parser.add_argument("--trials", type=int, default=1000, help="試行回数")

    parser.add_argument("--result", action="store_true", dest="result", help="レース結果取得")
    parser.set_defaults(result=False)

    parser.add_argument("--shutuba_md", action="store_true", dest="shutuba_md", help="出馬表まとめMD出力")
    parser.set_defaults(shutuba_md=False)

    parser.add_argument("--update_logic", action="store_true", dest="update_logic", help="予想ロジックプロトコル更新")
    parser.set_defaults(update_logic=False)

    parser.add_argument("--predict", action="store_true", dest="predict", help="自動予想MD生成")
    parser.set_defaults(predict=False)

    parser.add_argument("--verify", action="store_true", dest="verify", help="検証レポート生成")
    parser.set_defaults(verify=False)

    parser.add_argument("--filter_backtest", action="store_true", dest="filter_backtest", help="オッズ＆勝負度サマリー絞り込みバックテスト検証レポートを生成")
    parser.set_defaults(filter_backtest=False)

    parser.add_argument("--sync_test", action="store_true", dest="sync_test", help="dataからdata_testへ同期")
    parser.set_defaults(sync_test=False)

    parser.add_argument("--test", action="store_true", dest="test", help="テストフォルダ使用")

    parser.add_argument('--log', default='INFO', choices=['DEBUG', 'INFO', 'WARNING', 'ERROR'], help='ログレベル')
    args = parser.parse_args()

    logging.basicConfig(
        level=args.log,
        format='%(asctime)s [%(levelname)s][%(funcName)s][%(lineno)d] %(name)s: %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    target_date = normalize_date_format(args.date)
    target_course_codes = convert_to_course_codes(args.course)

    try:
        if args.sync_test:
            logging.info("【データ同期モード】data/ から data_test/ へ必要データを同期します...")
            sync_data_to_test(target_date=target_date, is_test=True)

        elif args.filter_backtest:
            logging.info("【絞り込みバックテストモード】オッズ＆軸信頼度による比較検証レポートを出力します...")
            run_filtered_backtest_workflow(is_test=args.test)

        elif args.shutuba_md:
            logging.info("【出馬表まとめ出力モード】出馬表まとめを出力します...")
            run_shutuba_summary_workflow(target_date, target_course_codes, args.race_num, is_test=args.test)

        elif args.verify:
            logging.info("【検証モード】検証レポートを出力します...")
            run_verification_workflow(target_date, is_test=args.test)

        elif args.predict:
            logging.info("【予想生成モード】自動予想Markdownを生成します...")
            run_prediction_workflow(target_date, target_course_codes, args.race_num, trials=args.trials, is_test=args.test)

        elif args.sim_race:
            logging.info(f"【単体レースシミュレーションモード】モンテカルロ試行 ({args.trials}回) を実行します...")
            run_single_race_simulation_workflow(
                target_date=target_date,
                course_codes=target_course_codes,
                race_nums=args.race_num,
                race_id=args.race_id,
                trials=args.trials,
                is_test=args.test
            )

        elif args.update_logic:
            scraper = NkScraper(headless=args.headless)
            logging.info("【ロジック更新モード】既存蓄積データから会場別予想プロトコルを更新します...")
            saved_paths = scraper.update_logic_protocols(target_date=target_date, is_test=args.test)
            for venue, path in saved_paths.items():
                logging.info(f"プロトコル作成完了 ({venue}): {path}")

        elif args.result:
            scraper = NkScraper(headless=args.headless)
            scraper.scraping_results(
                input_date=target_date,
                course_filter=target_course_codes,
                race_num_filter=args.race_num,
                is_test=args.test,
            )
        else:
            scraper = NkScraper(headless=args.headless)
            scraper.scraping_races(
                input_date=target_date,
                course_filter=target_course_codes,
                race_num_filter=args.race_num,
                is_test=args.test,
            )
            logging.info("【自動予想実行】出馬表取得完了に伴い、自動予想Markdownを出力します...")
            run_prediction_workflow(target_date, target_course_codes, args.race_num, trials=args.trials, is_test=args.test)

    except KeyboardInterrupt:
        print("ユーザーにより中断されました。")
        sys.exit(0)
    except Exception as e:
        print(f"致命的なエラーが発生しました: {e}")
        sys.exit(1)
    finally:
        if 'scraper' in locals():
            if hasattr(scraper, 'close'):
                scraper.close()


if __name__ == "__main__":
    main()
