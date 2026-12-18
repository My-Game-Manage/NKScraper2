# main.py - NetKeiba Data Collector & Prediction Engine
import argparse
import logging
import sys
from datetime import datetime

from src.constants.netkeibatag import JYO_NAME_MAP

from src.client.scraper import NkScraper
from src.client.all_html_dump import BlockedAccessError

from src.workflows.prediction_workflow import (
    run_prediction_workflow,
    run_single_race_simulation_workflow,
)
from src.workflows.summary_workflow import (
    run_shutuba_summary_workflow,
    sync_data_to_test,
)
from src.workflows.verification_workflow import (
    run_filtered_backtest_workflow,
    run_verification_workflow,
)

from src.core.reporting.generate_personnel_report import generate_daily_personnel_reports


NAME_TO_CODE = {v: k for k, v in JYO_NAME_MAP.items()}


def parse_list_arg(arg: str) -> list:
    """カンマ区切りの文字列引数をリストにパースする"""
    if not arg:
        return []
    return [item.strip() for item in arg.split(',')]


def convert_to_course_codes(input_list: list) -> list:
    """会場名または数字コードを正規化された2桁のコースコードリストに変換する"""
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


def normalize_date_format(date_val) -> str:
    """日付文字列またはdatetimeオブジェクトをYYYYMMDD形式に正規化する"""
    if not date_val:
        return ""
    if isinstance(date_val, str) and len(date_val) == 8 and date_val.isdigit():
        return date_val
    if isinstance(date_val, datetime):
        return date_val.strftime('%Y%m%d')
    date_str = str(date_val).strip()
    return "".join(filter(str.isdigit, date_str))


def build_arg_parser() -> argparse.ArgumentParser:
    """CLIコマンドライン引数パーサーを構築する"""
    parser = argparse.ArgumentParser(
        description="NetKeiba Data Collector & Prediction Engine"
    )

    parser.add_argument("--date", type=str, default="", help="対象日 (YYYYMMDD)")
    parser.add_argument("--course", type=parse_list_arg, default=[], help="会場コードまたは会場名")
    parser.add_argument("--race_num", type=parse_list_arg, default=[], help="レース番号 (例: 1 または 1,2,3)")
    parser.add_argument("--race_id", type=str, default="", help="対象レースID (手動指定取得モード: 1レース目ID等)")
    parser.add_argument("--no-headless", action="store_false", dest="headless", help="ブラウザを表示して実行")
    parser.set_defaults(headless=True)

    parser.add_argument("--sim_race", action="store_true", dest="sim_race", help="単体レースシミュレーション")
    parser.set_defaults(sim_race=False)
    parser.add_argument("--trials", type=int, default=None, help="試行回数 (指定なしの場合、通常予想は0、シミュレーションは1000)")

    parser.add_argument("--result", action="store_true", dest="result", help="レース結果取得")
    parser.set_defaults(result=False)

    # 🌟 追加: 出馬表のみ軽量取得モード
    parser.add_argument("--shutuba_only", action="store_true", dest="shutuba_only", help="馬詳細のWeb取得を行わず、出馬表のみを高速取得")
    parser.set_defaults(shutuba_only=False)

    parser.add_argument("--shutuba_md", action="store_true", dest="shutuba_md", help="出馬表まとめMD出力")
    parser.set_defaults(shutuba_md=False)

    # 当日直前データ更新モード
    parser.add_argument("--update_shutuba", action="store_true", dest="update_shutuba", help="出馬表の直前情報（天候・馬場・馬体重・増減等）のみを上書き更新")
    parser.set_defaults(update_shutuba=False)

    parser.add_argument("--update_logic", action="store_true", dest="update_logic", help="予想ロジックプロトコル更新")
    parser.set_defaults(update_logic=False)

    parser.add_argument("--generate_reports", action="store_true", dest="generate_reports", help="人事分析＆動的マスタ生成")
    parser.set_defaults(generate_reports=False)

    parser.add_argument("--predict", action="store_true", dest="predict", help="自動予想MD生成")
    parser.set_defaults(predict=False)

    parser.add_argument("--verify", action="store_true", dest="verify", help="検証レポート生成 (標準検証 + note用検証 + 取りこぼし1番人気馬分析)")
    parser.add_argument("--with-maintenance", action="store_true", dest="with_maintenance", help="--verify時にブレンド重み更新・人事マスタ生成・券種マトリクス更新も併せて実行")
    parser.set_defaults(verify=False)

    parser.add_argument("--analyze_missed", action="store_true", dest="analyze_missed", help="取りこぼし1番人気馬（1番人気1着＆AI低評価）の要因分析レポートを生成")
    parser.set_defaults(analyze_missed=False)

    parser.add_argument("--filter_backtest", action="store_true", dest="filter_backtest", help="オッズ＆勝負度サマリー絞り込みバックテスト検証レポートを生成")
    parser.set_defaults(filter_backtest=False)

    parser.add_argument("--optimize_matrix", action="store_true", dest="optimize_matrix", help="条件別・最適券種マトリクス分析＆JSON/MDレポートを自動生成")
    parser.set_defaults(optimize_matrix=False)

    parser.add_argument("--sync_test", action="store_true", dest="sync_test", help="dataからdata_testへ同期")
    parser.set_defaults(sync_test=False)

    parser.add_argument("--test", action="store_true", dest="test", help="テストフォルダ使用")

    parser.add_argument('--log', default='INFO', choices=['DEBUG', 'INFO', 'WARNING', 'ERROR'], help='ログレベル')
    return parser


