"""
sync_test_data.py - 本環境 (data/) から テスト環境 (data_test/) へのデータ同期ユーティリティ

[使用方法]
  1. 単体スクリプトとして実行:
     python sync_test_data.py [--date YYYYMMDD]

  2. main.py からオプション引数で実行:
     python main.py --sync_test [--date YYYYMMDD]
"""

import argparse
import shutil
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

def sync_data_to_test(target_date: str = "", copy_all_history: bool = True, src_dir: str = "data", dst_dir: str = "data_test") -> int:
    """
    data/ (本番環境) から data_test/ (テスト環境) に必要なデータ・ファイルを上書きコピー・同期する。

    Args:
        target_date (str): 対象日付 (YYYYMMDD形式)。指定された場合、その日付の出馬表・結果を優先コピー。
        copy_all_history (bool): 競走馬マスターや過去結果データなどシミュレーションに必要な全履歴も同期するか。
        src_dir (str): コピー元ディレクトリ (デフォルト: "data")
        dst_dir (str): コピー先ディレクトリ (デフォルト: "data_test")

    Returns:
        int: コピー・同期したファイル数
    """
    src_base = Path(src_dir)
    dst_base = Path(dst_dir)

    if not src_base.exists():
        logger.warning(f"⚠️ コピー元ディレクトリが存在しません: {src_base.resolve()}")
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
        logger.info(f"🐴 競走馬マスターデータを同期しました: {dst_horses}")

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
        logger.info(f"📋 会場プロトコルを同期しました: {dst_proto}")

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
        logger.info(f"📋 出馬表(shutuba)データを同期しました (対象日付: '{target_date or '全件'}'): {dst_shutuba}")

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
        logger.info(f"🏁 レース結果(results)データを同期しました (全履歴同期: {copy_all_history}): {dst_results}")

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
            logger.info(f"📂 日付フォルダ ({target_date}) を同期しました: {dst_date_dir}")

    logger.info(f"✅ data/ から data_test/ へのデータ同期が完了しました (合計 {copied_count} ファイル)")
    return copied_count

def main():
    parser = argparse.ArgumentParser(
        description="本データ (data/) からテスト環境 (data_test/) へ必要なデータを同期（上書きコピー）します。"
    )
    parser.add_argument("--date", type=str, default="", help="同期対象の日付 (YYYYMMDD形式)。省略時は全データ")
    parser.add_argument("--only_date", action="store_true", help="指定日付以外の過去結果データを同期せず、該当日のデータのみ同期する場合指定")
    parser.add_argument("--src", type=str, default="data", help="コピー元フォルダ (デフォルト: data)")
    parser.add_argument("--dst", type=str, default="data_test", help="コピー先フォルダ (デフォルト: data_test)")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s [%(levelname)s] %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S'
    )

    sync_data_to_test(
        target_date=args.date,
        copy_all_history=not args.only_date,
        src_dir=args.src,
        dst_dir=args.dst
    )

if __name__ == "__main__":
    main()
