# main.py

import argparse
import sys
import logging
import json
import shutil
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
    """カンマ区切りの文字列をリストに変換する汎用関数"""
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
    """
    指定日付の出馬表JSON（data/shutuba/YYYY/MM/*.json）を最優先読み込みする
    """
    base_dir = Path("data_test/shutuba") if is_test else Path("data/shutuba")
    date_str = target_date or get_today_jst_str()

    json_files = []
    if base_dir.exists():
        json_files = list(base_dir.glob(f"**/{date_str}*.json"))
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

    # フォールバック: 過去のMarkdown形式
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
    """
    保存済みの出馬表データから同会場の全レース出馬表まとめMarkdown(ハルシネーションチェック用)を生成・保存する
    """
    target_date = target_date or get_today_jst_str()
    shutuba_races = load_shutuba_races(target_date, is_test=is_test)

    if not shutuba_races:
        logging.warning(f"⚠️ 対象日付 ({target_date}) の出馬表データが見つかりませんでした。")
        return []

    # 会場ごとにグループ化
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

def run_prediction_workflow(target_date: str, course_codes: list, race_nums: list, trials: int = 0, is_test: bool = False):
    """保存済みの出馬表データから自動予想Markdown(note用)を生成する"""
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

    logging.info(f"【予想自動生成】{len(shutuba_races)} 件の出馬表データを読み込み中...")

    generated_count = 0
    target_race_nums = [str(n).zfill(2) for n in race_nums] + [str(int(n)) for n in race_nums if str(n).isdigit()]

    for race_data in shutuba_races:
        try:
            track = str(race_data.get("race_track", ""))
            r_num = str(race_data.get("race_num", ""))

            if course_codes:
                track_code = NAME_TO_CODE.get(track, "")
                if track_code not in course_codes and track not in course_codes:
                    continue

            if race_nums and r_num not in target_race_nums:
                continue

            pred_res = predictor.predict_race(race_data, horse_master, mc_trials=0)
            if not pred_res:
                continue

            note_md = predictor.generate_note_markdown(pred_res)

            r_date = str(race_data.get("target_date", target_date))
            save_dir = out_dir / r_date / track
            save_dir.mkdir(parents=True, exist_ok=True)
            
            formatted_num = r_num.zfill(2)
            save_path = save_dir / f"{r_date}-{track}{formatted_num}R_prediction.md"

            with open(save_path, "w", encoding="utf-8") as fp:
                fp.write(note_md)

            logging.info(f"🎯 予想出力完了: {save_path}")
            generated_count += 1
        except Exception as e:
            logging.error(f"予想出力エラー ({race_data.get('race_id', '')}): {e}")

    logging.info(f"✅ 全 {generated_count} レースの予想Markdownを作成しました。 (出力先: {out_dir})")
    # ハルシネーションチェック用・同会場全レース出馬表まとめMarkdownの自動生成
    run_shutuba_summary_workflow(target_date, course_codes, race_nums, is_test=is_test)


def run_single_race_simulation_workflow(
    target_date: str,
    course_codes: list,
    race_nums: list,
    race_id: str = "",
    trials: int = 1000,
    is_test: bool = False
):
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

    target_race_nums = [str(n).zfill(2) for n in race_nums] + [str(int(n)) for n in race_nums if str(n).isdigit()]
    matched_races = []

    for race_data in shutuba_races:
        r_id = str(race_data.get("race_id", ""))
        track = str(race_data.get("race_track", ""))
        r_num = str(race_data.get("race_num", ""))

        if race_id and r_id == str(race_id):
            matched_races.append(race_data)
            break

        if course_codes:
            track_code = NAME_TO_CODE.get(track, "")
            if track_code not in course_codes and track not in course_codes:
                continue

        if race_nums and r_num not in target_race_nums:
            continue

        matched_races.append(race_data)

    if not matched_races:
        logging.warning(
            f"⚠️ 条件に合致するレースデータが見つかりませんでした "
            f"(日付: {target_date}, 会場: {course_codes}, レース番号: {race_nums}, race_id: {race_id})"
        )
        return

    logging.info(f"🎲 【単体モンテカルロシミュレーション実行】対象: {len(matched_races)} 件 / 試行回数: {trials:,}回")

    for race_data in matched_races:
        track = str(race_data.get("race_track", ""))
        r_num = str(race_data.get("race_num", ""))
        r_name = str(race_data.get("race_name", ""))

        logging.info(f"▶ 単体シミュレーション分析中: {track}{r_num}R {r_name} ({trials:,}回試行)...")

        pred_res = predictor.predict_race(race_data, horse_master, mc_trials=0)
        if not pred_res:
            continue

        note_md = predictor.generate_note_markdown(pred_res)

        r_date = str(race_data.get("target_date", target_date))
        save_dir = out_dir / r_date / track / "mc_predictions"
        save_dir.mkdir(parents=True, exist_ok=True)

        formatted_num = r_num.zfill(2)
        save_path = save_dir / f"{r_date}-{track}{formatted_num}R_mc_prediction.md"

        with open(save_path, "w", encoding="utf-8") as fp:
            fp.write(note_md)

        logging.info(f"🎯 モンテカルロシミュレーション予想レポートを出力しました: {save_path}")


