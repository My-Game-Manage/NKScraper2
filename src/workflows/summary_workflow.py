# src/workflows/summary_workflow.py
import json
import logging
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.constants.netkeibatag import JYO_NAME_MAP

from src.core.parsing.formatter import NkFormatter
from src.core.reporting.writer import NkWriter

from src.core.simulator.predictor import RacePredictor


NAME_TO_CODE = {v: k for k, v in JYO_NAME_MAP.items()} if JYO_NAME_MAP else {}


def get_today_jst_str() -> str:
    return datetime.now(timezone(timedelta(hours=9), 'JST')).strftime('%Y%m%d')


def load_shutuba_races(target_date: str, is_test: bool = False) -> list:
    """出馬表JSONまたはMarkdownからレースデータを読み込む"""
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
                if RacePredictor and hasattr(RacePredictor, "parse_shutuba_markdown"):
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
    """出馬表まとめMarkdownの生成および保存"""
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

    formatter = NkFormatter() if NkFormatter else None
    writer = NkWriter(base_dir="data_test" if is_test else "data") if NkWriter else None
    saved_paths = []

    if not formatter or not writer:
        logging.error("Formatter または Writer モジュールを読み込めませんでした。")
        return []

    for venue_name, r_list in venue_races.items():
        try:
            summary_md = formatter.generate_venue_shutuba_summary_markdown(target_date, venue_name, r_list)
            save_path = writer.save_shutuba_summary_markdown(target_date, venue_name, summary_md, is_test=is_test)
            logging.info(f"📋 【ハルシネーションチェック用出馬表まとめ】出力完了: {save_path}")
            saved_paths.append(str(save_path))
        except Exception as e:
            logging.error(f"出馬表まとめMarkdown生成エラー ({venue_name}): {e}")

    return saved_paths


def sync_data_to_test(
    target_date: str = "",
    copy_all_history: bool = True,
    src_dir: str = "data",
    dst_dir: str = "data_test"
) -> int:
    """
    新データ構造 (predictions, reports, analysis, note_articles 等) に対応した
    data/ から data_test/ への完全データ同期処理
    """
    src_base = Path(src_dir)
    dst_base = Path(dst_dir)

    if not src_base.exists():
        logging.warning(f"⚠️ コピー元ディレクトリが存在しません: {src_base.resolve()}")
        return 0

    dst_base.mkdir(parents=True, exist_ok=True)
    copied_count = 0

    def _copy_files_by_pattern(sub_dir_name: str, pattern: str = "**/*"):
        """指定サブディレクトリ配下のファイルをパターン指定でコピー"""
        nonlocal copied_count
        src_path = src_base / sub_dir_name
        dst_path = dst_base / sub_dir_name
        if not src_path.exists():
            return

        dst_path.mkdir(parents=True, exist_ok=True)
        for f in src_path.glob(pattern):
            if f.is_file():
                rel_path = f.relative_to(src_path)
                target_f = dst_path / rel_path
                target_f.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(f, target_f)
                copied_count += 1

    # -------------------------------------------------------------------------
    # 1. マスター・共通設定系（常に最新データを全同期）
    # -------------------------------------------------------------------------
    _copy_files_by_pattern("horses", "**/*.json")
    _copy_files_by_pattern("protocols", "**/*.json")
    _copy_files_by_pattern("analysis", "**/*.json")

    # -------------------------------------------------------------------------
    # 2. 日次データ系（日付指定がある場合は該当日のデータのみ、なければ全同期）
    # -------------------------------------------------------------------------
    if target_date and not copy_all_history:
        # 指定日のみ同期する場合
        _copy_files_by_pattern("shutuba", f"**/*{target_date}*.json")
        _copy_files_by_pattern("results", f"**/*{target_date}*.json")
        _copy_files_by_pattern("predictions", f"**/*{target_date}*")
        _copy_files_by_pattern("reports", f"**/*{target_date}*")
        _copy_files_by_pattern("note_articles", f"**/*{target_date}*")
    else:
        # 全歴史同期
        _copy_files_by_pattern("shutuba", "**/*.json")
        _copy_files_by_pattern("results", "**/*.json")
        _copy_files_by_pattern("predictions", "**/*")
        _copy_files_by_pattern("reports", "**/*")
        _copy_files_by_pattern("note_articles", "**/*")

    logging.info(f"✅ 新出力構成に基づき data/ から data_test/ への同期が完了しました (合計 {copied_count} ファイル)")
    return copied_count