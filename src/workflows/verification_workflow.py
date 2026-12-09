# src/workflows/verification_workflow.py
import json
import logging
from pathlib import Path

try:
    from src.core.verification.prediction_verifier import NkPredictionVerifier
    from src.core.simulator import SimulationEngine
    from src.core.reporting.writer import NkWriter
    from src.utils.date_utils import get_today_jst, get_yesterday_date
except ImportError:
    try:
        from prediction_verifier import NkPredictionVerifier
        from simulator import SimulationEngine
        from writer import NkWriter
        from date_utils import get_today_jst, get_yesterday_date
    except ImportError:
        try:
            from prediction_verifier import NkPredictionVerifier
            from backtest_engine import SimulationEngine
            from writer import NkWriter
            from date_utils import get_today_jst, get_yesterday_date
        except ImportError:
            NkPredictionVerifier = None
            SimulationEngine = None
            NkWriter = None
            get_today_jst = lambda: "20261207"
            get_yesterday_date = lambda: "20261206"


def run_filtered_backtest_workflow(is_test: bool = False) -> list:
    """
    オッズフィルターおよび勝負度サマリー（軸信頼度）による過去レース絞り込みバックテスト検証レポートを生成・保存する
    """
    results_dir = Path("data_test/results") if is_test else Path("data/results")
    horses_dir = Path("data_test/horses") if is_test else Path("data/horses")
    base_dir = "data_test" if is_test else "data"

    if not SimulationEngine or not NkWriter:
        logging.error("SimulationEngine または NkWriter モジュールを読み込めませんでした。")
        return []

    sim_engine = SimulationEngine(results_dir=str(results_dir), horses_dir=str(horses_dir))
    all_races = sim_engine.load_all_races()

    if not all_races:
        logging.warning("⚠️ バックテスト対象の過去レース結果データが存在しません。")
        return []

    logging.info(f"【絞り込みバックテスト】全 {len(all_races)} 件の過去レース結果からオッズ・軸信頼度絞り込み検証を開始します...")

    comp_result = sim_engine.run_filtered_comparison_backtest(races_list=all_races)
    report_md = sim_engine.format_filtered_simulation_markdown(comp_result)

    writer = NkWriter(base_dir=base_dir)
    target_date = get_today_jst()
    filename = f"filtered_backtest_report_{target_date}.md"
    save_path = writer.save_as_markdown(target_date, "reports", filename, report_md, is_test=is_test)
    logging.info(f"📊 【絞り込みバックテストレポート】出力完了: {save_path}")
    return [str(save_path)]


def run_verification_workflow(target_date: str = "", is_test: bool = False):
    """過去予想の検証および絞り込みバックテストの実行 (標準検証レポート + note投稿用検証記事 + 取りこぼし1番人気馬分析レポート)"""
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

    if not NkPredictionVerifier or not NkWriter:
        logging.error("NkPredictionVerifier または NkWriter モジュールを読み込めませんでした。")
        return []

    verifier = NkPredictionVerifier(base_dir=base_dir, test_base_dir="data_test")
    writer = NkWriter(base_dir=base_dir)
    note_articles_dir = Path(base_dir) / "note_articles" / target_date

    saved_paths = []
    for cat in ["JRA", "NAR"]:
        # 1. 標準検証レポート (テーブルあり)
        verification_md = verifier.generate_verification_report(target_date, category=cat, is_test=is_test)
        if "⚠️" not in verification_md:
            verif_filename = f"prediction_verification_{cat}_{target_date}.md"
            save_path = writer.save_as_markdown(target_date, "reports", verif_filename, verification_md, is_test=is_test)
            logging.info(f"✅ 標準検証レポート({cat})を出力しました: {save_path}")
            saved_paths.append(str(save_path))

        # 2. note投稿用検証記事 (テーブル不使用・リスト形式)
        if hasattr(verifier, "generate_note_verification_report"):
            note_verification_md = verifier.generate_note_verification_report(target_date, category=cat, is_test=is_test)
            if "⚠️" not in note_verification_md:
                note_verif_filename = f"note_verification_{cat}_{target_date}.md"
                # reports に保存
                note_verif_path = writer.save_as_markdown(target_date, "reports", note_verif_filename, note_verification_md, is_test=is_test)
                # note_articles にも別保存
                note_articles_dir.mkdir(parents=True, exist_ok=True)
                note_art_path = note_articles_dir / note_verif_filename
                with open(note_art_path, "w", encoding="utf-8") as fp:
                    fp.write(note_verification_md)

                logging.info(f"📝 note投稿用検証記事({cat})を出力しました: {note_art_path}")
                saved_paths.append(str(note_art_path))

        # 3. 取りこぼし1番人気勝ち馬 要因分析レポート (テーブル不使用・リスト形式)
        if hasattr(verifier, "generate_missed_favorites_report"):
            missed_md = verifier.generate_missed_favorites_report(target_date, category=cat, is_test=is_test)
            if "⚠️" not in missed_md:
                missed_filename = f"missed_favorites_analysis_{cat}_{target_date}.md"
                missed_path = writer.save_as_markdown(target_date, "reports", missed_filename, missed_md, is_test=is_test)

                note_articles_dir.mkdir(parents=True, exist_ok=True)
                note_missed_path = note_articles_dir / missed_filename
                with open(note_missed_path, "w", encoding="utf-8") as fp:
                    fp.write(missed_md)

                logging.info(f"🔍 取りこぼし1番人気馬分析レポート({cat})を出力しました: {note_missed_path}")
                saved_paths.append(str(note_missed_path))

    # 絞り込みバックテストレポートの自動生成も同時に実行
    try:
        filter_paths = run_filtered_backtest_workflow(is_test=is_test)
        saved_paths.extend([str(p) for p in filter_paths])
    except Exception as e:
        logging.error(f"絞り込みバックテストレポート生成エラー: {e}")

    if not saved_paths:
        logging.warning(f"対象日付 ({target_date}) の検証可能データが存在しませんでした。")

    return saved_paths