def run_verification_workflow(target_date: str = "", is_test: bool = False):
    """スクレイピングを実行せず、既存の予想データとレース結果データから検証レポート(JRA/NAR別)のみを生成して保存する"""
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
        if found_dates:
            target_date = max(found_dates)
        else:
            target_date = get_yesterday_date()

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

    if not saved_paths:
        logging.warning(f"対象日付 ({target_date}) の検証可能データが存在しませんでした。")

    return saved_paths



def sync_data_to_test(target_date: str = "", copy_all_history: bool = True, src_dir: str = "data", dst_dir: str = "data_test") -> int:
    """
    data/ (本番環境) から data_test/ (テスト環境) に必要なデータ・ファイルを上書きコピー・同期する。
    """
    src_base = Path(src_dir)
    dst_base = Path(dst_dir)

    if not src_base.exists():
        logging.warning(f"⚠️ コピー元ディレクトリが存在しません: {src_base.resolve()}")
        return 0

    dst_base.mkdir(parents=True, exist_ok=True)
    copied_count = 0

    # 1. 競走馬マスターデータの同期 (data/horses/ -> data_test/horses/)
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
        logging.info(f"🐴 競走馬マスターデータを同期しました: {dst_horses}")

    # 2. 会場別プロトコルの同期 (data/protocols/ -> data_test/protocols/)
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
        logging.info(f"📋 会場プロトコルを同期しました: {dst_proto}")

    # 3. 出馬表 (shutuba) データの同期 (data/shutuba/ -> data_test/shutuba/)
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
        logging.info(f"📋 出馬表(shutuba)データを同期しました (対象日付: '{target_date or '全件'}'): {dst_shutuba}")

    # 4. レース結果 (results) データの同期 (data/results/ -> data_test/results/)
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
        logging.info(f"🏁 レース結果(results)データを同期しました (全履歴同期: {copy_all_history}): {dst_results}")

    # 5. 日付指定フォルダ (data/YYYYMMDD -> data_test/YYYYMMDD) の同期
    if target_date:
        src_date_dir = src_base / target_date
        dst_date_dir = dst_base / target_date
        if src_date_dir.exists():
            for f in src_date_dir.glob("**/*"):
                if f.is_file():
                    rel_path = f.relative_to(src_date_dir)
                    target_f = dst_date_dir / rel_path
                    target_f.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, target_f)
                    copied_count += 1
            logging.info(f"📂 日付フォルダ ({target_date}) を同期しました: {dst_date_dir}")

    logging.info(f"✅ data/ から data_test/ へのデータ同期が完了しました (合計 {copied_count} ファイル)")
    return copied_count


