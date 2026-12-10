# src/workflows/verification_workflow.py
import json
import logging
from pathlib import Path

from src.core.verification.prediction_verifier import NkPredictionVerifier
from src.core.reporting.writer import NkWriter
from src.utils.date_utils import get_today_jst, get_yesterday_date

from src.core.simulator.backtest_engine import SimulationEngine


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

    # 1. バックテスト数値データを JSON 保存 (蓄積データ)
    writer.save_json_data(comp_result, f"reports/{target_date}/filtered_backtest_{target_date}.json", is_test=is_test)

    # 2. 人間用レポート Markdown を note_articles に保存 (使い捨てデータ)
    filename = f"filtered_backtest_report_{target_date}.md"
    save_path = writer.save_note_article(target_date, filename, report_md, is_test=is_test)

    logging.info(f"📊 【絞り込みバックテストレポート】出力完了: {save_path}")
    return [str(save_path)]


def run_verification_workflow(target_date: str = "", is_test: bool = False):
    """過去予想の検証および絞り込みバックテストの実行 (JSON数値ログ蓄積 + note投稿用検証記事出力)"""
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

    saved_paths = []
    for cat in ["JRA", "NAR"]:
        # 1. 検証データ構造体の抽出 ＆ 数値データのJSON保存 (蓄積データ)
        verif_data = verifier._collect_verification_data(target_date, category=cat, is_test=is_test)
        if verif_data:
            json_path = writer.save_verification_json(target_date, cat, verif_data, is_test=is_test)
            logging.info(f"💾 検証数値ログ(JSON)を保存しました ({cat}): {json_path}")

        # 2. note投稿用検証記事 (使い捨て Markdown) ➔ data/note_articles/{target_date}/ へ保存
        if hasattr(verifier, "generate_note_verification_report"):
            note_verification_md = verifier.generate_note_verification_report(target_date, category=cat, is_test=is_test)
            if "⚠️" not in note_verification_md:
                note_verif_filename = f"note_verification_{cat}_{target_date}.md"
                note_art_path = writer.save_note_article(target_date, note_verif_filename, note_verification_md, is_test=is_test)
                logging.info(f"📝 note投稿用検証記事({cat})を出力しました: {note_art_path}")
                saved_paths.append(str(note_art_path))

        # 3. 取りこぼし1番人気馬 要因分析レポート (使い捨て Markdown) ➔ data/note_articles/{target_date}/ へ保存
        if hasattr(verifier, "generate_missed_favorites_report"):
            missed_md = verifier.generate_missed_favorites_report(target_date, category=cat, is_test=is_test)
            if "⚠️" not in missed_md:
                missed_filename = f"missed_favorites_analysis_{cat}_{target_date}.md"
                note_missed_path = writer.save_note_article(target_date, missed_filename, missed_md, is_test=is_test)
                logging.info(f"📝 1番人気不振分析レポート({cat})を出力しました: {note_missed_path}")
                saved_paths.append(str(note_missed_path))

    return saved_paths