def main():
    parser = build_arg_parser()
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
            sync_data_to_test(target_date=target_date)

        elif args.optimize_matrix:
            logging.info("【最適券種マトリクス分析モード】過去データから条件別最高回収率(ROI)の最適券種マトリクスを抽出生成します...")
            from src.core.simulator.venue_ticket_optimizer import VenueTicketOptimizer
            from src.utils.date_utils import get_today_jst

            today_str = target_date or get_today_jst()
            base_d = "data_test" if args.test else "data"

            optimizer = VenueTicketOptimizer(base_dir=base_d)
            analysis_result = optimizer.run_optimization_analysis()

            # 新出力設計に合わせた保存パス指定
            json_target = f"{base_d}/venue_ticket_matrix.json"
            md_dir = f"{base_d}/note_articles/{today_str}" if today_str else f"{base_d}/note_articles"
            md_target = f"{md_dir}/venue_ticket_matrix_report.md"

            j_file, m_file = optimizer.save_results(
                analysis_result,
                json_path=json_target,
                md_path=md_target
            )
            logging.info(f"✅ 最適券種マトリクス出力完了:\n  ・JSON(蓄積): {j_file}\n  ・Report(note用): {m_file}")

        elif args.generate_reports:
            logging.info("【人事レポート・動的マスタ生成モード】騎手・厩舎の分析レポートおよび動的マスタを生成します...")
            if generate_daily_personnel_reports is not None:
                generate_daily_personnel_reports(target_date, is_test=args.test)
            else:
                logging.error("generate_daily_personnel_reports モジュールが読み込めませんでした。")

        elif args.filter_backtest:
            logging.info("【絞り込みバックテストモード】オッズ＆軸信頼度による比較検証レポートを出力します...")
            run_filtered_backtest_workflow(is_test=args.test)

        elif args.shutuba_md:
            logging.info("【出馬表まとめ出力モード】出馬表まとめを出力します...")
            run_shutuba_summary_workflow(target_date, target_course_codes, args.race_num, is_test=args.test)

        elif args.update_shutuba:
            scraper = NkScraper(headless=args.headless)
            if args.race_id:
                logging.info(f"【手動直前データ更新モード】指定レースID ({args.race_id}) の出馬表（天候・馬場・馬体重）を更新します...")
            else:
                logging.info("【自動直前データ更新モード】指定日付/会場の出馬表（天候・馬場・馬体重）を更新します...")

            scraper.update_shutuba_races(
                input_date=target_date,
                course_filter=target_course_codes,
                race_num_filter=args.race_num,
                race_id=args.race_id,
                is_test=args.test,
            )

        elif args.verify or args.analyze_missed:
            logging.info("【検証＆取りこぼし分析モード】検証レポートおよび取りこぼし1番人気馬要因分析レポートを出力します...")
            run_verification_workflow(target_date, is_test=args.test)
            if args.with_maintenance:
                import subprocess, sys
                logging.info("【メンテナンス】ブレンド重み更新")
                subprocess.run([sys.executable, "tools/train_blend_model.py"], check=False)
                logging.info("【メンテナンス】人事レポート・動的マスタ生成")
                if generate_daily_personnel_reports is not None:
                    generate_daily_personnel_reports(target_date, is_test=args.test)
                logging.info("【メンテナンス】最適券種マトリクス更新")
                from src.core.simulator.venue_ticket_optimizer import VenueTicketOptimizer
                from src.utils.date_utils import get_today_jst
                base_d = "data_test" if args.test else "data"
                optimizer = VenueTicketOptimizer(base_dir=base_d)
                optimizer.save_results(optimizer.run_optimization_analysis(),
                    json_path=f"{base_d}/venue_ticket_matrix.json",
                    md_path=f"{base_d}/venue_ticket_matrix_report.md")

        elif args.predict:
            logging.info("【予想生成モード】自動予想Markdownを生成します...")
            trials = args.trials if args.trials is not None else 0
            run_prediction_workflow(target_date, target_course_codes, args.race_num, trials=trials, is_test=args.test)

        elif args.sim_race:
            trials = args.trials if args.trials is not None else 1000
            logging.info(f"【単体レースシミュレーションモード】モンテカルロ試行 ({trials}回) を実行します...")
            run_single_race_simulation_workflow(
                target_date=target_date,
                course_codes=target_course_codes,
                race_nums=args.race_num,
                race_id=args.race_id,
                trials=trials,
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
            if args.race_id:
                logging.info(f"【手動結果取得モード】指定レースID ({args.race_id}) から12レース分の結果を順次取得します...")
            else:
                logging.info("【自動結果取得モード】指定日付/会場のレース結果を取得します...")
            scraper.scraping_results(
                input_date=target_date,
                course_filter=target_course_codes,
                race_num_filter=args.race_num,
                race_id=args.race_id,
                is_test=args.test,
            )
        else:
            scraper = NkScraper(headless=args.headless)
            if args.race_id:
                logging.info(f"【手動出馬表取得モード】指定レースID ({args.race_id}) から12レース分の出馬表を順次取得します...")
            scraper.scraping_races(
                input_date=target_date,
                course_filter=target_course_codes,
                race_num_filter=args.race_num,
                race_id=args.race_id,
                is_test=args.test,
                shutuba_only=args.shutuba_only,  # 🌟 追加
            )
            logging.info("【自動予想実行】出馬表取得完了に伴い、自動予想Markdownを出力します...")
            trials = args.trials if args.trials is not None else 0
            run_prediction_workflow(target_date, target_course_codes, args.race_num, trials=trials, is_test=args.test)

    except BlockedAccessError as e:
        print(f"🚨 アクセス制限を検知したため停止しました: {e}")
        print("時間をおいてから再実行してください。取得済みデータはそのまま残ります。")
        sys.exit(2)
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