def main():
    parser = argparse.ArgumentParser(
        description="NetKeiba Data Collector: 開催日トップから指定条件のレースデータを取得し、AI・note用予想および単体レースシミュレーションを出力します。"
    )

    parser.add_argument("--date", type=str, default="", help="対象日 (YYYYMMDD). デフォルトは今日の日本時間")
    parser.add_argument("--course", type=parse_list_arg, default=[], help="会場コードまたは会場名のカンマ区切り (例: 05,東京 または 44,54)")
    parser.add_argument("--race_num", type=parse_list_arg, default=[], help="レース番号のカンマ区切り (例: 1,11)")
    parser.add_argument("--race_id", type=str, default="", help="対象レースIDの直接指定 (例: 202605050811)")
    parser.add_argument("--no-headless", action="store_false", dest="headless", help="ブラウザを表示して実行")
    parser.set_defaults(headless=True)

    parser.add_argument("--sim_race", action="store_true", dest="sim_race", help="単体レース（メインレース等）の高精度モンテカルロシミュレーションを実行")
    parser.set_defaults(sim_race=False)

    parser.add_argument("--trials", type=int, default=1000, help="モンテカルロシミュレーションの試行回数 (例: 1000, 5000, 10000. デフォルト: 1000)")

    parser.add_argument("--result", action="store_true", dest="result", help="レース結果を取得する場合こちらを設定")
    parser.set_defaults(result=False)

    parser.add_argument("--shutuba_md", action="store_true", dest="shutuba_md", help="同会場の全レース出馬表をまとめたハルシネーションチェック用Markdownを生成")
    parser.set_defaults(shutuba_md=False)
    parser.add_argument("--update_logic", action="store_true", dest="update_logic", help="予想ロジック(Markdown)の更新のみを実行")
    parser.set_defaults(update_logic=False)

    parser.add_argument("--predict", action="store_true", dest="predict", help="出馬表データから自動予想(note投稿用MD)を生成")
    parser.set_defaults(predict=False)

    parser.add_argument("--verify", action="store_true", dest="verify", help="既存の予想データとレース結果データから検証レポート(JRA/NAR別)のみを生成")
    parser.set_defaults(verify=False)

    parser.add_argument("--only_race", action="store_true", dest="only_race", help="出馬表のみ取得する場合指定")
    parser.set_defaults(only_race=False)

    parser.add_argument("--test", action="store_true", dest="test", help="データ取得テスト用のフォルダに保存")
    parser.add_argument("--sync_test", action="store_true", dest="sync_test", help="本データ (data/) からテスト環境 (data_test/) へ必要なデータを同期・上書きコピーします")
    parser.set_defaults(sync_test=False)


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
            logging.info("【テストデータ同期モード】data/ から data_test/ へ必要なデータを同期(上書きコピー)します...")
            sync_data_to_test(target_date=target_date)

        elif args.sim_race:
            logging.info(f"【単体シミュレーションモード】指定レースのモンテカルロ分析 ({args.trials:,}回試行) を開始します...")
            run_single_race_simulation_workflow(
                target_date, target_course_codes, args.race_num, race_id=args.race_id, trials=args.trials, is_test=args.test
            )

        elif args.shutuba_md:
            logging.info("【出馬表まとめ出力モード】同会場の全レース出馬表(ハルシネーションチェック用)を出力します...")
            run_shutuba_summary_workflow(target_date, target_course_codes, args.race_num, is_test=is_test if 'is_test' in locals() else args.test)

        elif args.verify:
            logging.info("【検証モード】既存の予想MDおよび結果JSONから検証レポート(JRA/NAR別)のみを出力します...")
            run_verification_workflow(target_date, is_test=args.test)

        elif args.predict:
            logging.info("【予想生成モード】出馬表データから印・評価スコア・買い目Markdownを自動生成します...")
            run_prediction_workflow(target_date, target_course_codes, args.race_num, trials=args.trials, is_test=args.test)

        elif args.update_logic:
            scraper = NkScraper(headless=args.headless)
            logging.info("【ロジック更新モード】既存の蓄積データから会場別予想プロトコルを更新します...")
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
        print("\nユーザーにより中断されました。")
        sys.exit(0)
    except Exception as e:
        print(f"致命的なエラーが発生しました: {e}")
        sys.exit(1)
    finally:
        if 'scraper' in locals():
            if hasattr(scraper, 'close'):
                scraper.close()
            if hasattr(scraper, 'fetcher') and hasattr(scraper.fetcher, 'client') and hasattr(scraper.fetcher.client, 'quit'):
                scraper.fetcher.client.quit()

if __name__ == "__main__":
    main()