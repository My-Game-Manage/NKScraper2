"""
scripts/cleanup_old_markdowns.py
JSON化・note_articles移行に伴い不要となった旧形式のMarkdownファイルを安全に一括削除・退避するスクリプト
"""

import os
import shutil
import logging
from pathlib import Path
from typing import List

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


def find_old_markdown_files(base_dir_path: str = "data") -> List[Path]:
    """削除対象となる旧形式Markdownファイルを検出"""
    base_dir = Path(base_dir_path)
    if not base_dir.exists():
        return []

    target_files: List[Path] = []

    # 1. 旧・個別予想Markdown (*_prediction.md)
    pred_dir = base_dir / "predictions"
    if pred_dir.exists():
        target_files.extend(list(pred_dir.glob("**/*_prediction.md")))

    # 2. 旧・検証＆1番人気分析Markdown (reports/配下の .md)
    reports_dir = base_dir / "reports"
    if reports_dir.exists():
        target_files.extend(list(reports_dir.glob("*.md")))
        target_files.extend(list(reports_dir.glob("**/*.md")))

    # 3. 旧・プロトコルMarkdown (protocols/配下の .md)
    protocols_dir = base_dir / "protocols"
    if protocols_dir.exists():
        target_files.extend(list(protocols_dir.glob("*.md")))
        target_files.extend(list(protocols_dir.glob("**/*.md")))

    # 4. 旧・トラックバイアスMarkdown (*-results/*-bias.md)
    for res_dir in base_dir.glob("*-results"):
        target_files.extend(list(res_dir.glob("*-bias.md")))

    # note_articles 内の投稿用原稿は絶対に対象外（保護）
    clean_targets = [f for f in target_files if "note_articles" not in f.parts]
    return clean_targets


def run_cleanup(
    base_dir_path: str = "data",
    dry_run: bool = True,
    backup_before_delete: bool = True,
):
    """
    旧形式Markdownのクリーンアップ実行
    :param dry_run: Trueの場合はファイル削除を行わず確認表示のみ
    :param backup_before_delete: Trueの場合は削除前に backup_old_markdowns/ フォルダへ退避移動
    """
    base_dir = Path(base_dir_path)
    old_files = find_old_markdown_files(base_dir_path)

    if not old_files:
        logger.info("🎉 削除対象となる旧形式のMarkdownファイルは見つかりませんでした。完全にクリーンです！")
        return

    logger.info(f"🔍 合計 {len(old_files)} 件の旧形式Markdownファイルを検出しました。")

    if dry_run:
        logger.info("⚠️ 【ドライランモード】以下のファイルが削除/退避の対象となります（実際の処理は実行されません）:")
        for f in old_files[:15]:
            logger.info(f"  - {f}")
        if len(old_files) > 15:
            logger.info(f"  ... 他 {len(old_files) - 15} 件")
        logger.info("💡 実際に削除/退避を実行するには dry_run=False でスクリプトを実行してください。")
        return

    # 実際に処理を行う場合
    if backup_before_delete:
        backup_dir = base_dir.parent / "backup_old_markdowns"
        logger.info(f"📦 削除前にバックアップフォルダ ({backup_dir}) へファイルを退避移動します...")
        backup_dir.mkdir(parents=True, exist_ok=True)

        for file_path in old_files:
            try:
                rel_path = file_path.relative_to(base_dir)
                dest_path = backup_dir / rel_path
                dest_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(file_path), str(dest_path))
            except Exception as e:
                logger.error(f"❌ 移動失敗 ({file_path}): {e}")
        logger.info(f"✅ バックアップ移動完了: {backup_dir}")

    else:
        logger.info("🔥 バックアップを行わずに旧ファイルを直接削除します...")
        for file_path in old_files:
            try:
                os.remove(file_path)
            except Exception as e:
                logger.error(f"❌ 削除失敗 ({file_path}): {e}")
        logger.info("✅ 旧ファイルの直接削除が完了しました。")

    # 空になった旧ディレクトリの掃除
    for pred_sub in (base_dir / "predictions").glob("*"):
        if pred_sub.is_dir() and not any(pred_sub.rglob("*")):
            try:
                shutil.rmtree(pred_sub)
            except Exception:
                pass


if __name__ == "__main__":
    # 最初は確認のため dry_run=True で実行
    run_cleanup(base_dir_path="data", dry_run=False, backup_before_delete=True)